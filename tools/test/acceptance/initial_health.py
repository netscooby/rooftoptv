import sys
import json,urllib.request,pathlib
base='http://127.0.0.1:8108'
def get(path):
    with urllib.request.urlopen(base+path,timeout=30) as r:return json.load(r)
# Invalid storage choices must fail before saving or creating any directory.
original=pathlib.Path('/etc/rooftoptv/config.json').read_bytes()
negative=[]
for body in ({'recordings_dir':'/var/lib/foreignapp'}, {'recordings_dir':'/var/lib/rooftoptv/hls'}, {'recordings_mount':'','recordings_require_mount':True}):
    request=urllib.request.Request(base+'/api/config',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=15) as response: status=response.status
    except urllib.error.HTTPError as error: status=error.code
    if status!=400 or pathlib.Path('/etc/rooftoptv/config.json').read_bytes()!=original:
        pathlib.Path('/etc/rooftoptv/config.json').write_bytes(original)
        raise AssertionError('invalid storage choice was accepted or changed configuration')
    negative.append({'request':body,'status':status})
assert not pathlib.Path('/var/lib/foreignapp').exists()
view=get('/api/config');values={i['key']:i['value'] for i in view['items']}
lineup=get('/api/lineup');guide=get('/api/guide');status=get('/api/status')
with urllib.request.urlopen('http://'+values['tuner_host']+'/discover.json',timeout=10) as r:device=json.load(r)
result={'negative_storage_requests':negative,'settings':{k:values[k] for k in ('tuner_host','tuners','use_vaapi','recordings_dir','recordings_mount','recordings_require_mount')},'pending_restart':view['pending_restart'],'visible_channels':len(lineup),'guide_channels':len(guide['channels']),'guide_programs':sum(len(x) for x in guide['channels'].values()),'actual_tuners':device.get('TunerCount'),'tuner_model':device.get('ModelNumber'),'status':status,'sample_channels':[{'guide':x['guide'],'name':x['name'],'video':x.get('video'),'audio':x.get('audio')} for x in lineup[:8]]}
assert values['use_vaapi'] is False
assert values['recordings_dir']=='/var/lib/rooftoptv/recordings'
assert values['recordings_mount']=='' and values['recordings_require_mount'] is False
assert values['tuners']==device.get('TunerCount')
assert not view['pending_restart'] and not status['problem']
assert result['guide_programs']>0 and len(lineup)>0
(pathlib.Path(sys.argv[1])/'initial-health.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))
