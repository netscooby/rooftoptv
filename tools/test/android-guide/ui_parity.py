"""Check UI parity on a disposable touch emulator against playback_fixture.py."""
import argparse
from pathlib import Path
from navigation_stress import Stress, PACKAGE
from navigation_revision import expect, text, wait_until, options
from phone_navigation import tap_node, program_cells, bounds, watchers, watches, screenshot
from phone_multiview import board, active, tap_bounds, inits


def ordered(ui, labels):
    actual = [n.get('text') for n in ui.ui().iter('node') if n.get('text') in labels]
    assert actual == labels, actual


def menu(ui, label):
    tap_node(ui, 'Navigation menu')
    tap_node(ui, label)


def tap_control(ui, label):
    for _ in range(5):
        root = ui.ui()
        target = next((n for n in root.iter('node') if n.get('text') == label), None)
        if target is not None:
            tap_bounds(ui, bounds(target))
            return
        box = bounds(next(root.iter('node')))
        tap_bounds(ui, box)
    raise AssertionError(f'Missing playback control {label}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('serial')
    parser.add_argument('output', type=Path)
    parser.add_argument('--adb', default='adb')
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--followup-only', action='store_true')
    args = parser.parse_args()
    assert args.serial.startswith('emulator-'), 'Use a disposable emulator'
    args.cadence = 120
    ui = Stress(args)
    old_size = ui.run('shell', 'wm', 'size')
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    options(ui, empty_dvr=0)
    before = len(ui.state()['schedule_requests'])
    try:
        ui.run('shell', 'wm', 'size', '420x820')
        ui.run('shell', 'am', 'start', '-n', f'{PACKAGE}/.MainActivity')
        expect(ui, 'Now')
        if not args.followup_only:
            tap_node(ui, 'Navigation menu')
            ordered(ui, ['Start Multiview', 'Stop Playback', 'Search', 'Guide Filter', 'Recordings', 'Status', 'Exit Rooftop TV'])
            tap_node(ui, 'Guide Filter')
            expect(ui, 'Type')
            ordered(ui, ['All Channels  ✓', 'Favorites', 'HD Only', 'Type'])
            ui.press(4)
            menu(ui, 'Recordings')
            expect(ui, 'Back to Guide')
            ordered(ui, ['All', 'Recording', 'Scheduled', 'Completed', 'Issues', 'Series', 'Back to Guide'])
            assert 'Refresh' not in text(ui)
            tap_node(ui, 'Series')
            expect(ui, 'Create series')
            print('PASS touch main menu, guide filters and recordings categories', flush=True)
            tap_node(ui, 'Back to Guide')
            expect(ui, 'Now')
        cells = program_cells(ui, 'Stress Channel 008 Program')
        assert cells
        tap_bounds(ui, bounds(cells[0]))
        if not args.followup_only:
            expect(ui, 'Record')
            tap_node(ui, 'Record')
            expect(ui, 'This program')
            assert 'Synthetic stress listing.' not in text(ui)
            tap_node(ui, 'Series')
            expect(ui, 'Keywords only')
            screenshot(ui, 'schedule.png')
            ui.press(4)
        tap_node(ui, 'Watch Live')
        wait_until(lambda: len(watchers(ui)) == 1, 'Live viewer missing')
        connected = watchers(ui)
        watch_count = len(watches(ui))
        player_count = inits(ui)
        for attempt in range(3):
            tap_control(ui, 'Guide')
            if 'Now' in text(ui):
                break
        expect(ui, 'Now')
        preview = next(n for n in ui.ui().iter('node') if n.get('resource-id', '').endswith('/exo_content_frame'))
        assert bounds(preview)[3] > bounds(preview)[1]
        now_node = next(n for n in ui.ui().iter('node') if n.get('text') == 'Now')
        assert bounds(preview)[3] <= bounds(now_node)[1]
        assert watchers(ui) == connected and len(watches(ui)) == watch_count
        screenshot(ui, 'guide-preview.png')
        for size in ('820x1100', '1100x820'):
            ui.run('shell', 'wm', 'size', size)
            expect(ui, 'Now')
            assert watchers(ui) == connected and len(watches(ui)) == watch_count and inits(ui) == player_count
            screenshot(ui, f'guide-preview-{size}.png')
        ui.run('shell', 'wm', 'size', '420x820')
        expect(ui, 'Now')
        menu(ui, 'Resume Playback')
        assert watchers(ui) == connected and len(watches(ui)) == watch_count
        assert inits(ui) == player_count
        print('PASS touch full Guide preview and Resume retain the same viewer without Watch', flush=True)
        if not args.followup_only:
            tap_control(ui, 'Record')
            wait_until(lambda: len(ui.state()['schedule_requests']) == before + 1, 'Record did not start immediately')
            assert ui.state()['schedule_requests'][-1]['now'] is True
            assert ui.state()['schedule_requests'][-1]['post'] == 0
            tap_control(ui, 'Recording…')
            expect(ui, 'Stop Recording')
            ordered(ui, ['Stop Recording', 'Add 15 minutes', 'Add 30 minutes', 'Add 1 hour', 'Close'])
            ui.press(4)
        tap_control(ui, 'Stop')
        expect(ui, 'Now')
        wait_until(lambda: not watchers(ui), 'Stop leaked live viewer')
        assert ui.state()['recordings']['active' if args.followup_only else f'scheduled-{before + 1}'] == 'recording'
        menu(ui, 'Start Multiview')
        tap_node(ui, 'Add channel')
        expect(ui, 'Now')
        tap_node(ui, '5.1')
        wait_until(lambda: len(board(ui)) == 1, 'First tile missing')
        tap_bounds(ui, bounds(board(ui)['5.1']))
        expect(ui, 'Add Screen')
        tap_node(ui, 'Add Screen')
        expect(ui, 'Now')
        tap_node(ui, '8.1')
        wait_until(lambda: len(board(ui)) == 2 and len(watchers(ui)) == 2, 'Two viewers missing')
        attached = watchers(ui)
        tap_bounds(ui, bounds(board(ui)['5.1']))
        assert active(ui) == ['5.1'] and 'Tile actions' not in text(ui)
        tap_bounds(ui, bounds(board(ui)['5.1']))
        expect(ui, 'Tile actions')
        ordered(ui, ['Add Screen', 'Remove Screen', 'Change Channel', 'Zoom', 'Captions On', 'Stop Playback', 'Exit Multiview', 'Close'])
        screenshot(ui, 'tile-menu.png')
        tap_node(ui, 'Zoom')
        expect(ui, 'Back to Multiview')
        assert watchers(ui) == attached
        ui.press(4)
        ui.press(4)
        expect(ui, 'Now')
        assert any(n.get('content-desc') == 'Playback preview' for n in ui.ui().iter('node'))
        assert watchers(ui) == attached
        menu(ui, 'Resume Playback')
        assert watchers(ui) == attached
        tap_bounds(ui, bounds(board(ui)['5.1']))
        expect(ui, 'Stop Playback')
        tap_node(ui, 'Stop Playback')
        wait_until(lambda: len(watchers(ui)) == 1, 'Tile Stop did not isolate viewer')
        assert len(board(ui)) == 2 and ui.state()['recordings']['active' if args.followup_only else f'scheduled-{before + 1}'] == 'recording'
        if args.followup_only:
            print('PASS touch Guide preview/Resume, phone/tablet player continuity, Multiview preview/return, zoom and isolated Stop', flush=True)
        else:
            print('PASS touch menus, guide form, immediate Record, active recording controls, zoom continuity and isolated tile Stop', flush=True)
    except Exception:
        screenshot(ui, 'failure.png')
        (ui.output / 'failure.xml').write_text(ui.run('exec-out', 'cat', '/sdcard/guide-stress.xml'), encoding='utf-8')
        raise
    finally:
        ui.press(3)
        wait_until(lambda: not watchers(ui), 'Fixture viewer remained after Home')
        ui.run('shell', 'am', 'force-stop', PACKAGE)
        import re
        old = re.search(r'Override size: (\d+x\d+)', old_size)
        ui.run('shell', 'wm', 'size', old[1] if old else 'reset')
        ui.press(19)


if __name__ == '__main__':
    main()
