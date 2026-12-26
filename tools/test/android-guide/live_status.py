"""Opt-in test TV live clock sampling. Preserves preferences and never invokes DVR actions."""
import argparse,json,time,sys
from pathlib import Path
from navigation_stress import Stress,PACKAGE
from navigation_revision import text,wait_until
from phone_navigation import tap_node,bounds
sys.stdout.reconfigure(encoding='utf-8')

def run(a):
 a.cadence=120;a.port=18770;ui=Stress(a);samples=[]
 def probe():
  try:return json.loads(ui.run('shell','run-as',PACKAGE,'cat','files/ui-acceptance.json'))
  except Exception:return {}
 def sample(stage):
  s=probe();samples.append({'stage':stage,'at':time.time(),**s});(a.output/'samples.json').write_text(json.dumps(samples,indent=2));return s
 def control(label):
  for _ in range(4):
   nodes=[n for n in ui.ui().iter('node') if n.get('text')==label and bounds(n)[2]>bounds(n)[0] and bounds(n)[3]>bounds(n)[1]]
   if nodes:
    x1,y1,x2,y2=bounds(nodes[-1]);ui.run('shell','input','tap',str((x1+x2)//2),str((y1+y2)//2));return
   ui.press(23);time.sleep(.25)
  raise AssertionError('Visible live control: '+label)
 try:
  ui.run('install','-r',str(a.apk.resolve()));ui.run('shell','am','force-stop',PACKAGE)
  ui.run('shell','run-as',PACKAGE,'rm','-f','files/ui-acceptance.json','files/ui-acceptance.json.tmp')
  ui.press(224);ui.run('shell','am','start','-n',PACKAGE+'/.MainActivity','--ez','uiAcceptanceProbe','true','--ez','unifiedGuide','true')
  wait_until(lambda:len(probe().get('lineup',[]))>0,'Connected guide',timeout=60)
  assert probe()['mode']=='COMPATIBILITY','Keep the TV in its existing Compatibility mode'
  for _ in range(4):
   if 'Now' in text(ui):break
   ui.press(4)
  for _ in range(20):
   root=ui.ui();label=next((n.get('text') for n in root.iter('node') if n.get('text','').startswith(a.guide+'  ')),None)
   if label:tap_node(ui,label);break
   ui.run('shell','input','swipe','100','850','100','460','450')
  else:raise AssertionError('Requested existing channel not found')
  tap_node(ui,'Watch Live')
  wait_until(lambda:probe().get('main',{}).get('playing') and probe()['main']['state']==3,'Playing main stream',timeout=90)
  for i in range(30):sample('startup '+str(i));time.sleep(.5)
  for i in range(8):
   control('Live')
   for t in range(6):time.sleep(.5);sample('Live %d %d'%(i,t))
   print('Sampled Live press '+str(i+1),flush=True)
  if a.verify:
   assert all(s['main']['label']=='LIVE' for s in samples),'Normal startup/repeated Live counted the safety buffer'
   control('Play/Pause');wait_until(lambda:not probe()['main']['wantsPlay'],'Pause')
   time.sleep(12);paused=sample('paused')['main']
   assert paused['label']!='LIVE' and paused['liveOffsetMs']-paused['targetOffsetMs']>=10000,'Pause delay missing'
   control('-15s');wait_until(lambda:probe()['main']['positionMs']<paused['positionMs']-14000,'Rewind')
   rewound=sample('rewound')['main']
   assert rewound['liveOffsetMs']>paused['liveOffsetMs']+12000,'Rewind delay missing'
   control('Play/Pause');wait_until(lambda:probe()['main']['playing'],'Resume')
   control('Live');wait_until(lambda:probe()['main']['label']=='LIVE' and probe()['main']['playing'],'Return to Live')
   sample('final Live');print('PASS startup, eight Live presses, pause, rewind, resume and return Live',flush=True)
  for _ in range(4):
   if 'Now' in text(ui):break
   ui.press(4)
  tap_node(ui,'Menu');tap_node(ui,'Exit Rooftop TV')
 finally:ui.run('shell','am','force-stop',PACKAGE)

if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('serial');p.add_argument('apk',type=Path);p.add_argument('output',type=Path)
 p.add_argument('--adb',default='adb');p.add_argument('--guide',default='11.1');p.add_argument('--verify',action='store_true');run(p.parse_args())
