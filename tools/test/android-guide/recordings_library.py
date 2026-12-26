"""Grouped recordings acceptance on a disposable emulator and loopback fixture only."""
import argparse
from pathlib import Path
import sys
import time

import playback_fixture
from navigation_stress import Stress, PACKAGE
from navigation_revision import expect, text, options, wait_until
from phone_navigation import tap_node, set_prefs, screenshot


def recordings():
    now = int(time.time())
    rows = [('old', ' Show  One ', 'done', -200), ('new', 'SHOW ONE', 'done', -100),
            ('other', 'Other', 'done', -150), ('future', 'Show One', 'scheduled', 500),
            ('sooner', 'show one', 'scheduled', 400), ('active', 'Show One', 'recording', -50),
            ('failed', 'Show One', 'failed', -60), ('partial', 'Show One', 'done', -70)]
    rows += [('archive-'+str(i), 'Other', 'done', -300-i) for i in range(25)]
    return {id: dict(id=id, title=title, status=status, start=now+offset, end=now+900,
                    started=now+999 if status == 'scheduled' else 0, guide='5.1', name='Fixture',
                    sub='Matchup '+id, desc='Synthetic recording', bytes=5000, dur=420, pos=60,
                    url='/index.m3u8' if status == 'done' else '',
                    note='stopped early: fixture' if id == 'partial' else '')
            for id, title, status, offset in rows}


