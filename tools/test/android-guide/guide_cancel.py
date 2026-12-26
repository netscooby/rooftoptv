"""Guide cancellation regression: disposable emulator and loopback fixture only.

Start playback_fixture.py with --stress-guide --guide-delay 0 first.
"""
import argparse
import json
from pathlib import Path
import time
from urllib.request import Request, urlopen

from navigation_stress import PACKAGE, Stress
from navigation_revision import expect, options, text, wait_until
from phone_navigation import set_prefs, tap_node


def run(args):
    assert args.serial.startswith('emulator-'), 'Disposable emulator required'
    args.cadence = 120
    ui = Stress(args)
    ui.run('reverse', f'tcp:{args.port}', f'tcp:{args.port}')
    ui.run('install', '-r', str(args.apk.resolve()))
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    ui.run('shell', 'run-as', PACKAGE, 'mkdir', '-p', 'shared_prefs')
    set_prefs(ui, f'<map><string name="server">http://127.0.0.1:{args.port}</string>'
                  '<boolean name="playLastChannel" value="false" /></map>')
    base = f'http://127.0.0.1:{args.port}'
    with urlopen(base + '/api/guide', timeout=10) as response:
        programs = json.load(response)['channels']['5.1']
    program = next(p for p in programs if p['s'] > time.time())
    layouts = (True, False) if args.layout == 'all' else (args.layout == 'tv',)
    for tv in layouts:
        options(ui, empty_dvr=1)
        booking = dict(guide='5.1', ps=program['s'], pe=program['e'], t=program['t'], post=0)
        with urlopen(Request(base + '/api/dvr/record', data=json.dumps(booking).encode(),
                             headers={'Content-Type': 'application/json'}), timeout=5) as response:
            identity = json.load(response)['item']['id']
        ui.run('shell', 'am', 'force-stop', PACKAGE)
        ui.run('shell', 'wm', 'size', '1280x720' if tv else '390x844')
        ui.run('shell', 'wm', 'density', '160')
        command = ['shell', 'am', 'start', '-n', PACKAGE + '/.MainActivity']
        if tv:
            command += ['--ez', 'unifiedGuide', 'true']
        ui.run(*command)
        cell = ('● ' if tv else '') + program['t']
        expect(ui, cell)

        def open_cancel():
            tap_node(ui, cell)
            tap_node(ui, 'Manage Recording' if tv else 'Recording options')
            expect(ui, 'Cancel this scheduled recording?')
            expect(ui, 'Cancel Scheduled Recording')
            assert 'Cancel Scheduled Recording…' not in text(ui)
            if tv:
                ui.press(20)  # Leave Android touch mode after tapping into the dialog.

        def cancel():
            if tv:
                wait_until(lambda: ui.focus_label(allow_pending=True) == 'Cancel Scheduled Recording',
                           'Cancellation button did not get remote focus')
                ui.press(23)
            else:
                tap_node(ui, 'Cancel Scheduled Recording')

        baseline = len(ui.state()['recording_requests'])
        open_cancel()
        tap_node(ui, 'Close')
        assert len(ui.state()['recording_requests']) == baseline
        assert identity in ui.state()['recordings']
        open_cancel()
        options(ui, dvr_rejected=1)
        cancel()
        expect(ui, 'Recording update failed: Fixture rejected recording update')
        assert identity in ui.state()['recordings']
        assert len(ui.state()['recording_requests']) == baseline + 1
        options(ui, dvr_rejected=0)
        cancel()
        wait_until(lambda: identity not in ui.state()['recordings'], 'Future recording was not canceled')
        expect(ui, 'Record')
        assert len(ui.state()['recording_requests']) == baseline + 2
        print('PASS ' + ('TV remote' if tv else 'phone touch') +
              ' single confirmation, Close, visible rejection, retry and server cancellation', flush=True)
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    ui.run('shell', 'wm', 'size', 'reset')
    ui.run('shell', 'wm', 'density', 'reset')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('serial')
    parser.add_argument('apk', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--adb', default='adb')
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--layout', choices=['all', 'tv', 'phone'], default='all')
    run(parser.parse_args())
