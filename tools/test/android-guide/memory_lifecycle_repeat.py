"""Check whether finished TV Activities accumulate across launches in one emulator process."""
import argparse
from pathlib import Path
import time
from xml.etree import ElementTree as ET

from navigation_revision import expect
from navigation_stress import PACKAGE
from network_memory_sweep import Sweep
from phone_navigation import set_prefs, tap_node


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('serial')
    parser.add_argument('output', type=Path)
    parser.add_argument('--adb', default='adb')
    parser.add_argument('--port', type=int, default=18867)
    parser.add_argument('--upstream', type=int, default=18865)
    parser.add_argument('--hprof-conv', required=True)
    parser.add_argument('--cycles', type=int, default=5)
    args = parser.parse_args()
    if not args.serial.startswith('emulator-'):
        parser.error('Disposable emulator required')
    args.interval = 10
    args.cadence = 120
    args.output.mkdir(parents=True, exist_ok=False)
    sweep = Sweep(args)
    ui = sweep.ui
    saved = ui.run('shell', 'run-as', PACKAGE, 'cat', 'shared_prefs/rooftoptv.xml')
    (args.output / 'saved-prefs.xml').write_text(saved, encoding='utf-8')
    prefs = ET.fromstring(saved)
    prefs.find("string[@name='server']").text = f'http://127.0.0.1:{args.port}'
    autoplay = prefs.find("boolean[@name='playLastChannel']")
    if autoplay is None:
        autoplay = ET.SubElement(prefs, 'boolean', name='playLastChannel')
    autoplay.set('value', 'false')
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    set_prefs(ui, ET.tostring(prefs, encoding='unicode'))
    try:
        ui.run('logcat', '-c')
        for cycle in range(1, args.cycles + 1):
            # No force-stop between launches: retained old Activities would accumulate.
            ui.run('shell', 'am', 'start', '-n', f'{PACKAGE}/.MainActivity',
                   '--ez', 'unifiedGuide', 'true', '--ez', 'stressGuide', 'true')
            expect(ui, 'TV Guide')
            pid = ui.run('shell', 'pidof', PACKAGE)
            assert sweep.pid is None or pid == sweep.pid, 'Process restarted; retention comparison invalid'
            sweep.pid = pid
            tap_node(ui, 'Menu')
            tap_node(ui, 'Exit Rooftop TV')
            time.sleep(15)
            sweep.phase = f'exit-{cycle}'
            sweep.heap(sweep.phase)
        (args.output / 'logcat.txt').write_text(ui.run('logcat', '-d', '--pid', sweep.pid), encoding='utf-8')
        print('PASS same-process lifecycle captures completed; inspect retained counts', flush=True)
    finally:
        ui.run('shell', 'am', 'force-stop', PACKAGE)
        set_prefs(ui, saved)


if __name__ == '__main__':
    main()
