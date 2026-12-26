"""Deterministic preflight fixtures: guest limits, plans, ownership, mounts, media,
network metadata and read-only checks. No host account/package/service changes.
"""
import contextlib
import importlib.util
import io
import json
import os
import posixpath
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
(ROOT/'tools/test/.work').mkdir(parents=True,exist_ok=True)
spec=importlib.util.spec_from_file_location('preflight',ROOT/'server/preflight.py')
p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)


class InstallerManifestTests(unittest.TestCase):
    def test_manifest_supplies_templates_static_files_and_new_entries(self):
        installer = (ROOT/'install.sh').read_text()
        installer = installer.replace('\n)\n', "\n 'web/fixture-extra.txt|@web/fixture-extra.txt|root|root|644|required'\n)\n", 1)
        inputs = p.installer_inputs(installer)
        self.assertIn('web/fixture-extra.txt', inputs)
        self.assertIn('server/config.json', inputs)
        self.assertIn('server/rooftoptv.nginx.conf', inputs)
        self.assertIn('server/server.py', inputs)
        self.assertNotIn('rooftoptv.apk', inputs)
        self.assertFalse(any(name.startswith('@') for name in inputs))

    def test_invalid_manifest_is_rejected(self):
        for manifest in ('', "managed_files=(\n 'bad-entry'\n)",
                         "managed_files=(\n '../outside.py|/opt/fixture|root|root|644|required'\n)"):
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                p.installer_inputs(manifest)


def runtime_fixture(name):
    with patch.dict(os.environ,ROOFTOPTV_CONFIG=str(ROOT/'tools/test/.work/preflight-unused-config.json')):
        return p.load(name,ROOT/'server/server.py')


def result(stdout='',code=0):return SimpleNamespace(stdout=stdout,stderr='',returncode=code)


