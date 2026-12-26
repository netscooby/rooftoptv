"""Explicit test-server MP4 export/range/decode acceptance; no tuner allocation."""
import json,pathlib,subprocess,sys,time,urllib.request
out=pathlib.Path(sys.argv[1]);base='http://127.0.0.1:8108'
def call(path,post=False):
    request=urllib.request.Request(base+path,data=b'{}' if post else None,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request,timeout=30) as response:return json.load(response)
item=next(x for x in call('/api/dvr')['items'] if x['status']=='done' and (len(sys.argv)<3 or x['id']==sys.argv[2]))
call('/api/dvr/export/'+item['id'],True)
for _ in range(60):
    current=next(x for x in call('/api/dvr')['items'] if x['id']==item['id'])
    export=current.get('export')
    if export and export['state']=='ready':break
    assert not export or export['state']!='failed',export
    time.sleep(1)
else:raise AssertionError('MP4 export timeout')
request=urllib.request.Request(base+export['url'],headers={'Range':'bytes=0-1023'})
with urllib.request.urlopen(request,timeout=15) as response:
    assert response.status==206 and len(response.read())==1024
    content_range=response.headers['Content-Range']
probe=subprocess.run(['ffprobe','-v','error','-show_entries','stream=codec_type,codec_name','-of','json',base+export['url']],capture_output=True,text=True,timeout=30)
assert probe.returncode==0,probe.stderr
streams=json.loads(probe.stdout)['streams'];assert {'video','audio'} <= {x['codec_type'] for x in streams}
decode=subprocess.run(['ffmpeg','-hide_banner','-v','error','-i',base+export['url'],'-t','5','-f','null','-'],capture_output=True,text=True,timeout=60)
assert decode.returncode==0 and not decode.stderr,decode.stderr
result={'pass':True,'recording_id':item['id'],'export':export,'range':content_range,'streams':streams}
(out/'export-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
