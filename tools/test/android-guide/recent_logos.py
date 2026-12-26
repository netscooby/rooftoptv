"""Guide logos and successful Recent Channels on disposable TV/touch layouts."""
import argparse
from pathlib import Path
from xml.etree import ElementTree as ET
from navigation_stress import Stress, PACKAGE
from navigation_revision import expect, text, wait_until
from phone_navigation import tap_node, set_prefs, screenshot, bounds

def touch_controls(ui):
    for _ in range(5):
        root=ui.ui()
        if any(n.get('text')=='Go Live' for n in root.iter('node')):return
        x1,y1,x2,y2=bounds(next(root.iter('node')))
        ui.run('shell','input','tap',str((x1+x2)//2),str((y1+y2)//2))
    raise AssertionError('Live playback controls did not appear')

def run(args):
    assert args.serial.startswith('emulator-')
    args.cadence=120; ui=Stress(args)
    ui.run('reverse',f'tcp:{args.port}',f'tcp:{args.port}')
    ui.run('install','-r',str(args.apk.resolve()))
    for layout,size,density,narrow in [('tv','1280x720','160',False),('phone','720x1280','320',True),
                                        ('tablet','1200x1920','240',False),('narrow-tablet','900x1440','240',True)]:
        if args.layout!='all' and args.layout!=layout and not (args.layout=='touch' and layout!='tv'):continue
        ui.run('shell','am','force-stop',PACKAGE)
        ui.run('shell','run-as',PACKAGE,'mkdir','-p','shared_prefs')
        set_prefs(ui,f'<map><string name="server">http://127.0.0.1:{args.port}</string><boolean name="playLastChannel" value="false" /></map>')
        ui.run('shell','wm','size',size);ui.run('shell','wm','density',density)
        command=['shell','am','start','-n',PACKAGE+'/.MainActivity']
        if layout=='tv': command+=['--ez','unifiedGuide','true']
        ui.run(*command);expect(ui,'Now')
        wait_until(lambda: '/logo.png' in ui.state()['logo_requests'] and '/missing-logo.png' in ui.state()['logo_requests'],'Logo success/failure paths not requested')
        expect(ui,'7.1  Fixture Busy' if layout=='tv' else 'Fixture Busy')
        screenshot(ui,layout+'-guide.png')
        def prefs():return ET.fromstring(ui.run('shell','run-as',PACKAGE,'cat','shared_prefs/rooftoptv.xml'))
        def successful(channel):return prefs().findtext(f"string[@name='lastPlayed:http://127.0.0.1:{args.port}']")==channel
        def history():return prefs().findtext(f"string[@name='recentChannels:http://127.0.0.1:{args.port}']")
        def guide():
            for _ in range(3):
                if 'Now' in text(ui):return
                ui.press(4)
            expect(ui,'Now')
        def tune(channel):
            guide()
            name={'5.1':'Fixture Live','8.1':'Stress Channel 008','9.1':'Stress Channel 009'}[channel]
            tap_node(ui,channel+'  '+name if layout=='tv' else channel)
            tap_node(ui,'Watch Live')
            wait_until(lambda:successful(channel),'Successful tune not saved: '+channel)
        tune('5.1');tune('8.1');tune('5.1')
        assert history()=='5.1,8.1',history()
        if layout=='tv':
            tune('9.1');tune('5.1')
            ui.press(23);expect(ui,'Recent')
            ui.press(20)
            def selected(label):return any((n.get('selected')=='true' or n.get('checked')=='true') and any(c.get('text')==label for c in n.iter('node')) for n in ui.ui().iter('node'))
            wait_until(lambda:selected('9.1 Stress Channel 009'),'Down did not enter Recent')
            ui.press(22);wait_until(lambda:selected('8.1 Stress Channel 008'),'Right did not move between Recent channels')
            ui.press(21);ui.press(23)
            wait_until(lambda:successful('9.1'),'Recent OK did not tune')
        else:
            touch_controls(ui)
            if narrow:tap_node(ui,'Recent');expect(ui,'Recent Channels')
            tap_node(ui,'8.1 Stress Channel 008')
            wait_until(lambda:successful('8.1'),'Recent touch did not tune')
        screenshot(ui,layout+'-recent.png')
        saved=history()
        ui.run('shell','am','force-stop',PACKAGE);ui.run(*command);expect(ui,'Now')
        assert history()==saved,'Recent history did not survive restart'
        print('PASS '+layout+': logos/fallback, A/B/A => B first, successful tunes, '+('D-pad Down/Left/Right/OK' if layout=='tv' else 'Recent sheet' if narrow else 'inline Recent')+', persistence',flush=True)
    ui.run('shell','am','force-stop',PACKAGE);ui.run('shell','wm','size','reset');ui.run('shell','wm','density','reset')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('serial');p.add_argument('apk',type=Path);p.add_argument('output',type=Path)
    p.add_argument('--adb',default='adb');p.add_argument('--port',type=int,default=18769)
    p.add_argument('--layout',choices=['all','tv','touch','phone','tablet','narrow-tablet'],default='all')
    run(p.parse_args())
