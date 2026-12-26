"""Root-only, explicit isolated Linux systemd + real tmpfs/FFmpeg acceptance.

Run from a source snapshot on a host already providing the rooftoptv account,
Python, FFmpeg and systemd. Creates only a unique /var/tmp tree and transient unit.
Live config/data are hidden by private namespace binds and are never modified.
Uses a synthetic loopback tuner. No real tuner, nginx or installed service restart.
"""
import argparse
import hashlib
import http.server
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-systemd-test',action='store_true',required=True)
    args=parser.parse_args()
    assert os.geteuid()==0 and os.name=='posix','Root Linux required for isolated mounts'
    source=Path(__file__).resolve().parents[2]
    account=pwd.getpwnam('rooftoptv')
    token=uuid.uuid4().hex[:10]
    unit='rooftoptv-storage-acceptance-'+token
    scratch=Path(tempfile.mkdtemp(prefix=unit+'-',dir='/var/tmp'))
    assert scratch.parent==Path('/var/tmp') and scratch.name.startswith(unit+'-')
    scratch.chmod(0o755)
    data=scratch/'data';configdir=scratch/'config';data.mkdir();configdir.mkdir()
    for folder in (data,configdir):os.chown(folder,account.pw_uid,account.pw_gid)
    configpath=configdir/'config.json'
    config=json.loads((source/'server/config.json').read_text())
    assert config['recordings_dir']=='/var/lib/rooftoptv/recordings'
    assert config['recordings_mount']=='' and config['recordings_require_mount'] is False
    config.update(port=18119,tuner_host='127.0.0.1:18118',use_vaapi=False,
                  segment_seconds=1,playback_rendition_limit=0,dvr_min_free_gb=0,
                  dvr_pad_start=0,dvr_pad_end=0)
    configpath.write_text(json.dumps(config));os.chown(configpath,account.pw_uid,account.pw_gid);configpath.chmod(0o640)
    # Evidence contains hashes/IDs/results only, never an installed config dump.
    livepath=Path('/etc/rooftoptv/config.json')
    livehash=hashlib.sha256(livepath.read_bytes()).hexdigest() if livepath.exists() else None
    results=[];fixture=None;started=False
    def run(*args,check=True):return subprocess.run(args,check=check,capture_output=True,text=True)
    def check(label,ok):
        assert ok,label
        results.append(label);print('PASS '+label,flush=True)
    def wait(fn,label,timeout=40):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            try:
                value=fn()
                if value:return value
            except (OSError,urllib.error.URLError,ValueError,StopIteration):pass
            time.sleep(.25)
        raise AssertionError('Timed out: '+label)
    def api(path,body=None,expected=200):
        request=urllib.request.Request('http://127.0.0.1:18119'+path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={'Content-Type':'application/json'})
        try:
            response=urllib.request.urlopen(request,timeout=5)
        except urllib.error.HTTPError as error:response=error
        value=json.load(response)
        assert response.status==expected,(path,response.status,value)
        return value
    def pid():return run('systemctl','show',unit,'-p','MainPID','--value').stdout.strip()
    def ns(*args):return run('nsenter','-t',pid(),'-m','--',*args)
    def restart():
        old=pid();run('systemctl','restart',unit)
        wait(lambda:api('/api/info'),'service restart')
        check('real systemd restart changes the isolated service PID',pid()!=old)
    def status(rid):return next(x for x in api('/api/dvr')['items'] if x['id']==rid)
    def record(label,seconds=12):
        before=fixture.streams
        value=api('/api/dvr/record',{'guide':'5.1','now':True,'pe':time.time()+120,'t':label})
        rid=value['id'] if 'id' in value else value['item']['id']
        wait(lambda:fixture.streams>before,'real FFmpeg synthetic input')
        wait(lambda:ns('python3','-c',
            'from pathlib import Path; import json; c=json.load(open("/etc/rooftoptv/config.json")); '
            'q=Path(c["recordings_dir"])/'+repr(rid)+'; '
            'print(sum(1 for f in q.glob("*.ts")))').stdout.strip() not in ('','0'), 'recording HLS output')
        time.sleep(seconds)
        return rid
    def finish(rid,label):
        api('/api/dvr/cancel/'+rid,{})
        item=wait(lambda:status(rid) if status(rid)['status'] in ('done','failed') else None,'recording stop')
        check(label,item['status']=='done' and item.get('dur',0)>=10 and item.get('bytes',0)>0)
    try:
        media=scratch/'synthetic.ts'
        run('ffmpeg','-v','error','-f','lavfi','-i','testsrc2=size=160x90:rate=10',
            '-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','90',
            '-c:v','libx264','-preset','ultrafast','-g','10','-c:a','aac','-f','mpegts',str(media))
        payload=media.read_bytes()
        class Tuner(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith('/stream.ts'):
                    self.server.streams+=1
                    self.send_response(200);self.send_header('Content-Type','video/mp2t');self.end_headers()
                    begin=time.monotonic();rate=len(payload)/90
                    try:
                        for offset in range(0,len(payload),188*30):
                            due=begin+offset/rate
                            if due>time.monotonic():time.sleep(due-time.monotonic())
                            self.wfile.write(payload[offset:offset+188*30]);self.wfile.flush()
                    except (BrokenPipeError,ConnectionResetError):pass
                    return
                value=[{'GuideNumber':'5.1','GuideName':'Synthetic fixture','HD':1,
                        'URL':'http://127.0.0.1:18118/stream.ts'}] if self.path.startswith('/lineup.json') else {}
                body=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def log_message(self,*args):pass
        fixture=http.server.ThreadingHTTPServer(('127.0.0.1',18118),Tuner);fixture.daemon_threads=True;fixture.streams=0
        threading.Thread(target=fixture.serve_forever,daemon=True).start()
        run('systemd-run','--unit='+unit,'--property=User=rooftoptv','--property=Group=rooftoptv',
            '--property=PrivateMounts=yes','--property=UMask=0022','--property=TimeoutStopSec=25',
            '--property=BindPaths='+str(data)+':/var/lib/rooftoptv '+str(configdir)+':/etc/rooftoptv',
            '--setenv=ROOFTOPTV_CONFIG=/etc/rooftoptv/config.json','--setenv=PYTHONDONTWRITEBYTECODE=1',
            '/usr/bin/python3',str(source/'server/server.py'))
        started=True;wait(lambda:api('/api/info'),'fresh service')
        restart()
        view=api('/api/config');saved={i['key']:i['value'] for i in view['items']}
        check('fresh blank mount/off defaults survive a real service restart',saved['recordings_mount']=='' and saved['recordings_require_mount'] is False)
        rid=record('fresh-defaults');finish(rid,'fresh defaults produce a real playable-length HLS recording after restart')
        check('fresh recording folder belongs to the actual rooftoptv service account',(data/'recordings').stat().st_uid==account.pw_uid)

        mount='/var/lib/rooftoptv/drive';protected=mount+'/recordings'
        ns('mkdir','-p',mount)
        def mount_drive():ns('mount','-t','tmpfs','-o',f'size=64m,mode=0755,uid={account.pw_uid},gid={account.pw_gid}','rooftoptv-storage-fixture',mount)
        mount_drive()
        api('/api/config',dict(recordings_dir=protected,recordings_mount=mount,recordings_require_mount=True))
        restart();mount_drive()
        api('/api/config',{'recordings_dir':protected})
        nested=mount+'/nested';ns('mkdir',nested);ns('mount','-t','tmpfs','-o','size=4m','nested-fixture',nested)
        bad=api('/api/config',{'recordings_dir':nested+'/recordings'},expected=400)
        check('protected folder on a nested different filesystem is rejected','different filesystem' in str(bad))
        ns('umount',nested)
        rid=record('protected-drive')
        check('protected mounted filesystem accepts recording',status(rid)['status']=='recording')
        ns('umount','-l',mount)
        stopped=wait(lambda:status(rid) if status(rid)['status']!='recording' else None,'active writer stops after unmount')
        check('active recording stops when the real mount disappears','mount' in stopped.get('note',''))
        check('lazy unmount never creates recordings on the underlying system filesystem',list((data/'drive').iterdir())==[])
        before=fixture.streams
        value=api('/api/dvr/record',{'guide':'5.1','now':True,'pe':time.time()+90,'t':'must-block'})
        blocked=value['id'] if 'id' in value else value['item']['id']
        wait(lambda:status(blocked)['status']=='failed','new recording blocked while absent')
        check('absent drive blocks before FFmpeg capture and leaves underlying directory empty',fixture.streams==before and list((data/'drive').iterdir())==[])

        blocked_parent=data/'permission-denied';blocked_parent.mkdir(mode=0o700)
        invalid=api('/api/config',dict(recordings_dir='/var/lib/rooftoptv/permission-denied/child',recordings_mount='',recordings_require_mount=False),expected=400)
        check('custom inaccessible parent reports service-account permission error','rooftoptv cannot create or use' in str(invalid) and not (blocked_parent/'child').exists())
        api('/api/config',dict(recordings_dir='/var/lib/rooftoptv/custom/nested',recordings_mount='',recordings_require_mount=False))
        check('custom missing folder is created with service ownership',(data/'custom/nested').stat().st_uid==account.pw_uid)
        restart()
        rid=record('custom-no-mount');finish(rid,'unchecked blank mount permits custom-folder recording after save/reload/restart')
        check('installed Rooftop TV config unchanged',livehash is None or hashlib.sha256(livepath.read_bytes()).hexdigest()==livehash)
        print(json.dumps({'result':'PASS','checks':results,'source_sha256':hashlib.sha256((source/'server/server.py').read_bytes()).hexdigest()},indent=2),flush=True)
    finally:
        if started:
            run('systemctl','stop',unit,check=False)
            journal=run('journalctl','-u',unit,'--no-pager','-n','100',check=False).stdout
            print('ISOLATED SERVICE LOG\n'+journal,flush=True)
            run('systemctl','reset-failed',unit,check=False)
        if fixture:fixture.shutdown();fixture.server_close()
        # Only the explicit, verified disposable test directory may be removed.
        if scratch.parent==Path('/var/tmp') and scratch.name.startswith(unit+'-'):
            shutil.rmtree(scratch)


if __name__=='__main__':main()
