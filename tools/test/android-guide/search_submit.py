"""Explicit local guide search acceptance on a disposable emulator."""
import argparse
from pathlib import Path
from navigation_stress import Stress, PACKAGE
from navigation_revision import expect, text, wait_until
from phone_navigation import tap_node, set_prefs, bounds, screenshot


def run(args):
    assert args.serial.startswith('emulator-')
    args.cadence = 120
    ui = Stress(args)
    ui.run('reverse', f'tcp:{args.port}', f'tcp:{args.port}')
    ui.run('install', '-r', str(args.apk.resolve()))
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    ui.run('shell', 'run-as', PACKAGE, 'mkdir', '-p', 'shared_prefs')
    set_prefs(ui, f'<map><string name="server">http://127.0.0.1:{args.port}</string><boolean name="playLastChannel" value="false" /></map>')
    for layout, size, density in [('tv','1280x720','160'),('phone','720x1280','320'),('tablet','1200x1920','240')]:
        ui.run('shell','am','force-stop',PACKAGE)
        ui.run('shell','wm','size',size); ui.run('shell','wm','density',density)
        command=['shell','am','start','-n',PACKAGE+'/.MainActivity']
        if layout=='tv': command += ['--ez','unifiedGuide','true']
        ui.run(*command); expect(ui,'Now')
        tap_node(ui,'Menu' if layout=='tv' else 'Navigation menu'); tap_node(ui,'Search')
        def field():
            node=next(n for n in ui.ui().iter('node') if n.get('class')=='android.widget.EditText')
            x1,y1,x2,y2=bounds(node); ui.run('shell','input','tap',str((x1+x2)//2),str((y1+y2)//2))
        def submit_button():
            candidates=[n for n in ui.ui().iter('node') if n.get('clickable')=='true' and any(c.get('text')=='Search' for c in n.iter('node'))]
            node=min(candidates,key=lambda n:(bounds(n)[2]-bounds(n)[0])*(bounds(n)[3]-bounds(n)[1]))
            x1,y1,x2,y2=bounds(node); ui.run('shell','input','tap',str((x1+x2)//2),str((y1+y2)//2))
        field(); ui.run('shell','input','text','Fixture')
        assert not any(label.startswith('Results for') for label in text(ui))
        if layout=='tv':
            if 'mInputShown=true' in ui.run('shell','dumpsys','input_method'): ui.press(4)
            for _ in range(3):
                ui.press(20)
                if ui.focus_label(allow_pending=True)=='Search': break
            wait_until(lambda: ui.focus_label(allow_pending=True)=='Search','D-pad cannot reach Search')
            ui.press(23)
        else:
            ui.press(66)  # Editor's Search action on a single-line field.
        expect(ui,'Results for "Fixture"')
        field(); ui.run('shell','input','text','ZZ'); ui.press(67)
        assert 'Results for "Fixture"' in text(ui), 'Editing/deleting submitted a search'
        submit_button()
        expect(ui,'Results for "FixtureZ"')
        expect(ui,'No matching listings' if layout=='tv' else 'No matching programs')
        screenshot(ui,layout+'-submitted.png')
        print('PASS '+layout+': typing/edit/delete leaves results unchanged; explicit Search submits the full query; editable results'+('; D-pad button' if layout=='tv' else '; keyboard Search'),flush=True)
    ui.run('shell','am','force-stop',PACKAGE)
    ui.run('shell','wm','size','reset'); ui.run('shell','wm','density','reset')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('serial'); p.add_argument('apk',type=Path); p.add_argument('output',type=Path)
    p.add_argument('--adb',default='adb'); p.add_argument('--port',type=int,default=18769)
    run(p.parse_args())
