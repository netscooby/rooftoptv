import sys
import json,pathlib,time,urllib.request,subprocess
base='http://127.0.0.1:8108';out=pathlib.Path(sys.argv[1])
def call(path,body=None):
    req=urllib.request.Request(base+path,data=json.dumps(body).encode() if body is not None else None,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=30) as r:return json.load(r)
result={};rid=None
try:
    cfg={x['key']:x['value'] for x in call('/api/config')['items']}
    now=time.time();program_start=now+cfg['dvr_pad_start']+20
    booked=call('/api/dvr/record',{'guide':sys.argv[2] if len(sys.argv)>2 else '4.1','ps':program_start,'pe':program_start+20,'t':'Clean install scheduled acceptance','post':0})['item']
    rid=booked['id'];result['id']=rid;result['booked']=booked;assert booked['status']=='scheduled';assert booked['start']>now+15
    print('Scheduled test booked; retaining default start/end padding',flush=True)
    seen=[];deadline=time.monotonic()+190
    while time.monotonic()<deadline:
        item=next(x for x in call('/api/dvr')['items'] if x['id']==rid)
        if item['status'] not in seen:
            seen.append(item['status']);print('Scheduled test status: '+item['status'],flush=True)
        if item['status'] in ('done','failed','missed'):
            result['item']=item;break
        time.sleep(2)
    else:raise AssertionError('scheduled recording did not finish')
    assert seen==['scheduled','recording','done'],seen
    assert item['dur']>=10 and item['bytes']>0 and not item.get('note'),item
    media=base+item['url']
    probe=subprocess.run(['ffprobe','-v','error','-show_entries','stream=codec_type,codec_name,width,height','-show_entries','format=duration','-of','json',media],capture_output=True,text=True,timeout=45)
    assert probe.returncode==0,probe.stderr
    result['media']=json.loads(probe.stdout);assert {'video','audio'} <= {x['codec_type'] for x in result['media']['streams']}
    decode=subprocess.run(['ffmpeg','-hide_banner','-v','error','-i',media,'-t','10','-f','null','-'],capture_output=True,text=True,timeout=60)
    assert decode.returncode==0,decode.stderr;result['decode_errors']=decode.stderr
    audio=subprocess.run(['ffmpeg','-hide_banner','-v','info','-i',media,'-t','10','-vn','-af','volumedetect','-f','null','-'],capture_output=True,text=True,timeout=60)
    assert audio.returncode==0,audio.stderr
    result['audio_levels']=[line.strip() for line in audio.stderr.splitlines() if 'mean_volume:' in line or 'max_volume:' in line]
    assert result['audio_levels'] and not any('mean_volume: -inf' in line for line in result['audio_levels'])
    result['seen']=seen;result['pass']=True;print('PASS scheduled DVR: started/completed without viewer, HTTP media decodes video/audio with non-silent audio',flush=True)
finally:
    if rid:
        try:
            item=next(x for x in call('/api/dvr')['items'] if x['id']==rid)
            if item['status'] in ('scheduled','recording'):call('/api/dvr/cancel/'+rid,{})
        except Exception:pass
    (out/'scheduled-result.json').write_text(json.dumps(result,indent=2))
