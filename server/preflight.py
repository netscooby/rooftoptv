#!/usr/bin/env python3
"""Two-stage readiness checks. Plan/standalone checks never provision or write files.

Only --stage installed performs transient create/remove storage probes. Synthetic
encodes always go to a pipe. Workers run as rooftoptv, in its mount namespace when
the service is running. No tuner streaming URL is ever opened.
"""
import sys
sys.dont_write_bytecode = True
import argparse
import ast
import glob
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import shlex
import ssl
import stat
import subprocess
import threading
import urllib.parse
import urllib.request


def installer_inputs(installer):
    """Read required static inputs and templates from the managed-file manifest."""
    block = re.search(r'^managed_files=\(\s*\n(.*?)^\)', installer, re.M | re.S)
    if not block:
        raise ValueError('cannot locate installer managed-file manifest')
    names = set()
    for row in shlex.split(block[1], comments=True):
        fields = row.split('|')
        if len(fields) not in (6, 7) or fields[5] not in ('required', 'optional'):
            raise ValueError('invalid installer managed-file entry')
        if fields[5] == 'optional':
            continue
        name = fields[6] if len(fields) == 7 and fields[6] else fields[0]
        if name.startswith('@'):
            continue
        if not name or Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError('invalid installer package input path')
        names.add(name)
    return sorted(names)

DEPENDENCIES = {
    'python3':'python3', 'ffmpeg':'ffmpeg', 'ffprobe':'ffmpeg', 'nginx':'nginx', 'comskip':'comskip',
    'runuser':'util-linux', 'findmnt':'util-linux', 'mountpoint':'util-linux',
    'nsenter':'util-linux', 'ss':'iproute2', 'sudo':'sudo', 'visudo':'sudo',
    'setfacl':'acl', 'getfacl':'acl', 'systemctl':'systemd', 'getent':'libc-bin',
    'useradd':'passwd', 'groupadd':'passwd', 'usermod':'passwd',
    **dict.fromkeys(('id','dirname','tr','install','timeout','mktemp','cp','ln','stat','rm','touch','chmod'), 'coreutils')}


def execute(args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, timeout=kwargs.pop('timeout', 8), **kwargs)


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def nearest(path):
    path = Path(os.path.realpath(path))
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def mount_record(path, exact=False):
    result = execute(['findmnt','--json','--list', '--mountpoint' if exact else '--target',
                      str(path),'--output','TARGET,FSTYPE,OPTIONS,ID,MAJ:MIN'])
    rows = json.loads(result.stdout or '{}').get('filesystems', [])
    if result.returncode or len(rows) != 1:
        raise ValueError('required mount is absent or ambiguous')
    row = rows[0]
    if exact and os.path.realpath(row['target']) != os.path.realpath(path):
        raise ValueError('required exact mount point is absent')
    return row


def storage_mount(settings):
    if not settings.get('recordings_require_mount'):
        return None
    mount = settings.get('recordings_mount') or ''
    rec = os.path.realpath(settings['recordings_dir'])
    if not mount or mount=='/' or not os.path.isabs(mount) or os.path.realpath(mount) == '/':
        raise ValueError('set recordings_mount to the exact mounted drive, or explicitly disable mount protection')
    mount = os.path.realpath(mount)
    if rec == mount or os.path.commonpath((rec, mount)) != mount:
        raise ValueError('recordings need a dedicated child directory under '+mount)
    expected = mount_record(mount, exact=True)
    actual = mount_record(nearest(rec))
    if str(expected['id']) != str(actual['id']) or expected['maj:min'] != actual['maj:min']:
        raise ValueError('recording path is on a different/nested mount from '+mount)
    if 'rw' not in expected['options'].split(',') or 'rw' not in actual['options'].split(','):
        raise ValueError('recording mount is read-only: '+mount)
    return expected


def cpuset_count(value):
    cpus = set()
    for part in value.strip().split(','):
        if part:
            ends = [int(v) for v in part.split('-')]
            cpus.update(range(ends[0],ends[-1]+1))
    return len(cpus)


def ancestors(base, relative):
    base = Path(base).resolve()
    candidate = (base/relative.lstrip('/')).resolve()
    if not candidate.is_relative_to(base):
        candidate = base  # container cgroup namespace may report ../ host paths
    while True:
        yield candidate
        if candidate == base:
            break
        candidate = candidate.parent


def resources(group='', pid=0, unit=None, cgroup_root=Path('/sys/fs/cgroup')):
    """Guest affinity + every visible ancestor quota/cpuset/memory limit."""
    if hasattr(os,'sched_getaffinity'):
        try:cpu=float(len(os.sched_getaffinity(pid or 1)))
        except OSError:cpu=float(len(os.sched_getaffinity(0)))
    else:cpu=float(os.cpu_count() or 1)
    memory = int(re.search(r'^MemTotal:\s+(\d+)',Path('/proc/meminfo').read_text(),re.M)[1])*1024
    entries = Path('/proc/self/cgroup').read_text().splitlines()
    paths = [('','')]
    for row in entries:
        _, controllers, relative = row.split(':',2)
        paths.append((controllers,group or relative))
    if group:
        paths.append(('',group))
    directories = set()
    if (cgroup_root/'cgroup.controllers').exists():
        for _, relative in paths:
            directories.update(ancestors(cgroup_root,relative))
    else:
        for controllers, relative in paths:
            for name in controllers.split(','):
                for base in (cgroup_root/name,cgroup_root/controllers):
                    if base.is_dir():
                        directories.update(ancestors(base,relative))
        if group:
            for base in cgroup_root.iterdir():
                if base.is_dir():directories.update(ancestors(base,group))
    for directory in directories:
        def read(name):
            try:return (directory/name).read_text().strip()
            except OSError:return ''
        quota = read('cpu.max').split()
        if len(quota)==2 and quota[0]!='max':cpu=min(cpu,int(quota[0])/int(quota[1]))
        quota, period = read('cpu.cfs_quota_us'),read('cpu.cfs_period_us')
        if quota and period and int(quota)>0:cpu=min(cpu,int(quota)/int(period))
        for name in ('cpuset.cpus.effective','cpuset.cpus'):
            count=cpuset_count(read(name))
            if count:cpu=min(cpu,count)
        for name in ('memory.max','memory.limit_in_bytes'):
            value=read(name)
            if value.isdigit() and int(value)>0:memory=min(memory,int(value))
    if pid:
        try:
            allowed=re.search(r'^Cpus_allowed_list:\s*(.+)$',Path('/proc/%d/status'%pid).read_text(),re.M)
            if allowed:cpu=min(cpu,cpuset_count(allowed[1]))
        except OSError:pass
    unit=unit or {}
    maximum=unit.get('MemoryMax','')
    if maximum.isdigit():memory=min(memory,int(maximum))
    quota=unit.get('CPUQuotaPerSecUSec','')
    match=re.fullmatch(r'([0-9.]+)(us|ms|s)',quota)
    if match:cpu=min(cpu,float(match[1])*{'us':1e-6,'ms':1e-3,'s':1}[match[2]])
    for key in ('CPUAffinity','AllowedCPUs','EffectiveCPUs'):
        value=unit.get(key,'').strip()
        if value:
            if re.fullmatch(r'[0-9]+(?:[-,\s][0-9]+)*',value) and not (len(value)>1 and value.startswith('0')):
                count=cpuset_count(re.sub(r'\s+',',',value))
            elif re.fullmatch(r'(?:0x)?[0-9a-fA-F]+',value):count=bin(int(value,16)).count('1')
            else:raise ValueError('cannot decode systemd CPU affinity')
            if count:cpu=min(cpu,count)
    return cpu,memory