def run(args):
    assert args.serial.startswith('emulator-'), 'Disposable emulator required'
    args.cadence = 120
    ui = Stress(args)
    ui.run('reverse', f'tcp:{args.port}', f'tcp:{args.port}')
    ui.run('install', '-r', str(args.apk.resolve()))
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    ui.run('shell', 'run-as', PACKAGE, 'mkdir', '-p', 'shared_prefs')
    set_prefs(ui, f'<map><string name="server">http://127.0.0.1:{args.port}</string><boolean name="playLastChannel" value="false" /></map>')

    def launch(tv=False):
        ui.run('shell', 'am', 'force-stop', PACKAGE)
        command = ['shell', 'am', 'start', '-n', PACKAGE+'/.MainActivity']
        if tv:
            command += ['--ez', 'unifiedGuide', 'true']
        ui.run(*command)
        expect(ui, 'Now')
        tap_node(ui, 'Menu' if tv else 'Navigation menu')
        tap_node(ui, 'Recordings')
        expect(ui, 'Completed')

    def prefix(value):
        return next(label for label in text(ui) if label.startswith(value))

    def tv_acceptance():
        options(ui, empty_dvr=0)
        ui.run('shell', 'wm', 'size', '1280x720'); ui.run('shell', 'wm', 'density', '160')
        launch(tv=True)
        tap_node(ui, 'Completed')
        # Categories -> visible Select -> list; OK toggles, Right returns to actions.
        ui.press(20)
        if ui.focus_label(allow_pending=True) == 'All':
            ui.press(20)  # First key leaves Android touch mode after tapping the tab.
        assert ui.focus_label() == 'Select', ui.focus_label()
        ui.press(23); ui.press(20)
        assert 'SHOW ONE' in ui.focus_label(), ui.focus_label()
        ui.press(23)
        expect(ui, 'Delete selected (2)')
        ui.press(22)
        assert ui.focus_label() == 'Done selecting', ui.focus_label()
        ui.press(22)
        assert ui.focus_label() == 'Delete selected (2)', ui.focus_label()
        ui.press(23)
        expect(ui, 'Delete 2 recordings and their files?')
        ui.press(4)  # Dismiss confirmation, then Back exits selection only.
        ui.press(4)
        expect(ui, 'Select')
        assert 'Recordings' in text(ui)
        for _ in range(4):
            if 'SHOW ONE' in (ui.focus_label(allow_pending=True) or ''):
                break
            ui.press(20)
        assert 'SHOW ONE' in ui.focus_label(), ui.focus_label()
        ui.press(23)
        wait_until(lambda: (ui.focus_label(allow_pending=True) or '').startswith('Matchup new'), 'Group did not focus newest entry')
        row = ui.focus_label()
        ui.press(23)
        expect(ui, 'Resume')
        ui.press(4)
        wait_until(lambda: ui.focus_label(allow_pending=True) == row, 'Entry focus did not restore')
        ui.press(23); expect(ui, 'Resume'); ui.press(23)
        wait_until(lambda: bool(ui.state()['recording_viewers']), 'TV recording playback did not attach')
        ui.press(4)
        if 'Recordings' not in text(ui):
            ui.press(4)  # A visible transport bar consumes the first Back.
        wait_until(lambda: ui.focus_label(allow_pending=True) == row, 'TV playback Back did not restore entry focus')
        ui.press(4)
        wait_until(lambda: 'SHOW ONE' in (ui.focus_label(allow_pending=True) or ''), 'Group focus did not restore')
        tap_node(ui, 'Issues')
        tap_node(ui, next(label for label in text(ui) if 'Matchup partial' in label))
        expect(ui, 'Play From Beginning'); expect(ui, 'Delete')
        screenshot(ui, 'tv-issues.png')
        ui.press(4)
        print('PASS TV grouping, Select/D-pad/OK/Right/Back, count confirmation, entry/group focus and Issues', flush=True)

    if args.layout in ('all', 'tv'):
        tv_acceptance()

    for name, size, density in [('phone', '720x1280', '320'), ('tablet', '1200x1920', '240')]:
        if args.layout not in ('all', 'touch') and name != args.layout:
            continue
        options(ui, empty_dvr=0)
        ui.run('shell', 'wm', 'size', size); ui.run('shell', 'wm', 'density', density)
        launch()
        tap_node(ui, 'Completed')
        tap_node(ui, 'SHOW ONE · 2')
        expect(ui, 'Matchup new'); expect(ui, 'Matchup old')
        tap_node(ui, 'Select'); tap_node(ui, 'Matchup new')
        expect(ui, 'Delete selected (1)')
        tap_node(ui, 'Select all in group')
        expect(ui, 'Delete selected (2)')
        tap_node(ui, 'Back to titles')
        tap_node(ui, 'Delete selected (2)')
        expect(ui, 'Delete 2 recordings?')
        options(ui, dvr_rejected=1)
        tap_node(ui, 'Delete')
        wait_until(lambda: len([x for x in ui.state()['recording_requests'] if x[0]=='delete']) >= 2,
                   'Rejected batch did not attempt both recordings')
        assert all(id in ui.state()['recordings'] for id in ['new','old'])
        wait_until(lambda: any('old:' in label and 'new:' in label for label in text(ui)), 'Failures not reported')
        options(ui, dvr_rejected=0)
        tap_node(ui, 'Select'); tap_node(ui, 'SHOW ONE · 2')
        tap_node(ui, 'Delete selected (2)'); tap_node(ui, 'Delete')
        wait_until(lambda: {'new', 'old'}.isdisjoint(ui.state()['recordings']), 'Batch was not deleted')
        assert all(id in ui.state()['recordings'] for id in ['active','future','sooner','partial','failed','other'])
        tap_node(ui, 'Issues'); tap_node(ui, 'Matchup partial')
        expect(ui, 'Resume'); expect(ui, 'Delete Recording…')
        screenshot(ui, name+'-issues.png'); ui.press(4)
        tap_node(ui, 'Completed'); tap_node(ui, 'Other · 26')
        width, height = map(int, size.split('x'))
        ui.run('shell', 'input', 'swipe', str(width//2), str(height*4//5), str(width//2), str(height//3), '600')
        first = sorted(label for label in text(ui) if label.startswith('Matchup archive-'))[0]
        tap_node(ui, first); tap_node(ui, 'Resume')
        wait_until(lambda: bool(ui.state()['recording_viewers']), 'Recording playback not attached')
        # The player replaces PhoneDvr. Back must recover its saved group and scroll.
        from phone_dvr import controls
        controls(ui)
        tap_node(ui, 'Back')
        expect(ui, 'Back to titles'); expect(ui, first)
        screenshot(ui, name+'-returned-group.png')
        print('PASS '+name+' grouping, individual/group selection, failures, batch deletion, playback scroll restoration and Issues', flush=True)
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    ui.run('shell', 'wm', 'size', 'reset'); ui.run('shell', 'wm', 'density', 'reset')


if __name__ == '__main__':
    playback_fixture.recording_fixture = recordings
    if len(sys.argv) > 1 and sys.argv[1] == '--serve':
        sys.argv.pop(1)
        playback_fixture.main()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('serial'); parser.add_argument('apk', type=Path); parser.add_argument('output', type=Path)
        parser.add_argument('--adb', default='adb'); parser.add_argument('--port', type=int, default=18768)
        parser.add_argument('--layout', choices=['all','tv','touch','phone','tablet'], default='all')
        run(parser.parse_args())