class MountTests(unittest.TestCase):
    def setUp(self):
        if os.name == 'nt':
            # These values model Linux mounts, not Windows drive-relative paths.
            linux_paths = patch.object(p.os.path, 'isabs', side_effect=posixpath.isabs)
            linux_paths.start()
            self.addCleanup(linux_paths.stop)
        self.values=dict(recordings_dir='/srv/recordings/rooftoptv',recordings_mount='/srv/recordings',recordings_require_mount=True)
        self.row={'target':'/srv/recordings','id':90,'maj:min':'8:1','options':'rw,relatime','fstype':'ext4'}

    def test_off_accepts_blank_without_mount_lookup(self):
        with patch.object(p,'mount_record',side_effect=AssertionError('must not check optional mount')):
            self.assertIsNone(p.storage_mount(dict(self.values,recordings_require_mount=False,recordings_mount='')))

    def test_exact_normal_or_same_device_bind_mount_is_accepted(self):
        for fs in ('ext4','xfs','btrfs'):
            row=dict(self.row,fstype=fs)
            with patch.object(p,'mount_record',return_value=row),patch.object(p,'nearest',return_value=Path('/srv/recordings')):
                self.assertEqual(p.storage_mount(self.values)['id'],90)

    def test_missing_mount_fails_before_target_lookup(self):
        with patch.object(p,'mount_record',side_effect=ValueError('mount absent')) as check,patch.object(p,'nearest') as ancestor:
            with self.assertRaisesRegex(ValueError,'absent'):p.storage_mount(self.values)
        self.assertEqual(check.call_count,1);ancestor.assert_not_called()

    def test_nested_mount_even_same_device_is_rejected(self):
        with patch.object(p,'mount_record',side_effect=[self.row,dict(self.row,id=91)]),patch.object(p,'nearest',return_value=Path('/srv/recordings/rooftoptv')):
            with self.assertRaisesRegex(ValueError,'nested mount'):p.storage_mount(self.values)

    def test_readonly_mount_is_rejected(self):
        with patch.object(p,'mount_record',return_value=dict(self.row,options='ro,relatime')),patch.object(p,'nearest',return_value=Path('/srv/recordings')):
            with self.assertRaisesRegex(ValueError,'read-only'):p.storage_mount(self.values)

    def test_blank_root_outside_and_shared_mount_root_rejected(self):
        for changes in ({'recordings_mount':''},{'recordings_mount':'/'},{'recordings_dir':'/elsewhere'},{'recordings_dir':'/srv/recordings'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):p.storage_mount(dict(self.values,**changes))

    def test_findmnt_uses_exact_mountpoint_and_explicit_columns(self):
        with patch.object(p,'execute',return_value=result(json.dumps({'filesystems':[self.row]}))) as run:
            self.assertEqual(p.mount_record('/srv/recordings',True)['id'],90)
        self.assertIn('--mountpoint',run.call_args.args[0]);self.assertIn('TARGET,FSTYPE,OPTIONS,ID,MAJ:MIN',run.call_args.args[0])

    def test_findmnt_empty_or_wrong_target_fails(self):
        for rows in ([],[dict(self.row,target='/')]):
            with patch.object(p,'execute',return_value=result(json.dumps({'filesystems':rows}))):
                with self.assertRaises(ValueError):p.mount_record('/srv/recordings',True)


class LimitsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.read=Path.read_text

    def get(self,cgroup,**kwargs):
        def read(path,*args,**kw):
            if str(path).replace('\\','/')=='/proc/meminfo':return 'MemTotal:       67108864 kB\n'
            if str(path).replace('\\','/')=='/proc/self/cgroup':return cgroup
            return self.read(path,*args,**kw)
        with patch.object(Path,'read_text',read),patch.object(p.os,'sched_getaffinity',return_value=set(range(32)),create=True):
            return p.resources(cgroup_root=self.root,**kwargs)

    def test_v2_ancestor_quota_memory_and_service_limits(self):
        (self.root/'cgroup.controllers').write_text('cpu memory cpuset')
        parent=self.root/'guest';parent.mkdir();child=parent/'system.slice';child.mkdir()
        (parent/'cpu.max').write_text('400000 100000');(parent/'memory.max').write_text(str(4*1024**3))
        (child/'cpu.max').write_text('200000 100000');(child/'cpuset.cpus.effective').write_text('0-7')
        self.assertEqual(self.get('0::/guest/system.slice'),(2.0,4*1024**3))
        self.assertEqual(self.get('0::/guest/system.slice',unit={'MemoryMax':str(1024**3),'CPUQuotaPerSecUSec':'1500ms'}),(1.5,1024**3))

    def test_v1_limits_and_cpuset(self):
        for name in ('cpu','memory','cpuset'):(self.root/name/'guest').mkdir(parents=True)
        (self.root/'cpu/guest/cpu.cfs_quota_us').write_text('250000');(self.root/'cpu/guest/cpu.cfs_period_us').write_text('100000')
        (self.root/'memory/guest/memory.limit_in_bytes').write_text(str(2*1024**3))
        (self.root/'cpuset/guest/cpuset.cpus').write_text('0-1')
        self.assertEqual(self.get('1:cpu:/guest\n2:memory:/guest\n3:cpuset:/guest'),(2,2*1024**3))

    def test_namespaced_parent_paths_do_not_escape_visible_cgroup(self):
        (self.root/'cgroup.controllers').write_text('cpu memory')
        (self.root/'cpu.max').write_text('100000 100000');(self.root/'memory.max').write_text(str(1024**3))
        self.assertEqual(self.get('0::/../../host/guest'),(1,1024**3))
        self.assertEqual(list(p.ancestors(self.root,'/../../host')), [self.root.resolve()])

    def test_inactive_service_cgroup_is_also_considered(self):
        (self.root/'cgroup.controllers').write_text('cpu memory')
        service=self.root/'system.slice/rooftoptv.service';service.mkdir(parents=True)
        (service/'cpu.max').write_text('50000 100000')
        self.assertEqual(self.get('0::/',group='/system.slice/rooftoptv.service')[0],0.5)

    def test_checker_scope_quota_is_not_mistaken_for_service_quota(self):
        (self.root/'cgroup.controllers').write_text('cpu memory')
        caller=self.root/'checker.scope';caller.mkdir();(caller/'cpu.max').write_text('100000 100000')
        service=self.root/'system.slice/rooftoptv.service';service.mkdir(parents=True);(service/'cpu.max').write_text('400000 100000')
        self.assertEqual(self.get('0::/checker.scope',group='/system.slice/rooftoptv.service')[0],4)

    def test_unit_cpu_affinity_and_cpuset_are_applied(self):
        (self.root/'cgroup.controllers').write_text('cpu memory')
        self.assertEqual(self.get('0::/',unit={'CPUAffinity':'1-2'})[0],2)
        self.assertEqual(self.get('0::/',unit={'AllowedCPUs':'0000000f'})[0],4)

    def test_cpuset_count(self):self.assertEqual(p.cpuset_count('0-2,5,7-8'),6)


class TunerTests(unittest.TestCase):
    def test_generic_hostname_checks_both_names_even_when_lineup_advertises_ip(self):
        for alias_ok in (True,False):
            names=[]
            def resolve(name,*args,**kwargs):
                names.append(name)
                if name=='hdhr-a1b2c3d4.local' and not alias_ok:raise socket.gaierror()
                return [('ok',)]
            def fetch(url):
                return {'DeviceID':'A1B2C3D4'} if url.endswith('/discover.json') else [{'URL':'http://192.0.2.10:5004/auto/v1'}]
            response=p.tuner_probe('hdhomerun.local:8080',fetch=fetch,resolve=resolve)
            self.assertIn('hdhomerun.local',names);self.assertIn('hdhr-a1b2c3d4.local',names)
            self.assertEqual(response['name_checks']['device_resolves'],alias_ok)
            self.assertTrue(response['name_checks']['configured_resolves'])
            self.assertEqual(response['unresolved'],[]) # Advisory alias check, not capture readiness.

    def test_generic_hostname_checked_without_discovery_or_lineup(self):
        response=p.tuner_probe('HDHomeRun.local.',fetch=lambda u:(_ for _ in ()).throw(OSError()),
                               resolve=lambda *a,**k:(_ for _ in ()).throw(socket.gaierror()))
        self.assertFalse(response['name_checks']['configured_resolves'])
        self.assertIsNone(response['name_checks']['device_name'])
        self.assertIsNone(response['name_checks']['device_resolves'])

    def test_verified_device_alias_needs_only_configured_address_resolution(self):
        def fetch(url):
            return {'DeviceID':'A1B2C3D4'} if url.endswith('/discover.json') else [{'URL':'http://hdhr-a1b2c3d4.local:5004/auto/v1'}]
        names=[]
        def resolve(name,*args,**kwargs):
            names.append(name)
            if name != '192.0.2.10':raise socket.gaierror()
            return [('ok',)]
        response=p.tuner_probe('192.0.2.10:8080',fetch=fetch,resolve=resolve)
        self.assertTrue(response['lineup']);self.assertEqual(response['unresolved'],[])
        self.assertEqual(names,['192.0.2.10'])
        self.assertNotIn('name_checks',response)

    def test_metadata_only_and_advertised_local_name_resolution(self):
        opened=[]
        def fetch(url):
            opened.append(url)
            return {'DeviceID':'test'} if url.endswith('/discover.json') else [{'URL':'http://device.local:5004/auto/v5.1'}]
        with patch.object(p.socket,'create_connection',side_effect=AssertionError('must not open a stream')):
            response=p.tuner_probe('configured.local',fetch=fetch,resolve=lambda *a,**k:[('ok',)])
        self.assertEqual(opened,['http://configured.local/discover.json','http://configured.local/lineup.json'])
        self.assertEqual(response,{'discovery':True,'lineup':True,'stream_hosts':1,'unresolved':[]})

    def test_discovery_failure_is_separate_from_working_lineup(self):
        def fetch(url):
            if url.endswith('discover.json'):raise OSError('not available')
            return [{'URL':'http://advertised.local:5004/auto/v1'}]
        response=p.tuner_probe('device',fetch=fetch,resolve=lambda *a,**k:(_ for _ in ()).throw(socket.gaierror()))
        self.assertFalse(response['discovery']);self.assertTrue(response['lineup']);self.assertEqual(response['unresolved'],['advertised.local'])

    def test_unreachable_or_empty_tuner_does_not_raise(self):
        for fetch in (lambda u:(_ for _ in ()).throw(OSError()),lambda u:[]):
            response=p.tuner_probe('offline',fetch=fetch)
            self.assertFalse(response['lineup'])


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.output=io.StringIO();self.silence=contextlib.redirect_stdout(self.output);self.silence.__enter__();self.addCleanup(self.silence.__exit__,None,None,None)
        self.c=p.Checker();self.c.distro='ubuntu'
        self.c.settings=dict(recordings_dir='/var/lib/rooftoptv/recordings',recordings_mount='',recordings_require_mount=False,
                             use_vaapi=False,hw_decode=False,hide_nextgen=True,nextgen_tools_dir='',xmltv_file='',tuner_host='offline',vaapi_device='/dev/dri/renderD128')
        self.c.plan=dict(nginx='server {\n listen 8108;\n}',webroot='/var/www/rooftoptv')
        self.c.settings['port']=8109

    def statuses(self,subject):return [x[0] for x in self.c.results if x[1]==subject]

    def test_planned_package_warns_but_installed_missing_binary_blocks(self):
        def which(name,**kwargs):return None if name=='ffprobe' else '/usr/bin/'+name
        with patch.object(p.shutil,'which',side_effect=which),patch.object(p,'execute',return_value=result('version 1')),patch.object(p.ssl,'create_default_context',return_value=SimpleNamespace(cert_store_stats=lambda:{'x509_ca':1})):
            self.c.install_deps=True;self.c.dependencies()
            self.assertEqual(self.statuses('ffprobe'),['WARN']);self.assertIn('ffprobe',self.c.pending)
            self.c.results=[];self.c.stage='installed';self.c.dependencies()
            self.assertEqual(self.statuses('ffprobe'),['FAIL'])

    def test_non_opted_missing_package_blocks(self):
        with patch.object(p.shutil,'which',side_effect=lambda n,**k:None if n=='nginx' else '/usr/bin/'+n),patch.object(p,'execute',return_value=result('version 1')):
            self.c.dependencies()
        self.assertEqual(self.statuses('nginx'),['FAIL'])

    def test_own_listener_and_shared_nginx_upgrade_accepted(self):
        self.c.unit={'MainPID':'123'}
        def run(args,**kw):
            return result('LISTEN 0 1 *:8108 *:* users:(("nginx",pid=9,fd=3))' if 'sport = :8108' in args else 'LISTEN 0 1 127.0.0.1:8109 *:* users:(("python3",pid=123,fd=4))')
        with patch.object(p.shutil,'which',return_value='/usr/bin/ss'),patch.object(p,'execute',side_effect=run),patch.object(Path,'is_file',return_value=False):self.c.ports()
        self.assertFalse(any(x[0]=='FAIL' for x in self.c.results))

    def test_other_listener_and_unidentified_owner_block(self):
        for text in ('LISTEN 0 1 *:8109 *:* users:(("other",pid=5,fd=3))','LISTEN 0 1 *:8109 *:*'):
            self.c.results=[]
            with patch.object(p.shutil,'which',return_value='/usr/bin/ss'),patch.object(p,'execute',return_value=result(text)):self.c.ports()
            self.assertIn('FAIL',self.statuses('port 8109'))

    def test_nginx_and_backend_same_port_blocks(self):
        self.c.settings['port']=8108;self.c.ports()
        self.assertEqual(self.statuses('ports'),['FAIL'])

    def test_missing_tuner_is_advisory_and_disabled_options_are_skipped(self):
        with patch.object(p,'tuner_probe',return_value={'discovery':False,'lineup':False,'stream_hosts':0,'unresolved':[]}):self.c.optional_and_tuner()
        self.assertEqual(self.statuses('NextGen tooling'),['SKIP']);self.assertEqual(self.statuses('XMLTV'),['SKIP'])
        self.assertEqual(self.statuses('HDHomeRun lineup'),['WARN']);self.assertFalse(any(x[0]=='FAIL' for x in self.c.results))

    def test_generic_device_hostname_warning_does_not_block_verified_capture(self):
        response={'discovery':True,'lineup':True,'stream_hosts':1,'unresolved':[],
            'name_checks':{'configured_name':'hdhomerun.local','configured_resolves':True,
                'device_name':'hdhr-a1b2c3d4.local','device_resolves':False}}
        with patch.object(p,'tuner_probe',return_value=response):self.c.optional_and_tuner()
        self.assertEqual(self.statuses('HDHomeRun configured hostname'),['PASS'])
        self.assertEqual(self.statuses('HDHomeRun device hostname'),['WARN'])
        self.assertEqual(self.statuses('advertised streaming names'),['PASS'])
        self.assertFalse(any(x[0]=='FAIL' for x in self.c.results))

    def test_selected_nextgen_without_tools_blocks(self):
        self.c.settings['hide_nextgen']=False
        with patch.object(p,'tuner_probe',return_value={'discovery':False,'lineup':False,'stream_hosts':0,'unresolved':[]}):self.c.optional_and_tuner()
        self.assertEqual(self.statuses('NextGen tooling'),['FAIL'])

    def test_missing_xmltv_warns_because_builtin_fallback_exists(self):
        self.c.account=True;self.c.settings['xmltv_file']='/guide/sd.xml'
        def service(action,payload=None):
            return {'/guide/sd.xml':False} if action=='access' else {'discovery':False,'lineup':False,'stream_hosts':0,'unresolved':[]}
        with patch.object(self.c,'run_as_service',side_effect=service):self.c.optional_and_tuner()
        self.assertEqual(self.statuses('XMLTV'),['WARN'])

    def test_listing_encoder_does_not_override_failed_runtime_probe(self):
        self.c.account=True;self.c.media={'encoders':{'libx264'}}
        with patch.object(p.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(p,'execute',return_value=result('libx264')),patch.object(self.c,'run_as_service',return_value={'ok':False}):self.c.media_check()
        self.assertEqual(self.statuses('FFmpeg encoders'),['PASS']);self.assertEqual(self.statuses('selected encoder runtime'),['FAIL'])

    def test_unselected_gpu_is_not_probed(self):
        self.c.account=True;self.c.media={}
        with patch.object(p.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(p.os,'stat',side_effect=AssertionError('GPU must not be inspected')),patch.object(self.c,'run_as_service',return_value={'ok':True}):self.c.media_check()
        self.assertEqual(self.statuses('selected encoder runtime'),['PASS']);self.assertEqual(self.statuses('GPU device'),[])

    def test_storage_absent_mount_stops_before_any_storage_probe(self):
        with patch.object(p,'storage_mount',side_effect=ValueError('mount absent')),patch.object(p.shutil,'disk_usage') as disk,patch.object(self.c,'run_as_service') as service:self.c.storage_check()
        disk.assert_not_called();service.assert_not_called();self.assertEqual(self.statuses('recording mount'),['FAIL'])

    def test_synthetic_encodes_do_not_create_files_or_open_tuner(self):
        self.c.settings['use_vaapi']=False
        with patch.object(p,'execute',return_value=result()) as run:
            self.assertTrue(p.synthetic(self.c.settings))
        args=run.call_args.args[0]
        self.assertIn('libx264',args);self.assertEqual(args[-3:],['-f','null','-']);self.assertNotIn('-y',args)
        self.assertFalse(any('http' in x for x in args))

    def test_non_linux_standalone_is_nonzero_and_never_provisions(self):
        # sys is shared with shutil. On Linux, spoofing win32 otherwise makes
        # shutil.which import Windows-only internals while building the summary.
        with patch.object(p.sys,'platform','win32'),patch.object(p.shutil,'which',return_value=None),patch.object(p,'execute',side_effect=AssertionError('no command allowed')):
            self.assertEqual(self.c.run(),1)

    def test_decimal_recording_cutoff_matches_runtime_below_at_and_above(self):
        runtime=runtime_fixture('decimal_cutoff_runtime')
        self.c.settings['dvr_min_free_gb']=runtime.cfg['dvr_min_free_gb']=5
        self.c.plan.update(state_parent='/state',hls='/hls',rec='/recordings')
        self.c.account=False
        for free in (4_999_999_999,5_000_000_000,5_000_000_001):
            with self.subTest(free=free):
                self.c.results=[]
                with patch.object(p,'storage_mount',return_value=None),patch.object(p,'nearest',return_value=ROOT),patch.object(p.shutil,'disk_usage',return_value=SimpleNamespace(free=free)),patch.object(p.os,'statvfs',return_value=SimpleNamespace(f_favail=100,f_files=200,f_bavail=100),create=True),patch.object(Path,'is_dir',return_value=True):
                    self.c.storage_check()
                warnings=[r for r in self.c.results if r[1]=='recordings' and 'DVR admission threshold' in r[2]]
                with patch.object(runtime,'recording_storage_problem',return_value=None),patch.object(runtime,'disk_info',return_value={'free':free}):
                    blocked=runtime.drive_problem() is not None
                self.assertEqual(bool(warnings),free<5_000_000_000)
                self.assertEqual(bool(warnings),blocked)
                if warnings:self.assertIn('5 decimal GB',warnings[0][2])
                display=next(r[2] for r in self.c.results if r[1]=='recordings filesystem')
                self.assertIn('%.2f GiB' % (free/1024**3),display)

    def test_adaptive_failure_is_advisory_when_base_encode_works(self):
        self.c.account=True;self.c.media={'encoders':{'libx264'},'adaptive_filters':{'asplit'}}
        def service(action,*args):return {'Python':True,'ffmpeg':True,'ffprobe':True} if action=='binaries' else {'ok':True}
        with patch.object(p.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(p,'execute',return_value=result('libx264')),patch.object(self.c,'run_as_service',side_effect=service):self.c.media_check()
        self.assertEqual(self.statuses('adaptive quality'),['WARN']);self.assertFalse(any(r[0]=='FAIL' for r in self.c.results))

    def test_gpu_failure_blocks_without_automatic_software_fallback(self):
        self.c.account=True;self.c.settings['use_vaapi']=True;self.c.media={}
        def service(action,*args):return {'Python':True,'ffmpeg':True,'ffprobe':True} if action=='binaries' else {'ok':False}
        with patch.object(p.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(p.os,'stat',return_value=SimpleNamespace(st_mode=stat.S_IFCHR)),patch.object(self.c,'run_as_service',side_effect=service):self.c.media_check()
        self.assertEqual(self.statuses('selected encoder runtime'),['FAIL'])

    def test_planned_group_fix_defers_gpu_probe_but_never_poststage(self):
        self.c.account=True;self.c.group_changes=['render'];self.c.settings['use_vaapi']=True;self.c.media={}
        def service(action,*args):return {'Python':True,'ffmpeg':True,'ffprobe':True} if action=='binaries' else {'ok':False}
        with patch.object(p.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(p.os,'stat',return_value=SimpleNamespace(st_mode=stat.S_IFCHR)),patch.object(self.c,'run_as_service',side_effect=service):
            self.c.media_check();self.assertEqual(self.statuses('selected encoder runtime'),['WARN'])
            self.c.results=[];self.c.stage='installed';self.c.media_check();self.assertEqual(self.statuses('selected encoder runtime'),['FAIL'])

    def test_failed_service_binary_blocks_even_when_encode_works(self):
        self.c.account=True;self.c.media={}
        def service(action,*args):return {'Python':True,'ffmpeg':True,'ffprobe':False} if action=='binaries' else {'ok':True}
        with patch.object(p.shutil,'which',return_value='/usr/bin/ffmpeg'),patch.object(self.c,'run_as_service',side_effect=service):self.c.media_check()
        self.assertIn('FAIL',self.statuses('service binary'))

    def test_other_nginx_site_on_same_port_is_not_silently_reused(self):
        self.c.settings['port']=8109
        def text(path,*a,**kw):return 'server { listen 8108; }'
        with patch.object(p.shutil,'which',return_value='/usr/bin/ss'),patch.object(p,'execute',return_value=result('LISTEN 0 1 *:8108 *:* users:(("nginx",pid=9,fd=3))')),patch.object(Path,'is_file',return_value=True),patch.object(Path,'read_text',text):self.c.ports()
        self.assertEqual(self.statuses('nginx port 8108'),['FAIL'])

    def test_derived_capabilities_follow_actual_playback_recording_builders(self):
        runtime=runtime_fixture('preflight_media_fixture')
        settings=dict(runtime.DEFAULTS,use_vaapi=False)
        media=p.required_media(runtime,settings)
        self.assertEqual(media['encoders'],{'libx264','aac'})
        self.assertTrue({'yadif','scale','aresample'}.issubset(media['filters']))
        self.assertNotIn('h264_vaapi',media['encoders'])
        media=p.required_media(runtime,dict(settings,use_vaapi=True))
        self.assertEqual(media['encoders'],{'h264_vaapi','aac'})
        self.assertTrue({'deinterlace_vaapi','hwupload','scale_vaapi'}.issubset(media['filters']))
        self.assertTrue({'asplit','split'}.issubset(media['adaptive_filters']))

    def test_unit_config_override_blocks_without_printing_environment_values(self):
        self.c.unit={}
        def read(path,*args,**kwargs):
            if path.name=='rooftoptv.service':return 'User=rooftoptv\nExecStart=/usr/bin/python3 /opt/rooftoptv/server.py'
            return 'ROOFTOPTV_CONFIG=/different/config.json\nPRIVATE_VALUE=must-not-appear'
        with patch.object(p.os.path,'lexists',return_value=False),patch.object(Path,'exists',return_value=True),patch.object(Path,'read_text',read),patch.object(p,'execute',return_value=result()):self.c.trust_and_unit()
        self.assertEqual(self.statuses('service config precedence'),['FAIL'])
        self.assertNotIn('must-not-appear',self.output.getvalue());self.assertNotIn('/different/config.json',self.output.getvalue())

    def test_inactive_private_mount_override_is_not_claimed_verified(self):
        self.c.unit={'BindPaths':'/storage:/srv/recordings','MainPID':'0'}
        with patch.object(p.os.path,'lexists',return_value=False),patch.object(Path,'exists',return_value=False),patch.object(Path,'read_text',return_value='User=rooftoptv\nExecStart=/usr/bin/python3 /opt/rooftoptv/server.py'),patch.object(p,'execute',return_value=result()):self.c.trust_and_unit()
        self.assertEqual(self.statuses('service namespace'),['FAIL'])


class SummaryTests(unittest.TestCase):
    def setUp(self):
        CheckerTests.setUp(self)
        self.c.dependencies_checked=True
    def summary(self,devices=False):
        with patch.object(Path,'glob',return_value=[]),patch.object(Path,'stat',side_effect=None if devices else OSError('absent'),return_value=SimpleNamespace(st_mode=stat.S_IFCHR)),patch.object(p.shutil,'which',return_value='/usr/bin/tool'):
            self.c.readiness_summary()
        return self.output.getvalue()

    def test_summary_lists_unique_packages_and_requires_opt_in(self):
        self.c.missing_packages={'ffmpeg','acl'}
        text=self.summary()
        self.assertIn('Dependencies still needed: acl, ffmpeg',text)
        self.assertIn('--install-deps',text)
        self.assertIn('READY FOR PROVISIONING',text)

    def test_no_gpu_suggests_software_without_mutating_settings(self):
        self.c.settings['use_vaapi']=True
        text=self.summary()
        self.assertIn('USE_VAAPI=false',text)
        self.assertIn('fallback is provisional',text)
        self.assertTrue(self.c.settings['use_vaapi'])

    def test_gpu_device_does_not_imply_working_encoder(self):
        self.c.settings['use_vaapi']=True
        text=self.summary(devices=True)
        self.assertIn('presence alone does not verify',text)
        self.assertIn('runtime not yet verified',text)
        self.assertNotIn('USE_VAAPI=false',text)

    def test_verified_gpu_is_retained(self):
        self.c.settings['use_vaapi']=True;self.c.encoder_ok=True
        text=self.summary(devices=True)
        self.assertIn('runtime verified as rooftoptv',text)
        self.assertNotIn('USE_VAAPI=false',text)

    def test_failed_cpu_fallback_is_not_recommended(self):
        self.c.settings['use_vaapi']=True;self.c.account=True
        with patch.object(self.c,'run_as_service',return_value={'ok':False}) as worker:
            text=self.summary()
        self.assertEqual(worker.call_args.args[0],'encode-software')
        self.assertIn('CPU fallback also failed',text)
        self.assertNotIn('USE_VAAPI=false',text)

    def test_working_cpu_fallback_is_verified_without_changing_gpu_plan(self):
        self.c.settings['use_vaapi']=True;self.c.account=True
        with patch.object(self.c,'run_as_service',return_value={'ok':True}):
            text=self.summary()
        self.assertIn('fallback synthetic encode passed as rooftoptv',text)
        self.assertIn('USE_VAAPI=false',text)
        self.assertTrue(self.c.settings['use_vaapi'])

    def test_invalid_plan_prints_no_install_command(self):
        self.c.settings['vaapi_device']=None
        self.c.fail('install plan','invalid config','Correct the configuration.')
        text=self.summary()
        self.assertIn('No install command can be validated yet',text)
        self.assertNotIn('./install.sh',text)

    def test_no_software_recommendation_when_nextgen_requires_gpu(self):
        self.c.settings.update(use_vaapi=True,hide_nextgen=False)
        text=self.summary()
        self.assertNotIn('USE_VAAPI=false',text)

    def test_port_suggestion_preserves_explicit_paths_and_quotes_shell(self):
        self.c.web_conflicts={8108};self.c.web_ports={8108}
        self.c.fail('recording mount','absent','Mount the required drive first.')
        with patch.dict(os.environ,{'REC_DIR':"/srv/recordings/Viewer's TV",'REC_REQUIRE_MOUNT':'true','PRIVATE_TOKEN':'do-not-print'},clear=True),patch.object(self.c,'alternative_web_port',return_value=8110):
            text=self.summary()
        self.assertIn('WEB_PORT=8110',text)
        self.assertIn('REC_REQUIRE_MOUNT=true',text)
        self.assertNotIn('do-not-print',text)
        self.assertIn('Mount the required drive first',text)
        self.assertIn('after that preflight passes',text)
        command=text.split('Suggested preflight command (check this proposed plan first):\n  ')[1].splitlines()[0]
        self.assertIn("REC_DIR=/srv/recordings/Viewer's TV",p.shlex.split(command))

    def test_alternative_port_checks_listeners_and_nginx_without_binding(self):
        self.c.web_ports={8108}
        def run(args,**kwargs):return result('occupied' if args[-1]=='sport = :8110' else '')
        with patch.object(p.shutil,'which',return_value='/usr/bin/ss'),patch.object(p,'execute',side_effect=run),patch.object(p,'nginx_conflicts',side_effect=lambda port:['other-site'] if port==8111 else []),patch.object(p.socket,'socket',side_effect=AssertionError('must not bind')):
            self.assertEqual(self.c.alternative_web_port(),8112)

    def test_installed_summary_never_suggests_reinstall(self):
        self.c.stage='installed'
        text=self.summary()
        self.assertIn('READY FOR SERVICE START',text)
        self.assertNotIn('./install.sh',text)

    def test_software_worker_uses_a_copy_of_settings_and_discards_output(self):
        self.c.settings.update(use_vaapi=True,hw_decode=True)
        with patch.object(p,'synthetic',return_value=True) as encode:
            self.assertEqual(p.worker('encode-software',{'settings':self.c.settings}),{'ok':True})
        self.assertFalse(encode.call_args.args[0]['use_vaapi'])
        self.assertFalse(encode.call_args.args[0]['hw_decode'])
        self.assertTrue(self.c.settings['use_vaapi']);self.assertTrue(self.c.settings['hw_decode'])

    def test_unattended_and_interactive_recommendations(self):
        for unattended in (False, True):
            for install_deps in (False, True):
                with self.subTest(unattended=unattended, install_deps=install_deps):
                    self.output.seek(0); self.output.truncate()
                    self.c.unattended=unattended
                    self.c.install_deps=install_deps
                    text=self.summary()
                    commands=[p.shlex.split(line.strip()) for line in text.splitlines() if line.startswith('  sudo')]
                    self.assertEqual(len(commands),2)
                    for args in commands:
                        self.assertEqual('--unattended' in args,unattended)
                        self.assertEqual('--install-deps' in args,install_deps)
                    self.assertIn('--preflight',commands[0])
                    self.assertNotIn('--preflight',commands[1])

    def test_selected_dependency_install_option_is_preserved(self):
        self.c.install_deps=True
        text=self.summary()
        self.assertIn('./install.sh --install-deps --preflight',text)


class FullPlanTests(unittest.TestCase):
    def test_fresh_plan_runs_checks_without_provisioning_when_tuner_absent(self):
        self.check_plan_without_tuner(include_xmltv=True)

    def test_existing_config_can_omit_optional_xmltv_setting(self):
        self.check_plan_without_tuner(include_xmltv=False)

    def check_plan_without_tuner(self, include_xmltv):
        if os.name == 'nt':
            linux_paths = patch.object(p.os.path, 'isabs', side_effect=posixpath.isabs)
            linux_paths.start()
            self.addCleanup(linux_paths.stop)
        original_exists = Path.exists
        isolated_exists = patch.object(Path, 'exists', autospec=True, side_effect=lambda path:
                                      False if str(path) == '/etc/rooftoptv/config.json' else original_exists(path))
        isolated_exists.start()
        self.addCleanup(isolated_exists.stop)
        runtime=runtime_fixture('preflight_full_plan_runtime')
        values=dict(runtime.DEFAULTS,use_vaapi=False,xmltv_file='')
        if not include_xmltv:
            values.pop('xmltv_file')
        plan=dict(config=values,nginx='server {\nlisten 8108;\n}',rec=values['recordings_dir'],mount='',hls=values['hls_dir'],
                  state=values['state_file'],state_parent=str(Path(values['state_file']).parent),webroot='/var/www/rooftoptv',require_mount=False)
        support=SimpleNamespace(plan=lambda:plan,server=lambda config:runtime)
        checker=p.Checker()
        def account():checker.report('WARN','service account','PLANNED: create rooftoptv')
        def host():checker.distro='ubuntu';return True
        def execute(args,**kwargs):
            self.assertNotIn(args[0],('apt-get','install','mkdir','chmod','chown','mount','usermod','useradd'))
            if args[0]=='ss':return result()
            return result('all libx264 aac yadif scale aresample hls mpegts mp4 null mpeg2video h264 ac3 eac3 file http tcp pipe version')
        with contextlib.redirect_stdout(io.StringIO()),patch.object(p.ssl,'create_default_context',return_value=SimpleNamespace(cert_store_stats=lambda:{'x509_ca':1})),patch.object(checker,'host',side_effect=host),patch.object(checker,'trust_and_unit'),patch.object(p,'nginx_conflicts',return_value=[]),patch.object(checker,'account_check',side_effect=account),patch.object(p,'load',return_value=support),patch.object(p.shutil,'which',side_effect=lambda n,**k:'/usr/bin/'+n),patch.object(p,'execute',side_effect=execute),patch.object(p,'storage_mount',return_value=None),patch.object(p,'nearest',return_value=ROOT),patch.object(p.os,'statvfs',return_value=SimpleNamespace(f_favail=10000,f_files=20000,f_bavail=10000),create=True),patch.object(p.shutil,'disk_usage',return_value=SimpleNamespace(free=20*1024**3)),patch.object(p,'tuner_probe',return_value={'discovery':False,'lineup':False,'stream_hosts':0,'unresolved':[]}):
            self.assertEqual(checker.run(),0,checker.results)
        self.assertTrue(any(row[1]=='HDHomeRun lineup' and row[0]=='WARN' for row in checker.results))
        self.assertTrue(any('PLANNED' in row[2] for row in checker.results))


class BindRuntimeTests(unittest.TestCase):
    def test_runtime_uses_findmnt_only_when_stat_mount_test_does_not_detect_bind(self):
        runtime=runtime_fixture('preflight_bind_runtime')
        with patch.object(runtime.os.path,'ismount',return_value=False),patch.object(runtime.sys,'platform','linux'),patch.object(runtime.subprocess,'run',return_value=result()) as run:
            self.assertTrue(runtime.recording_mount_present('/srv/recordings'))
        self.assertIn('--mountpoint',run.call_args.args[0])
        with patch.object(runtime.os.path,'ismount',return_value=True),patch.object(runtime.subprocess,'run',side_effect=AssertionError('no extra command needed')):
            self.assertTrue(runtime.recording_mount_present('/srv/recordings'))

    def test_failed_findmnt_is_fail_closed(self):
        runtime=runtime_fixture('preflight_bind_fail_runtime')
        with patch.object(runtime.os.path,'ismount',return_value=False),patch.object(runtime.sys,'platform','linux'),patch.object(runtime.subprocess,'run',side_effect=OSError('missing findmnt')):
            self.assertFalse(runtime.recording_mount_present('/srv/recordings'))


class ReadOnlyStorageTests(unittest.TestCase):
    def test_readonly_worker_does_not_create_probe_files(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work') as directory:
            root=Path(directory);hls=root/'hls';rec=root/'rec';hls.mkdir();rec.mkdir()
            settings=dict(state_file=str(root/'state.json'),hls_dir=str(hls),recordings_dir=str(rec),recordings_require_mount=False)
            before=list(root.rglob('*'))
            with patch.object(p,'storage_mount',return_value=None),patch('tempfile.mkstemp',side_effect=AssertionError('standalone may not write')):
                response=p.worker('storage',{'settings':settings,'write_probe':False})
            self.assertTrue(all(row['access'] for row in response['paths']));self.assertEqual(before,list(root.rglob('*')))

    def test_missing_paths_stay_missing(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work') as directory:
            root=Path(directory)
            settings=dict(state_file=str(root/'missing/state.json'),hls_dir=str(root/'hls'),recordings_dir=str(root/'rec'),recordings_require_mount=False)
            with patch.object(p,'storage_mount',return_value=None):response=p.worker('storage',{'settings':settings,'write_probe':False})
            self.assertTrue(all(not row['exists'] for row in response['paths']));self.assertEqual(list(root.iterdir()),[])


if __name__=='__main__':unittest.main()