def service_info():
    result=execute(['systemctl','show','rooftoptv','--property=MainPID,ControlGroup,Slice,User,Group,MemoryMax,CPUQuotaPerSecUSec,CPUAffinity,AllowedCPUs,EffectiveCPUs,RootDirectory,PrivateMounts,BindPaths,BindReadOnlyPaths,TemporaryFileSystem,InaccessiblePaths,ReadOnlyPaths'])
    return dict(line.split('=',1) for line in result.stdout.splitlines() if '=' in line)


def planned_cgroup(unit):
    if unit.get('ControlGroup'):return unit['ControlGroup']
    name=unit.get('Slice') or 'system.slice'
    if name=='-.slice':return '/rooftoptv.service'
    parts=name.removesuffix('.slice').split('-')
    return '/'+ '/'.join('-'.join(parts[:n])+'.slice' for n in range(1,len(parts)+1))+'/rooftoptv.service'


def nginx_conflicts(port):
    """Inspect declared sites even when nginx is not currently listening."""
    pending=[Path('/etc/nginx/nginx.conf')];seen=set();conflicts=[]
    own_site=Path('/etc/nginx/sites-available/rooftoptv').resolve()
    while pending:
        file=pending.pop().resolve()
        if file in seen or file==own_site or not file.is_file():continue
        seen.add(file)
        text=re.sub(r'#.*','',file.read_text())
        for include in re.findall(r'\binclude\s+([^;]+);',text):
            pending.extend(Path(p) for p in glob.glob(str(Path('/etc/nginx')/shlex.split(include)[0])))
        for endpoint in re.findall(r'\blisten\s+([^;]+);',text):
            if re.search(r'(?:^|:)'+str(port)+r'(?:\s|$)',endpoint):conflicts.append(str(file))
    return sorted(set(conflicts))


def required_media(runtime, settings):
    """Derive encoder/filter requirements from the actual live/mv/DVR builders."""
    runtime.cfg.update(settings)
    encoders,filters=set(),set()
    commands=[runtime.build_ffmpeg('http://127.0.0.1/input','/unused',True,profile) for profile in ('live','mv','rec')]
    adaptive=[]
    if settings['use_vaapi'] and settings.get('playback_rendition_limit',0):
        adaptive.append(runtime.build_adaptive_ffmpeg('http://127.0.0.1/input','/unused',True,'live',False))
    adaptive_filters=set()
    for command in commands+adaptive:
        for index,value in enumerate(command[:-1]):
            if value in ('-c:v','-c:a'):encoders.add(command[index+1])
            if value in ('-vf','-af','-filter_complex'):
                # Strip link labels and escaped commas in expressions first.
                graph=re.sub(r'\[[^\]]+\]','',command[index+1]).replace('\\,','_')
                (adaptive_filters if command in adaptive else filters).update(re.findall(r'(?:^|[,;])([A-Za-z][A-Za-z0-9_]*)(?==|[,;]|$)',graph))
    return {'encoders':encoders,'filters':filters,'adaptive_filters':adaptive_filters-filters,'muxers':{'hls','mpegts','mp4','null'},'demuxers':{'mpegts','hls'},
            'decoders':{'mpeg2video','h264','aac','ac3','eac3'},'protocols':{'file','http','tcp','pipe'}}


