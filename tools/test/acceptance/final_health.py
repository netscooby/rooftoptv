import sys
import json,pathlib,urllib.request,subprocess,time,hashlib,os
root=pathlib.Path(sys.argv[1]);base='http://127.0.0.1:8108'
def get(path):
    with urllib.request.urlopen(base+path,timeout=30) as r:return json.load(r)
dvr=get('/api/dvr');items=dvr['items'];assert len(items)>=2
assert not any(x['status'] in ('recording','scheduled') for x in items),[(x['id'],x['status']) for x in items]
for _ in range(20):
    status=get('/api/status')
    if status['tuners']['used']==0 and not status['recordings'] and not status['sessions'] and not status['playbacks']:break
    time.sleep(1)
assert status['tuners']['used']==0 and not status['problem'],status
config=json.loads(pathlib.Path('/etc/rooftoptv/config.json').read_text());assert config['use_vaapi'] is False
assert config['recordings_dir']=='/var/lib/rooftoptv/recordings' and not config['recordings_mount'] and config['recordings_require_mount'] is False
manifest=json.loads((root/'rooftoptv-install/MANIFEST.json').read_text())['files']
checks={}
for relative,installed in [('server/storage_rules.py','/opt/rooftoptv/storage_rules.py'),('server/server.py','/opt/rooftoptv/server.py'),('server/preflight.py','/opt/rooftoptv/preflight.py'),('server/nextgen.py','/opt/rooftoptv/nextgen.py'),('server/prepare-recording-folder.py','/opt/rooftoptv/prepare-recording-folder.py'),('web/index.html','/var/www/rooftoptv/index.html'),('web/config.html','/var/www/rooftoptv/config.html'),('server/rooftoptv.service','/etc/systemd/system/rooftoptv.service')]:
    digest=hashlib.sha256(pathlib.Path(installed).read_bytes()).hexdigest();assert digest==manifest[relative]['bundled_sha256'];checks[installed]=digest
for name in ('media_security.py','capture.py','install-support.py'):
    installed=pathlib.Path('/opt/rooftoptv')/name
    digest=hashlib.sha256(installed.read_bytes()).hexdigest()
    assert digest==manifest['server/'+name]['bundled_sha256']
    checks[str(installed)]=digest
result={'status':status,'recordings':[{'id':x['id'],'title':x['title'],'status':x['status'],'duration':x.get('dur'),'bytes':x.get('bytes'),'note':x.get('note',''),'mode':x.get('recording_mode')} for x in items],'installed_hashes_match_manifest':checks,'recordings_owner':pathlib.Path(config['recordings_dir']).stat().st_uid,'apk_present':pathlib.Path('/var/www/rooftoptv/rooftoptv.apk').exists(),'guest_type':subprocess.check_output(['systemd-detect-virt'],text=True).strip()}
assert result['apk_present'] == ('--expect-apk' in sys.argv[2:])
for item in items:
    assert item['status']=='done' and item['dur']>=10 and not item.get('note'),item
    decoded=subprocess.run(['ffmpeg','-hide_banner','-v','error','-i',base+item['url'],'-t','10','-f','null','-'],capture_output=True,text=True,timeout=60)
    assert decoded.returncode==0,decoded.stderr
    assert not decoded.stderr,decoded.stderr
(root/'final-health.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
