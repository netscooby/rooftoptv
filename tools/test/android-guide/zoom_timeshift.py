"""Four-player zoom timeshift acceptance. Physical mode preserves settings and exports only the opt-in numeric probe."""
import argparse
import json
from pathlib import Path
import re
import time
import sys
from urllib.request import urlopen
from navigation_stress import Stress, PACKAGE
from navigation_revision import expect, text, wait_until, options
from phone_navigation import tap_node, set_prefs, bounds, screenshot

sys.stdout.reconfigure(encoding='utf-8')


def run(args):
    emulator=args.serial.startswith('emulator-')
    assert emulator or args.physical, 'Physical testing requires an explicit --physical invocation'
    args.cadence=120;ui=Stress(args);events=[]
    ui.run('install','-r',str(args.apk.resolve()))
    layouts=[('tv','1280x720','160'),('phone','720x1280','320'),('tablet','1200x1920','240')] if emulator else [('physical-tv',None,None)]
    if emulator:ui.run('reverse',f'tcp:{args.port}',f'tcp:{args.port}')
    def probe():
        try:return json.loads(ui.run('shell','run-as',PACKAGE,'cat','files/ui-acceptance.json'))
        except Exception:return {}
    def record(label):
        data=probe();entry={'label':label,'snapshot':data}
        if args.status_base:
            with urlopen(args.status_base.rstrip('/')+'/api/status',timeout=10) as response:status=json.load(response)
            entry['server']={'tuners':status['tuners']['used'],'sessions':len(status['sessions']),'recordings':len(status['recordings'])}
        events.append(entry);(ui.output/'zoom-report.json').write_text(json.dumps(events,indent=2));return data
    def tiles():return probe().get('tiles',[])
    def tile(ident):return next(t for t in tiles() if t['id']==ident)
    def guide():
        for _ in range(4):
            if 'Now' in text(ui):return
            ui.press(4)
        expect(ui,'Now')
    def menu(label,remote):
        guide();tap_node(ui,'Menu' if remote else 'Navigation menu');tap_node(ui,label)
    def tap_tile(number):
        root=ui.ui();node=next(n for n in root.iter('node') if n.get('content-desc')=='Tile '+number)
        x1,y1,x2,y2=bounds(node);ui.run('shell','input','tap',str((x1+x2)//2),str((y1+y2)//2))
    def actions(number,remote):
        for _ in range(3):
            tap_tile(number)
            if any(label.startswith('Tile Actions ·') if remote else label=='Tile actions' for label in text(ui)):return
        raise AssertionError('Tile actions did not open')
    def channel_row(number,remote):
        for _ in range(30):
            root=ui.ui();nodes=list(root.iter('node'))
            label=next((n.get('text') for n in nodes if (n.get('text','').startswith(number+'  ') if remote else n.get('text')==number)),None)
            if label:tap_node(ui,label);return
            labels=[n for n in nodes if re.match(r'^\d+\.\d+(?:  |$)',n.get('text',''))]
            assert labels,'No guide channel labels'
            first=float(re.match(r'^[\d.]+',labels[0].get('text'))[0]);x1,y1,x2,y2=bounds(labels[0]);x=(x1+x2)//2
            rx1,ry1,rx2,ry2=bounds(nodes[0]);top=ry1+(ry2-ry1)//2;bottom=ry1+(ry2-ry1)*4//5
            start,end=(top,bottom) if float(number)<first else (bottom,top)
            ui.run('shell','input','swipe',str(x),str(start),str(x),str(end),'500')
        raise AssertionError('Channel not reachable: '+number)
    def tv_choice(label):
        choices=['Pause','Play','−15s','−5m','+30s','Go Live','Tile Actions','Multiview']
        for _ in range(3):
            root=ui.ui();nodes=list(root.iter('node'))
            ordered=[n.get('text') for n in nodes if n.get('text') in choices]
            selected=next((next((c.get('text') for c in n.iter('node') if c.get('text') in choices),None)
                           for n in nodes if (n.get('checked')=='true' or n.get('selected')=='true') and any(c.get('text') in choices for c in n.iter('node'))),None)
            if label in ordered and selected in ordered:
                delta=ordered.index(label)-ordered.index(selected);key='22' if delta>=0 else '21'
                print(f'Remote {selected} -> {label} ({delta})',flush=True)
                ui.run('shell','input','keyevent',*([key]*abs(delta)), '23');return
            ui.press(19)  # Reveal the zoom controls without activating an action.
        raise AssertionError('Remote zoom control unreachable: '+label)
    def touch_choice(label):
        def visible_button():
            nodes=[n for n in ui.ui().iter('node') if n.get('text')==label and bounds(n)[2]>bounds(n)[0] and bounds(n)[3]>bounds(n)[1]]
            if not nodes:return False
            x1,y1,x2,y2=bounds(nodes[-1]);ui.run('shell','input','tap',str((x1+x2)//2),str((y1+y2)//2));return True
        wait_until(visible_button,'Visible touch zoom control: '+label)
    try:
        for layout,size,density in layouts:
            if args.layout!='all' and args.layout!=layout and not(args.layout=='touch' and layout in ('phone','tablet')):continue
            remote=layout in ('tv','physical-tv')
            ui.run('shell','am','force-stop',PACKAGE)
            ui.run('shell','run-as',PACKAGE,'rm','-f','files/ui-acceptance.json','files/ui-acceptance.json.tmp')
            if emulator:
                options(ui,reset_live=1,empty_dvr=1)
                ui.run('shell','run-as',PACKAGE,'mkdir','-p','shared_prefs')
                set_prefs(ui,f'<map><string name="server">http://127.0.0.1:{args.port}</string><string name="playbackMode">{"COMPATIBILITY" if remote else "NORMAL"}</string><boolean name="playLastChannel" value="false" /></map>')
                ui.run('shell','wm','size',size);ui.run('shell','wm','density',density)
            command=['shell','am','start','-n',PACKAGE+'/.MainActivity','--ez','uiAcceptanceProbe','true']
            if not emulator:ui.press(224)  # Wake from ambient mode without toggling power.
            if remote:command+=['--ez','unifiedGuide','true']
            ui.run(*command)
            wait_until(lambda:len(probe().get('lineup',[]))>=4,'Guide connection not ready',timeout=60)
            if not emulator:assert probe()['mode']=='COMPATIBILITY','Physical TV must be in Compatibility mode'
            menu('Start Multiview',remote)
            planned=list(args.channels.split(',')) if args.channels else (['5.1','8.1','9.1','10.1'] if emulator else [])
            if not planned:
                available=probe()['lineup'];planned=[g for g in ['17.1','22.1','28.1','50.1','5.1','11.1'] if g in available]
            while len(tiles())<4:
                current=tiles();number=next(g for g in planned if g not in [t['guide'] for t in current])
                if remote:
                    if current:actions(current[-1]['guide'],True)
                    tap_node(ui,'Add Screen')
                else:
                    if current:
                        # The grid's header may have expired; tapping a non-tile margin reveals it.
                        root=ui.ui();x1,y1,x2,y2=bounds(next(root.iter('node')))
                        ui.run('shell','input','tap',str(x1+8),str(y1+100))
                    tap_node(ui,'Add channel')
                expect(ui,'Now');channel_row(number,remote)
                print(f'Assigning {number}; existing tiles {[t["guide"] for t in current]}',flush=True)
                if remote:
                    # A program dialog may animate over a header action with the
                    # same label; target the visible foreground action.
                    touch_choice('Assign Channel')
                    time.sleep(2)
                    if len(tiles())==len(current) and {'Close','Assign Channel'} <= text(ui):touch_choice('Assign Channel')
                wait_until(lambda:len(tiles())==len(current)+1,'Tile did not attach',timeout=55)
            wait_until(lambda:len(tiles())==4 and all(t['verified'] and t['durationMs']>=25000 and t['seekable'] for t in tiles()),'Four seekable players not ready',timeout=100)
            baseline=record(layout+' baseline');identity={t['id']:(t['owner'],t['player'],t['sessionHash'],t['watchCalls']) for t in baseline['tiles']}
            server_baseline=events[-1].get('server')
            for turn in range(args.cycles):
                selected=tiles()[turn%4];ident=selected['id'];actions(selected['guide'],remote);tap_node(ui,'Zoom')
                wait_until(lambda:probe().get('zoom')==ident,'Zoom did not open')
                activate=tv_choice if remote else touch_choice
                activate('Pause');wait_until(lambda:not tile(ident)['wantsPlay'],'Pause did not pause selected tile')
                held=record(layout+f' {turn} paused');time.sleep(2.5);paused=record(layout+f' {turn} held')
                before={t['id']:t for t in held['tiles']};after={t['id']:t for t in paused['tiles']}
                assert abs(after[ident]['absoluteMs']-before[ident]['absoluteMs'])<700,'Selected content advanced while paused'
                assert all(t['absoluteMs']>before[t['id']]['absoluteMs']+1000 and t['wantsPlay'] for t in paused['tiles'] if t['id']!=ident),'Other tile stopped'
                assert all(t['rendered']>before[t['id']]['rendered'] for t in paused['tiles'] if t['id']!=ident),'Other tile stopped rendering'
                activate('−15s');record(layout+f' {turn} seek requested');wait_until(lambda:tile(ident)['absoluteMs']<after[ident]['absoluteMs']-10000,'Meaningful rewind failed')
                rewound=record(layout+f' {turn} rewound');position=tile(ident)['absoluteMs']
                activate('Play');wait_until(lambda:tile(ident)['absoluteMs']>position+1000 and tile(ident)['rendered']>next(t['rendered'] for t in rewound['tiles'] if t['id']==ident),'Rewound media did not resume decoding')
                activate('Go Live');wait_until(lambda:tile(ident)['wantsPlay'] and tile(ident)['positionMs']>=tile(ident)['defaultMs']-4000,'Go Live did not reach live default')
                activate('−15s');ui.press(4)
                wait_until(lambda:probe().get('zoom')==-1 and tile(ident)['wantsPlay'] and tile(ident)['positionMs']>=tile(ident)['defaultMs']-4000,'Back did not restore live grid')
                final=record(layout+f' {turn} grid')
                if server_baseline:assert events[-1]['server']==server_baseline,'Zoom changed server tuner/session/recording counts'
                assert all((t['owner'],t['player'],t['sessionHash'],t['watchCalls'])==identity[t['id']] for t in final['tiles']),'Zoom changed a player, owner, lease or Watch count'
                assert all(t['wantsPlay'] for t in final['tiles'])
                print(f'PASS {layout} zoom cycle {turn+1}: pause/rewind/resume/Go Live/Back; other tiles advance; same players/leases/Watch counts',flush=True)
            screenshot(ui,layout+'-grid.png')
            menu('Exit Rooftop TV',remote)
            ui.run('shell','am','force-stop',PACKAGE)
    except Exception:
        record('failure')
        try:
            (ui.output/'failure-ui.xml').write_text(ui.run('shell','uiautomator','dump','/sdcard/guide-stress.xml')+'\n'+ui.run('exec-out','cat','/sdcard/guide-stress.xml'),encoding='utf-8')
            screenshot(ui,'failure.png')
        except Exception:pass
        raise
    finally:
        ui.run('shell','am','force-stop',PACKAGE)
        if emulator:ui.run('shell','wm','size','reset');ui.run('shell','wm','density','reset')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('serial');p.add_argument('apk',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--adb',default='adb');p.add_argument('--port',type=int,default=18770);p.add_argument('--physical',action='store_true')
    p.add_argument('--channels',default='');p.add_argument('--cycles',type=int,default=3);p.add_argument('--layout',default='all')
    p.add_argument('--status-base',default='')
    run(p.parse_args())