def synthetic(settings, binary='ffmpeg', environment=None, nextgen=False):
    """Exercise selected encoder/filter chain, no tuner or output files."""
    args=[binary,'-hide_banner','-loglevel','error','-nostdin','-threads','2','-filter_threads','2']
    if settings['use_vaapi']:
        args+=['-init_hw_device','vaapi=va:'+settings['vaapi_device'],'-filter_hw_device','va']
    args+=['-f','lavfi','-i','color=c=black:s=128x128:r=25','-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
    conversion=('format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,tonemapx=format=nv12:range=tv' if nextgen else 'format=nv12')
    vf=conversion+',hwupload,deinterlace_vaapi=auto=1' if settings['use_vaapi'] else 'yadif=0:-1:1'
    args+=['-map','0:v:0','-map','1:a:0','-vf',vf,'-c:v','h264_vaapi' if settings['use_vaapi'] else 'libx264']
    args+=['-b:v',settings.get('video_bitrate','6000k'),'-maxrate',settings.get('video_bitrate','6000k')]
    if not settings['use_vaapi']:args+=['-preset','veryfast','-bufsize','12M']
    else:args+=['-bf','2']
    args+=['-c:a','aac','-b:a',settings.get('audio_bitrate','192k'),'-ac','2','-af','aresample=async=1:first_pts=0','-t','0.5','-f','null','-']
    result=execute(args,env=environment,timeout=15)
    return result.returncode==0


def tuner_probe(host, resolve=socket.getaddrinfo, fetch=None):
    """Use runtime's configured host and advertised stream hosts; no stream GET."""
    def get(url):
        # Fixed safe metadata endpoints only. Never follow a redirect to /auto/.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):return None
        opener=urllib.request.build_opener(NoRedirect)
        with opener.open(url,timeout=2) as response:
            data=response.read(2*1024*1024+1)
        if len(data)>2*1024*1024:raise ValueError('metadata too large')
        return json.loads(data)
    def bounded(function,*args,**kwargs):
        result=[]
        def invoke():
            try:result.append((True,function(*args,**kwargs)))
            except Exception:result.append((False,None))
        thread=threading.Thread(target=invoke,daemon=True);thread.start();thread.join(2.5)
        if not result or not result[0][0]:raise OSError('metadata/DNS timeout or failure')
        return result[0][1]
    fetcher=fetch or get
    fetch=lambda url:bounded(fetcher,url)
    discovered=lineup_ok=False
    discovery={}
    try:
        discovery=fetch('http://'+host+'/discover.json')
        discovered=isinstance(discovery,dict) and bool(discovery.get('DeviceID') or discovery.get('FriendlyName'))
        if not isinstance(discovery,dict):discovery={}
    except (OSError,ValueError):pass
    hosts=set()
    try:
        lineup=fetch('http://'+host+'/lineup.json')
        if not isinstance(lineup,list):raise ValueError('invalid lineup')
        security=load('preflight_media_security',Path(__file__).with_name('media_security.py'))
        for channel in lineup:
            parsed=urllib.parse.urlsplit(channel.get('URL',''))
            # The transport recognizes the verified device-ID alias without
            # asking mDNS to resolve it. Other aliases retain the existing probe.
            if parsed.hostname and security.device_stream_alias(parsed.hostname, discovery.get('DeviceID')):
                parsed=urllib.parse.urlsplit(security.rewrite_tuner_source(channel['URL'],host,discovery['DeviceID']))
            if parsed.hostname:hosts.add((parsed.hostname,parsed.port or 80))
        lineup_ok=bool(lineup) and bool(hosts)
    except (OSError,ValueError,TypeError,AttributeError):pass
    unresolved=[]
    for name,port in sorted(hosts):
        try:
            if not bounded(resolve,name,port,type=socket.SOCK_STREAM):raise OSError()
        except OSError:unresolved.append(name)
    result={'discovery':discovered,'lineup':lineup_ok,'stream_hosts':len(hosts),'unresolved':unresolved}
    configured=urllib.parse.urlsplit('http://'+host)
    if configured.hostname and configured.hostname.lower().rstrip('.')=='hdhomerun.local':
        def resolves(name):
            try:return bool(bounded(resolve,name,configured.port or 80,type=socket.SOCK_STREAM))
            except OSError:return False
        device_id=str(discovery.get('DeviceID') or '')
        device_name='hdhr-'+device_id.lower()+'.local' if re.fullmatch(r'[0-9a-fA-F]{8}',device_id) else None
        result['name_checks']={'configured_name':configured.hostname,
            'configured_resolves':resolves(configured.hostname),'device_name':device_name,
            'device_resolves':resolves(device_name) if device_name else None}
    return result


def worker(action, payload):
    settings=payload['settings']
    if action=='storage':
        mount=storage_mount(settings)  # before any write probe, including on missing mount
        data=[]
        for label,path in [('state',str(Path(settings['state_file']).parent)),('HLS',settings['hls_dir']),('recordings',settings['recordings_dir'])]:
            exists=os.path.isdir(path)
            accessible=exists and os.access(path,os.R_OK|os.W_OK|os.X_OK)
            if accessible and payload.get('write_probe'):
                runtime=load('preflight_runtime',Path(__file__).with_name('server.py'))
                if label=='recordings':
                    problem=runtime.prepare_recording_directory(settings,create=False)
                    if problem:accessible=False
                else:
                    import tempfile
                    fd,name=tempfile.mkstemp(prefix='.rooftoptv-preflight-',dir=path)
                    try:os.write(fd,b'preflight\n')
                    finally:os.close(fd);os.unlink(name)
            row={'label':label,'path':path,'exists':exists,'access':accessible}
            if accessible:
                usage=shutil.disk_usage(path);fs=os.statvfs(path) if hasattr(os,'statvfs') else None
                row.update(free_bytes=usage.free,free_inodes=fs.f_favail if fs and fs.f_files else None)
            data.append(row)
        state=settings['state_file']
        return {'paths':data,'state_file_access':not os.path.exists(state) or os.access(state,os.R_OK|os.W_OK),
                'mount_verified':bool(mount)}
    if action=='access':
        return {path:os.access(path,mode) for path,mode in payload['paths']}
    if action=='binaries':
        checks={}
        for name,args in {'Python':[sys.executable,'-B','-c','import sys,ssl,http.server,xml.etree.ElementTree; assert sys.version_info >= (3,9); assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0'],
                          'ffmpeg':['ffmpeg','-version'],'ffprobe':['ffprobe','-version']}.items():
            try:checks[name]=execute(args).returncode==0
            except (OSError,subprocess.SubprocessError):checks[name]=False
        return checks
    if action=='tuner':return tuner_probe(settings['tuner_host'])
    if action=='encode':return {'ok':synthetic(settings)}
    if action=='encode-software':return {'ok':synthetic(dict(settings,use_vaapi=False,hw_decode=False))}
    if action=='nextgen':
        module=load('preflight_nextgen',Path(__file__).with_name('nextgen.py'))
        tools=settings['nextgen_tools_dir']
        module.check_tools(tools)
        probe=execute([str(Path(tools)/'ffprobe'),'-version'],env=module.private_environment(tools))
        return {'ok':probe.returncode==0 and synthetic(settings,str(Path(tools)/'ffmpeg'),module.private_environment(tools),True)}
    raise ValueError('unknown worker action')


class Checker:
    def __init__(self, stage='plan', install_deps=False, unattended=False):
        self.stage=stage
        self.install_deps=install_deps
        self.unattended=unattended
        self.results=[]
        self.pending=set()
        self.account=False
        self.group_changes=[]
        self.unit={}
        self.settings={}
        self.plan={}
        self.service_environment={}
        self.missing_packages=set()
        self.dependencies_checked=False
        self.conditional_packages=set()
        self.web_ports=set()
        self.web_conflicts=set()
        self.encoder_ok=None
        self.software_ok=None

    def report(self,status,subject,detail,remedy=''):
        self.results.append((status,subject,detail,remedy))
        print('%s [%s] %s%s'%(status,subject,detail,(' Remedy: '+remedy) if remedy else ''),flush=True)

    def fail(self,subject,error,remedy):
        # Do not expose subprocess output, request URLs or config secrets.
        self.report('FAIL',subject,str(error),remedy)

    def run_as_service(self,action,payload=None,account='rooftoptv'):
        payload=dict(payload or {},settings=self.settings)
        # Feed the public checker code directly: /root/extracted-package may not
        # be traversable by the service, and standalone must not chmod/copy it.
        script=Path(__file__).resolve()
        sibling=Path('/opt/rooftoptv/preflight.py') if Path('/opt/rooftoptv/server.py').exists() else script
        python='/usr/bin/python3' if self.stage=='installed' or Path('/usr/bin/python3').exists() else sys.executable
        args=[python,'-B','-c','__file__='+repr(str(sibling))+'\n'+script.read_text(),'--worker',action]
        if self.stage=='installed':args=[python,'-B','/opt/rooftoptv/preflight.py','--worker',action]
        if os.geteuid()!=0:
            import pwd
            if pwd.getpwuid(os.geteuid()).pw_name!=account:raise PermissionError('rerun with sudo to verify as '+account)
        else:
            args=['runuser','-u',account,'--',*args]
            pid=int(self.unit.get('MainPID','0') or 0)
            if pid>0 and account=='rooftoptv' and os.readlink('/proc/self/ns/mnt')!=os.readlink('/proc/%d/ns/mnt'%pid):
                args=['nsenter','--mount','--target',str(pid),'--',*args]
        result=execute(args,input=json.dumps(payload),env={**os.environ,**self.service_environment},timeout=12 if action=='tuner' else 45)
        if result.returncode:raise ValueError('service-account check could not run (permissions, namespace, source access or probe failure)')
        value=json.loads(result.stdout)
        if 'error' in value:raise ValueError(value['error'])
        return value

    def host(self):
        if sys.platform!='linux':
            self.fail('platform',platform.system()+' is unsupported','Use a Linux guest with running systemd; no host changes made.')
            return False
        return self.host_details()

    def trust_and_unit(self):
        for folder in ('/opt','/opt/rooftoptv','/etc','/etc/rooftoptv','/etc/sudoers.d'):
            if not os.path.lexists(folder):
                if self.stage=='plan':self.report('WARN','trusted path','PLANNED: create '+folder)
                else:self.fail('trusted path','missing '+folder,'Provision root-owned directories before activation.')
                continue
            info=os.lstat(folder)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
                self.fail('trusted path',folder+' is not a protected root-owned directory','Inspect ownership/symlinks; grant no group/other write access to helper/policy parent directories.')
        protected=['/etc/rooftoptv/recording-folders.json']
        if self.stage=='installed':protected+=['/opt/rooftoptv/preflight.py','/opt/rooftoptv/storage_rules.py','/opt/rooftoptv/prepare-recording-folder.py','/etc/sudoers.d/rooftoptv-recording-folder']
        for file in protected:
            if not os.path.lexists(file):
                if self.stage=='installed':self.fail('privileged file','missing '+file,'Install the root-owned helper/checker/policy/sudoers set.')
                continue
            info=os.lstat(file)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:self.fail('privileged file',file+' is not a protected root-owned regular file','Correct this file without changing shared storage ownership.')
        unit=Path('server/rooftoptv.service').read_text()
        if 'User=rooftoptv' not in unit or 'ExecStart=/usr/bin/python3 /opt/rooftoptv/server.py' not in unit:
            self.fail('service unit','source unit differs from supported user/entrypoint','Align installer paths and checker with the unit before installing.')
        if not os.access('/usr/bin/python3',os.X_OK):
            self.fail('service interpreter','/usr/bin/python3 is missing/not executable','Install the distribution python3 package; the unit uses this exact interpreter, not a private PATH-only Python.')
        if self.unit.get('User') not in ('','rooftoptv',None):self.fail('service unit','existing User override differs from rooftoptv','Remove/reconcile the systemd User override; service-account checks must match the runtime identity.')
        if self.unit.get('Group') not in ('','rooftoptv',None):self.fail('service unit','existing Group override differs from rooftoptv','Reconcile the systemd Group override with service-account checks.')
        # Relevant environment only; never display credentials from unit/env files.
        keys={'PATH','ROOFTOPTV_CONFIG','LIBVA_DRIVER_NAME','LIBVA_DRIVERS_PATH','LD_LIBRARY_PATH'}
        envfile=Path('/etc/environment')
        if envfile.exists():
            for line in envfile.read_text().splitlines():
                match=re.match(r'^\s*([A-Za-z_][A-Za-z_0-9]*)=(.*)$',line)
                if match and match[1] in keys:self.service_environment[match[1]]=match[2].strip().strip('"\x27')
        response=execute(['systemctl','show','rooftoptv','--property=Environment','--value'])
        for value in shlex.split(response.stdout):
            key,separator,value=value.partition('=')
            if separator and key in keys:self.service_environment[key]=value
        override=self.service_environment.get('ROOFTOPTV_CONFIG')
        if override and override!='/etc/rooftoptv/config.json':
            self.fail('service config precedence','ROOFTOPTV_CONFIG in service environment overrides the installer config','Remove/reconcile the override so the service reads /etc/rooftoptv/config.json; no env values were printed.')
        if self.unit.get('RootDirectory'):
            self.fail('service namespace','custom RootDirectory is configured','Reconcile service root paths with the installer; this checker cannot verify a different service root before activation.')
        if not int(self.unit.get('MainPID','0') or 0) and any(self.unit.get(k) for k in ('BindPaths','BindReadOnlyPaths','TemporaryFileSystem','InaccessiblePaths','ReadOnlyPaths')):
            self.fail('service namespace','inactive service has custom filesystem restrictions','Reconcile custom unit/drop-in paths before installation; future private mounts cannot be asserted from the guest namespace.')

    def host_details(self):
        release={}
        try:os_release=Path('/etc/os-release').read_text()
        except OSError:os_release=''
        for line in os_release.splitlines():
            if '=' in line:
                k,v=line.split('=',1);release[k]=v.strip('"')
        self.distro=release.get('ID','unknown')
        self.report('PASS','platform','%s; architecture %s'%(release.get('PRETTY_NAME',self.distro),platform.machine()))
        try:
            init=Path('/proc/1/comm').read_text().strip()
            result=execute(['systemctl','show-environment'])
            if init!='systemd' or result.returncode:raise ValueError('init='+init+'; systemd manager unavailable')
            self.unit=service_info()
            self.report('PASS','init','running systemd')
        except (OSError,ValueError,subprocess.SubprocessError):
            self.fail('init','systemd manager is not available','Boot a systemd Linux VM/LXC; this installer uses rooftoptv.service.')
        try:
            cpu,memory=resources(planned_cgroup(self.unit),int(self.unit.get('MainPID','0') or 0),self.unit)
            self.report('PASS','service resources','effective CPU capacity %.2f; memory ceiling %.2f GiB (guest affinity/cgroups/unit limits)'%(cpu,memory/1024**3))
            if cpu<4 or memory<4*1024**3:
                self.report('WARN','sizing','less than 4 CPUs or 4 GiB; capacity depends on codecs/GPU and stream count','Sizing is advisory; measure your workload and allow headroom.')
        except (OSError,ValueError,subprocess.SubprocessError):
            self.report('WARN','service resources','effective limits could not be fully determined','Inspect guest and service cgroup quotas; do not size from host totals.')
        return True

    def configuration(self):
        try:
            support=load('preflight_install_support',Path(__file__).with_name('install-support.py'))
            self.plan=support.plan()
            runtime=support.server(Path('server/config.json'))
            self.settings={**runtime.DEFAULTS,**self.plan['config']}
            for key,_,_,kind,limits,_,_ in runtime.CONFIG_SCHEMA:
                value = self.settings.get(key, '') if kind == 'path_or_empty' else self.settings[key]
                runtime.config_validate(kind,limits,value)
            if not os.path.isabs(self.settings['vaapi_device']):raise ValueError('vaapi_device must be an absolute device path')
            for key in ('use_vaapi','hw_decode','hide_nextgen','recordings_require_mount'):
                if type(self.settings[key]) is not bool:raise ValueError(key+' must be a JSON boolean')
            self.media=required_media(runtime,self.settings)
            # Parse the installer's managed-file manifest; check it before
            # apt/account/directory operations, including syntax of Python files.
            installer=Path('install.sh').read_text()
            for name in installer_inputs(installer):
                if not Path(name).is_file() or not os.access(name,os.R_OK):raise ValueError('incomplete install package: '+name)
                if name.endswith('.py'):ast.parse(Path(name).read_text())
            source='/etc/rooftoptv/config.json' if Path('/etc/rooftoptv/config.json').exists() else 'server/config.json'
            self.report('PASS','install plan',source+' overrides runtime defaults; explicit REC_DIR/REC_MOUNT/REC_REQUIRE_MOUNT/TUNER_HOST/USE_VAAPI/WEB_PORT overrides apply')
            return True
        except (OSError,ValueError,KeyError,TypeError,SyntaxError) as error:
            self.fail('install plan',error,'Correct paths/types/ports in the saved config or explicit installer overrides; nothing provisioned.')
            return False

    def dependencies(self):
        self.dependencies_checked=True
        for binary,package in DEPENDENCIES.items():
            path=shutil.which(binary,path=self.service_environment.get('PATH',os.environ.get('PATH'))) if binary in ('ffmpeg','ffprobe') else shutil.which(binary)
            if not path:
                self.missing_packages.add(package)
                if self.stage=='plan' and self.install_deps and self.distro in ('debian','ubuntu') and shutil.which('apt-get'):
                    self.pending.add(binary)
                    self.report('WARN',binary,'PLANNED: install package '+package,'Must pass again after provisioning; --preflight never installs it.')
                else:self.fail(binary,'required binary missing','Install '+package+' or use --install-deps on Debian/Ubuntu.')
            else:self.report('PASS',binary,path)
        if sys.version_info<(3,9):self.fail('Python','Python 3.9+ required','Install a supported Python 3 runtime.')
        else:self.report('PASS','Python',platform.python_version()+' with SSL/HTTP/XML standard library')
        if not ssl.create_default_context().cert_store_stats()['x509_ca']:
            self.missing_packages.add('ca-certificates')
            if self.stage=='plan' and self.install_deps and self.distro in ('debian','ubuntu') and shutil.which('apt-get'):
                self.pending.add('ca-certificates')
                self.report('WARN','CA certificates','PLANNED: install ca-certificates','Required after provisioning.')
            else:self.fail('CA certificates','no trusted CA certificates','Install ca-certificates before HTTPS guide access.')
        for binary in ('ffmpeg','ffprobe','nginx'):
            if binary in self.pending or not shutil.which(binary):continue
            option='-v' if binary=='nginx' else '-version'
            try:
                result=execute([binary,option],env={**os.environ,**self.service_environment})
                if result.returncode:raise ValueError('binary does not execute')
                version=(result.stdout or result.stderr).splitlines()[0]
                self.report('PASS',binary+' version',version)
            except (OSError,ValueError,subprocess.SubprocessError):self.fail(binary,'version execution failed','Install a working '+DEPENDENCIES[binary]+' package.')

    def account_check(self):
        import pwd
        if self.stage == 'installed':
            compat = Path('/etc/rooftoptv/config.json')
            if (not compat.is_symlink() or os.path.realpath(compat) != '/etc/rooftoptv/settings/config.json'
                    or os.lstat(compat).st_uid != 0):
                self.fail('atomic settings path', 'configuration compatibility link is missing or untrusted',
                          'Run the current installer to migrate configuration; keep /etc/rooftoptv root-owned.')
        try:
            account=pwd.getpwnam('rooftoptv')
            self.account=True
            if account.pw_uid==0:
                self.account=False
                self.fail('service account','rooftoptv has root UID','Use a dedicated non-root account.');return
            else:self.report('PASS','service account','rooftoptv UID %d GID %d'%(account.pw_uid,account.pw_gid))
            import grp
            groups=set(os.getgrouplist('rooftoptv',account.pw_gid))
            for name in ('render','video'):
                try:
                    group=grp.getgrnam(name)
                    if group.gr_gid not in groups:self.group_changes.append(name)
                except KeyError:pass
            try:
                gid=os.stat(self.settings['vaapi_device']).st_gid
                name=grp.getgrgid(gid).gr_name
                if gid not in groups and name!='root':self.group_changes.append(name)
            except (OSError,KeyError):pass
            if self.stage=='plan' and self.group_changes:
                self.report('WARN','service device groups','PLANNED: add rooftoptv to '+', '.join(sorted(set(self.group_changes))))
        except KeyError:
            if self.stage=='plan':self.report('WARN','service account','PLANNED: create rooftoptv system user/group','Service-user checks must pass after provisioning.')
            else:self.fail('service account','rooftoptv is missing','Provision the service user before activation.')

    def media_check(self):
        media_path=self.service_environment.get('PATH',os.environ.get('PATH'))
        if 'ffmpeg' in self.pending or not shutil.which('ffmpeg',path=media_path):
            self.report('SKIP','media capabilities','pending FFmpeg package','Rechecked after provisioning.')
        available=shutil.which('ffmpeg',path=media_path) and 'ffmpeg' not in self.pending
        for kind,names in (self.media.items() if available else []):
            if not names:continue
            result=execute(['ffmpeg','-hide_banner','-'+('filters' if kind=='adaptive_filters' else kind)],env={**os.environ,**self.service_environment})
            missing=sorted(n for n in names if not re.search(r'\b'+re.escape(n)+r'\b',result.stdout))
            if kind=='adaptive_filters' and (result.returncode or missing):
                self.report('WARN','adaptive quality','missing '+', '.join(missing)+'; runtime has a bounded single-quality retry','Provide the adaptive filters or set playback_rendition_limit=0; the base encoder must still pass.')
            elif result.returncode or missing:self.fail('FFmpeg '+kind,'missing '+', '.join(missing),'Install FFmpeg with the capabilities used by live/multiview/DVR/export commands.')
            else:self.report('PASS','FFmpeg '+kind,', '.join(sorted(names)))
        if available and self.settings.get('hw_decode') and self.settings['use_vaapi']:
            result=execute(['ffmpeg','-hide_banner','-hwaccels'],env={**os.environ,**self.service_environment})
            if 'vaapi' not in result.stdout:self.fail('VAAPI decoding','VAAPI acceleration unavailable','Provide a VAAPI-capable FFmpeg build or set hw_decode=false.')
            else:self.report('WARN','VAAPI decoding','build support present; synthetic encode does not prove broadcast decoder support','Verify actual broadcast playback after installation.')
        if self.settings['use_vaapi']:
            device=self.settings['vaapi_device']
            try:
                info=os.stat(device)
                if not stat.S_ISCHR(info.st_mode):raise ValueError()
                self.report('PASS','GPU device',device+' character device')
            except (OSError,ValueError):
                self.fail('GPU device',device+' missing/not a device','Pass the render device and driver into the guest, or explicitly choose USE_VAAPI=false; no CPU fallback is configured.')
        else:self.report('SKIP','VAAPI','software encoding selected; no GPU device/driver probe needed')
        if not self.account or not available:
            self.report('SKIP','selected encoder runtime','PLANNED: synthetic probe as rooftoptv after account provisioning');return
        try:
            binaries=self.run_as_service('binaries')
            for name,ok in binaries.items():
                if ok:self.report('PASS','service binary',name+' executes as rooftoptv with service environment')
                elif self.stage=='plan' and (name in self.pending or name=='Python' and 'ca-certificates' in self.pending):self.report('SKIP','service binary',name+' pending package installation')
                else:self.fail('service binary',name+' does not execute as rooftoptv','Check the service PATH, interpreter, shared libraries and executable/ancestor permissions.')
            result=self.run_as_service('encode')
            if not result['ok']:raise ValueError('selected encoder/filter synthetic probe failed')
            self.encoder_ok=True
            self.report('PASS','selected encoder runtime',('VAAPI device/driver' if self.settings['use_vaapi'] else 'libx264 veryfast')+' short synthetic encode as rooftoptv; output discarded')
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            self.encoder_ok=False
            # New accounts gain configured GPU device groups during provisioning.
            if self.stage=='plan' and self.group_changes:self.report('WARN','selected encoder runtime',str(error),'Planned device-group membership must pass the installed probe. For software choose USE_VAAPI=false explicitly.')
            else:self.fail('selected encoder runtime',error,'Fix GPU device/group/driver access or explicitly configure software mode. No automatic CPU fallback exists.')

    def storage_check(self):
        try:
            mount=storage_mount(self.settings)
            self.report('PASS','recording mount',('exact mount '+mount['target']+' ID '+str(mount['id'])) if mount else 'protection off; blank mount and default internal recording folder accepted')
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            if 'findmnt' in self.pending and not self.settings['recordings_require_mount']:
                self.report('WARN','recording mount','PLANNED: install findmnt')
            else:self.fail('recording mount',error,'Mount the required drive/bind mount in this guest before installation; do not create its recording directory on the system disk.')
            return
        for label,path in [('state',self.plan['state_parent']),('HLS/timeshift',self.plan['hls']),('recordings',self.plan['rec'])]:
            try:
                ancestor=nearest(path);usage=shutil.disk_usage(ancestor);fs=os.statvfs(ancestor)
                self.report('PASS',label+' filesystem',str(path)+'; %.2f GiB free; %s free inodes (ancestor %s)'%(usage.free/1024**3,fs.f_favail if fs.f_files else 'not reported',ancestor))
                if fs.f_bavail==0 or (fs.f_files and fs.f_favail==0):self.fail(label,'no free blocks/inodes','Free space/inodes on '+str(ancestor))
                elif usage.free<1024**3:self.report('WARN',label,'less than 1 GiB free','Allocate space for state/HLS and recording retention.')
                # Match runtime DVR admission (decimal GB); GiB above is display only.
                if label=='recordings' and usage.free<self.settings['dvr_min_free_gb']*10**9:
                    self.report('WARN','recordings','below configured DVR admission threshold (%s decimal GB)' % self.settings['dvr_min_free_gb'],'Free space or explicitly adjust dvr_min_free_gb; new DVR captures will be refused.')
                if not Path(path).is_dir():
                    if self.stage=='plan':self.report('WARN',label,'PLANNED: create '+str(path),'Must exist and pass service-user access after provisioning.')
                    else:self.fail(label,'missing '+str(path),'Provision this directory before activation.')
            except (OSError,ValueError) as error:self.fail(label,error,'Correct the path/mount and inspect free blocks/inodes.')
        if self.account:
            try:
                result=self.run_as_service('storage',{'write_probe':self.stage=='installed'})
                for row in result['paths']:
                    if row['exists'] and row['access']:
                        self.report('PASS',row['label']+' service access',row['path']+('; create/remove verified' if self.stage=='installed' else '; read/write/traverse access verified without writes'))
                        if 'free_bytes' in row:
                            self.report('PASS',row['label']+' service filesystem','%.2f GiB free; %s free inodes as rooftoptv'%(row['free_bytes']/1024**3,row['free_inodes'] if row['free_inodes'] is not None else 'not reported'))
                            if row['free_bytes']==0 or row['free_inodes']==0:self.fail(row['label']+' service filesystem','no service-available blocks/inodes','Free space/inodes or adjust the service account storage quota.')
                    elif not row['exists'] and self.stage=='plan':self.report('SKIP',row['label']+' service access','pending directory provisioning')
                    else:self.fail(row['label']+' service access',row['path']+' is not accessible as rooftoptv','Grant access only to this directory; inspect parent traversal/ACLs; never recursively chown shared storage.')
                if not result['state_file_access']:self.fail('DVR state',self.settings['state_file']+' is not read/write accessible','Grant rooftoptv access to this existing state file.')
            except (OSError,ValueError,subprocess.SubprocessError) as error:self.fail('service storage namespace',error,'Run with sudo; verify service-visible mount, parent permissions and readable checker source.')
        else:self.report('SKIP','service storage access','pending service account provisioning')

    def ports(self):
        listeners=[]
        for token in re.findall(r'^\s*listen\s+([^;]+);',self.plan['nginx'],re.M):
            endpoint=token.split()[0]
            if endpoint.startswith('unix:'):continue
            match=re.search(r'(\d+)$',endpoint)
            if match:listeners.append((int(match[1]),'nginx'))
        listeners.append((self.settings['port'],'rooftoptv'))
        self.web_ports={port for port,owner in listeners if owner=='nginx'}
        if len({p for p,_ in listeners})<len(listeners):
            # Multiple IPv4/v6 nginx listeners may share a port; backend may not.
            if self.settings['port'] in [p for p,owner in listeners if owner=='nginx']:
                self.web_conflicts.update(self.web_ports)
                self.fail('ports','backend and nginx listener ports overlap','Choose distinct WEB_PORT and backend port.');return
        blocked=set()
        for port,owner in set(listeners):
            if owner=='nginx':
                conflicts=nginx_conflicts(port)
                if conflicts:
                    blocked.add(port)
                    self.web_conflicts.add(port)
                    self.fail('nginx port '+str(port),'another site declares this port: '+', '.join(conflicts),'Choose a free WEB_PORT or explicitly resolve the competing nginx server block.')
        if not shutil.which('ss'):
            self.report('SKIP','ports','ss unavailable; listener ownership unverified','Install iproute2; installed stage requires it.');return
        pid=int(self.unit.get('MainPID','0') or 0)
        for port,owner in sorted(set(listeners)):
            if port in blocked:continue
            result=execute(['ss','-H','-ltnp','sport = :%d'%port])
            if result.returncode:self.fail('port '+str(port),'cannot inspect listeners','Run ss -ltnp with sufficient privileges.');continue
            rows=result.stdout.strip()
            if not rows:self.report('PASS','port '+str(port),'available for '+owner);continue
            own=(owner=='rooftoptv' and pid>0 and all(('pid=%d,'%pid) in line for line in rows.splitlines()))
            reuse=(owner=='nginx' and all(re.search(r'\("nginx",pid=\d+',line) for line in rows.splitlines()))
            if own or reuse:self.report('PASS','port '+str(port),('existing Rooftop TV listener on upgrade' if own else 'existing nginx listener; installer reuses nginx'))
            else:
                if owner=='nginx':self.web_conflicts.add(port)
                identities=sorted(set(re.findall(r'\("([^"\n]+)",pid=(\d+)',rows)))
                self.fail('port '+str(port),'occupied by '+(', '.join('%s PID %s'%x for x in identities) or 'unknown owner'),'Stop/reconfigure the conflicting listener or change the planned port; run as root to identify its owner.')

    def optional_and_tuner(self):
        paths=[]
        xml=self.settings.get('xmltv_file')
        if xml:paths.append([xml,os.R_OK])
        if self.stage=='installed':
            for path in ('/opt/rooftoptv/server.py','/opt/rooftoptv/storage_rules.py','/opt/rooftoptv/media_security.py','/opt/rooftoptv/capture.py','/opt/rooftoptv/preflight.py','/opt/rooftoptv/nextgen.py','/opt/rooftoptv/prepare-recording-folder.py',str(Path(self.plan['webroot'])/'index.html')):paths.append([path,os.R_OK])
            paths.append(['/etc/rooftoptv/config.json',os.R_OK|os.W_OK])
            paths.append(['/etc/rooftoptv/settings',os.R_OK|os.W_OK|os.X_OK])
            for path in ('ffmpeg','ffprobe','python3'):
                binary='/usr/bin/python3' if path=='python3' else shutil.which(path,path=self.service_environment.get('PATH',os.environ.get('PATH')))
                if binary:paths.append([binary,os.X_OK])
        if paths and self.account:
            try:
                access=self.run_as_service('access',{'paths':paths})
                for path,ok in access.items():
                    if path==xml:
                        self.report('PASS' if ok else 'WARN','XMLTV',path+(' readable as rooftoptv' if ok else ' unavailable to rooftoptv; runtime falls back to tuner guide'),'' if ok else 'Provide a readable XMLTV file, clear xmltv_file, or use the configured built-in guide fallback.')
                    elif ok:self.report('PASS','installed service access',path)
                    else:self.fail('installed service access',path,'Install the file/binary and grant rooftoptv the required access before activation.')
            except (OSError,ValueError,subprocess.SubprocessError) as error:self.fail('service file access',error,'Run as root and inspect the service namespace and file/ancestor permissions.')
        elif xml:self.report('SKIP','XMLTV',xml+' service readability pending account creation')
        else:self.report('SKIP','XMLTV','not selected; built-in tuner guide configured')
        if self.stage=='installed' and Path('/etc/nginx/nginx.conf').is_file():
            text=re.sub(r'#.*','',Path('/etc/nginx/nginx.conf').read_text())
            user=re.search(r'\buser\s+([^\s;]+)',text)
            user=user[1] if user else 'nobody'
            try:
                access=self.run_as_service('access',{'paths':[[self.plan['hls'],os.R_OK|os.X_OK],[str(Path(self.plan['webroot'])/'index.html'),os.R_OK]]},account=user)
                for path,ok in access.items():
                    if ok:self.report('PASS','nginx access',user+' can read/traverse '+path)
                    else:self.fail('nginx access',user+' cannot read/traverse '+path,'Grant nginx access only to the web/HLS paths; recordings are proxied through rooftoptv.')
            except (OSError,ValueError,subprocess.SubprocessError):self.fail('nginx access','cannot check nginx worker identity '+user,'Verify nginx user and service namespace access before activation.')
        if self.settings.get('hide_nextgen',True):self.report('SKIP','NextGen tooling','NextGen channels hidden; no optional tooling required')
        elif not self.settings.get('nextgen_tools_dir') or not self.settings['use_vaapi']:
            self.fail('NextGen tooling','visible NextGen channels require compatible tools and GPU encoding','Set nextgen_tools_dir and use_vaapi=true, or hide_nextgen=true.')
        elif not self.account:
            if all(os.access(Path(self.settings['nextgen_tools_dir'])/name,os.X_OK) for name in ('ffmpeg','ffprobe')):
                self.report('SKIP','NextGen tooling','PLANNED: probe after service account provisioning')
            else:self.fail('NextGen tooling','selected private binaries are missing/not executable','Manually install compatible NextGen tools or hide NextGen channels; installer does not supply these optional binaries.')
        else:
            try:
                result=self.run_as_service('nextgen')
                if not result['ok']:raise ValueError('NextGen runtime encoder/filter probe failed')
                self.report('PASS','NextGen tooling','AC-4 decoder/HDR filter/GPU encoder capabilities and synthetic private-tool encode verified')
                self.report('WARN','NextGen broadcast','AC-4 decode of a real channel is not verified by a synthetic encode','Test a DRM-free NextGen broadcast after installation; no tuner was claimed.')
            except (OSError,ValueError,subprocess.SubprocessError) as error:self.fail('NextGen tooling',error,'Install compatible NextGen media tools and GPU drivers/access, or hide NextGen channels.')
        try:
            result=self.run_as_service('tuner') if self.account else tuner_probe(self.settings['tuner_host'])
            self.report('PASS' if result['discovery'] else 'WARN','HDHomeRun discovery','configured-device discover.json reachable' if result['discovery'] else 'device discovery metadata unavailable','' if result['discovery'] else 'Check tuner_host/DNS/routing. Rooftop TV uses a configured host, not automatic broadcast discovery.')
            self.report('PASS' if result['lineup'] else 'WARN','HDHomeRun lineup','read-only lineup metadata reachable' if result['lineup'] else 'configured device lineup unavailable/empty; live TV readiness UNVERIFIED','' if result['lineup'] else 'Connect/configure the tuner later; server installation may proceed.')
            names=result.get('name_checks')
            if names:
                self.report('PASS' if names['configured_resolves'] else 'WARN','HDHomeRun configured hostname',
                    names['configured_name']+(' resolves' if names['configured_resolves'] else ' does not resolve'),
                    '' if names['configured_resolves'] else 'Check guest/service DNS or mDNS, or configure the reachable reserved tuner IP.')
                if names['device_name']:
                    self.report('PASS' if names['device_resolves'] else 'WARN','HDHomeRun device hostname',
                        names['device_name']+(' resolves' if names['device_resolves'] else ' does not resolve'),
                        '' if names['device_resolves'] else 'Check device-specific DNS/mDNS for a hostname-based setup. This is advisory: verified single-device capture uses the configured address; an IP configuration needs neither .local name.')
                else:self.report('WARN','HDHomeRun device hostname','device-specific name could not be determined from discover.json','Check discovery metadata for a valid DeviceID; no device hostname was guessed.')
            if result['unresolved']:self.report('WARN','advertised streaming names',', '.join(result['unresolved'])+' unresolved; live TV readiness UNVERIFIED','Resolve the effective stream names inside the guest/service. Verified device-ID aliases use the configured address; other aliases must belong to that tuner.')
            elif result['lineup']:self.report('PASS','advertised streaming names','%d effective stream hostnames resolve; no streaming URL opened'%result['stream_hosts'])
            if self.stage=='plan' and self.install_deps and self.distro in ('debian','ubuntu') and (any(name.endswith('.local') for name in result['unresolved']) or self.settings['tuner_host'].split(':')[0].endswith('.local') and not result['lineup'] or names and not names['configured_resolves']):
                self.conditional_packages.update(('avahi-daemon','libnss-mdns'))
                self.report('WARN','mDNS setup','PLANNED if resolution still fails: avahi-daemon/libnss-mdns and avahi service setup during normal install','Standalone preflight never installs packages or enables/starts services.')
            if not self.account:self.report('WARN','tuner service identity','metadata checked as caller only','Service-account resolver access is rechecked after provisioning.')
        except (OSError,ValueError,subprocess.SubprocessError):self.report('WARN','HDHomeRun','service-account network check unavailable; live TV readiness UNVERIFIED','Check account/source access, DNS and tuner reachability; installation can proceed without a tuner.')

    def alternative_web_port(self):
        """Read-only snapshot, not a reservation; never open a listening socket."""
        if not shutil.which('ss'):return None
        for port in range(8108,8140):
            if port==self.settings.get('port') or port in self.web_ports:continue
            try:
                result=execute(['ss','-H','-ltnp','sport = :%d'%port])
                if not result.returncode and not result.stdout.strip() and not nginx_conflicts(port):return port
            except (OSError,ValueError,subprocess.SubprocessError):return None
        return None

    def readiness_summary(self):
        failures=[row for row in self.results if row[0]=='FAIL']
        warnings=[row for row in self.results if row[0]=='WARN']
        print('\n=== Rooftop TV readiness summary ===',flush=True)
        state=('NOT READY - resolve the blockers below' if failures else
               'READY FOR PROVISIONING - installed checks must still pass' if self.stage=='plan' else
               'READY FOR SERVICE START - installed checks passed')
        print('%s: %s (%d blockers, %d warnings)'%('FAIL' if failures else 'PASS',state,len(failures),len(warnings)))
        packages=', '.join(sorted(self.missing_packages)) or 'none'
        can_install=self.stage=='plan' and getattr(self,'distro','') in ('debian','ubuntu') and bool(shutil.which('apt-get'))
        if not self.dependencies_checked:print('Dependencies: not checked; platform/install plan must pass first.')
        else:print('Dependencies %s: %s'%('planned for installation' if can_install and self.install_deps else 'still needed',packages))
        if self.missing_packages and not self.install_deps:
            print('  Nothing will be installed unless --install-deps is selected (or packages are installed manually).')
        if self.conditional_packages:
            print('Conditional DNS packages: '+', '.join(sorted(self.conditional_packages))+' (only if .local resolution still fails).')
        # Repeat concise findings at the end so users need not interpret the
        # detailed dependency checklist. Do not include arbitrary environment.
        subjects={'platform','init','service resources','recording mount','state filesystem',
                  'HLS/timeshift filesystem','recordings filesystem','HDHomeRun lineup','advertised streaming names',
                  'service account','service storage access','NextGen tooling','XMLTV'}
        for status,subject,detail,_ in self.results:
            if subject in subjects:print('%s [%s] %s'%(status,subject,detail))
        for _,subject,detail,remedy in warnings:
            if subject not in subjects and 'PLANNED' not in detail:
                print('WARN [%s] %s%s'%(subject,detail,(' Remedy: '+remedy) if remedy else ''))
        if not self.settings or not self.plan or any(row[1]=='install plan' for row in failures):
            print('Next step: correct the platform/install plan and rerun preflight. No install command can be validated yet.')
            return
        use_gpu=self.settings['use_vaapi']
        devices=[]
        for path in sorted(set([Path(self.settings['vaapi_device']),*Path('/dev/dri').glob('renderD*')])):
            try:
                if stat.S_ISCHR(path.stat().st_mode):devices.append(str(path))
            except OSError:pass
        if devices:
            print('GPU devices visible: '+', '.join(devices)+' (presence alone does not verify driver/encoder access).')
        else:print('GPU: no VAAPI render device found in this guest; host GPUs may not be passed through.')
        print('Encoding selected: '+('GPU / VAAPI' if use_gpu else 'CPU / libx264')+'; runtime '+
              ('verified as rooftoptv' if self.encoder_ok else 'failed' if self.encoder_ok is False else 'not yet verified'))
        overrides={key:os.environ[key] for key in ('REC_DIR','REC_MOUNT','REC_REQUIRE_MOUNT','TUNER_HOST','USE_VAAPI','WEB_PORT') if key in os.environ}
        notes=[]
        gpu_problems=any(row[1] in ('GPU device','selected encoder runtime','FFmpeg encoders','FFmpeg filters') for row in failures)
        if use_gpu and (not devices or gpu_problems) and self.settings.get('hide_nextgen',True):
            if self.account and shutil.which('ffmpeg',path=self.service_environment.get('PATH',os.environ.get('PATH'))):
                try:self.software_ok=bool(self.run_as_service('encode-software')['ok'])
                except (OSError,ValueError,subprocess.SubprocessError):self.software_ok=False
            if self.software_ok is not False:
                overrides['USE_VAAPI']='false'
                notes.append('CPU encoding recommended: '+('fallback synthetic encode passed as rooftoptv.' if self.software_ok else 'fallback is provisional; verify after packages/account are provisioned.')+' CPU capacity remains workload dependent.')
            else:notes.append('CPU fallback also failed its synthetic probe; repair FFmpeg before installing.')
        if self.web_conflicts:
            port=self.alternative_web_port()
            if port:
                overrides['WEB_PORT']=str(port)
                notes.append('Web port %d has no current listener or competing nginx declaration; rechecked during install (not reserved).'%port)
            else:notes.append('No alternative web port verified; resolve the port conflict manually.')
        print('Listener plan: web '+(', '.join(map(str,sorted(self.web_ports))) or 'unverified')+'; backend '+str(self.settings['port']))
        print('Live TV: metadata checks do not verify broadcast playback; no tuner was claimed.')
        for note in notes:print('Suggested option: '+note)
        for _,subject,detail,remedy in failures:
            print('BLOCKER [%s] %s. %s'%(subject,detail,remedy))
        if self.stage=='installed':
            print('Next step: '+('resolve failures and rerun installed checks before starting the service.' if failures else 'installer may now start the service; live broadcast playback still needs testing.'))
            return
        args=['sudo']
        if overrides:args+=['env',*(key+'='+value for key,value in sorted(overrides.items()))]
        args+=['./install.sh']
        if self.unattended:args+=['--unattended']
        if can_install and (self.install_deps or self.missing_packages or self.conditional_packages):args+=['--install-deps']
        command=shlex.join(args)
        print('Suggested preflight command (check this proposed plan first):\n  '+command+' --preflight')
        print('Suggested install command'+(' (after that preflight passes)' if failures else '')+':\n  '+command)
        print('Existing saved configuration and explicit path/tuner overrides are retained. Suggestions do not bypass mount, permission, NextGen or backend-port blockers.')

    def run(self):
        print('Rooftop TV preflight: '+self.stage+' (read-only)' if self.stage=='plan' else 'Rooftop TV preflight: installed (before service activation)',flush=True)
        if self.host() and self.configuration():
            for check in (self.trust_and_unit,self.dependencies,self.account_check,self.media_check,self.storage_check,self.ports,self.optional_and_tuner):
                try:check()
                except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
                    self.fail(check.__name__,type(error).__name__+' while inspecting host','Inspect this feature and rerun with sudo; no configuration was changed by the checker.')
        blockers=sum(row[0]=='FAIL' for row in self.results)
        self.readiness_summary()
        return 1 if blockers else 0


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage',choices=('plan','installed'),default='plan')
    parser.add_argument('--install-deps',action='store_true')
    parser.add_argument('--unattended',action='store_true')
    parser.add_argument('--worker',choices=('storage','access','binaries','tuner','encode','encode-software','nextgen'),help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.worker:
        try:
            payload=json.loads(sys.stdin.read())
            result=worker(args.worker,payload)
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as error:
            result={'error':str(error) if isinstance(error,ValueError) else type(error).__name__+' during service-user check'}
        print(json.dumps(result))
        return 0
    return Checker(args.stage,args.install_deps,args.unattended).run()


if __name__=='__main__':
    sys.exit(main())
