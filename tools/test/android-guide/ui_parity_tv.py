"""Check native TV parity with the synthetic fixture and a disposable emulator."""
import argparse
from pathlib import Path
from navigation_stress import Stress, PACKAGE
from navigation_revision import expect, text, wait_until, options
from phone_navigation import tap_node, watchers, watches, screenshot, set_prefs
from phone_multiview import board, active, info
import time
from ui_parity import ordered
from multiview_navigation import choose, assign
from xml.etree import ElementTree as ET


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('serial')
    p.add_argument('output', type=Path)
    p.add_argument('--adb', default='adb')
    p.add_argument('--port', type=int, default=18765)
    args = p.parse_args()
    assert args.serial.startswith('emulator-')
    args.cadence = 120
    ui = Stress(args)
    options(ui, empty_dvr=0)
    saved_prefs = ui.run('shell', 'run-as', PACKAGE, 'cat', 'shared_prefs/rooftoptv.xml')
    prefs = ET.fromstring(saved_prefs)
    key = f'lastPlayed:http://127.0.0.1:{ui.port}'
    entry = prefs.find(f"string[@name='{key}']")
    if entry is None:
        entry = ET.SubElement(prefs, 'string', name=key)
    entry.text = '5.1'
    ui.run('shell', 'am', 'force-stop', PACKAGE)
    set_prefs(ui, ET.tostring(prefs, encoding='unicode'))
    try:
        ui.start()
        expect(ui, 'TV Guide')
        tap_node(ui, 'Menu')
        ordered(ui, ['Start Multiview', 'Stop Playback', 'Search', 'Guide Filter', 'Recordings', 'Status', 'Exit Rooftop TV'])
        tap_node(ui, 'Guide Filter')
        expect(ui, 'Type')
        tap_node(ui, 'Type')
        expect(ui, 'Sports')
        ui.press(4)
        ui.press(4)
        ui.press(4)
        tap_node(ui, 'Menu')
        tap_node(ui, 'Recordings')
        expect(ui, 'Back to Guide')
        ordered(ui, ['All', 'Recording', 'Scheduled', 'Completed', 'Issues', 'Series', 'Back to Guide'])
        assert 'Refresh' not in text(ui)
        tap_node(ui, 'Back to Guide')
        expect(ui, 'TV Guide')
        tap_node(ui, 'Record')
        expect(ui, 'This program')
        tap_node(ui, 'Series')
        expect(ui, 'Keywords only')
        assert 'Synthetic stress listing.' not in text(ui)
        screenshot(ui, 'schedule.png')
        ui.press(4)
        print('PASS TV main menu, filters, library and single recording form', flush=True)
        tap_node(ui, 'Watch Live')
        wait_until(lambda: len(watchers(ui)) == 1, 'Single TV viewer missing')
        single_viewer = watchers(ui)
        single_watches = len(watches(ui))
        for _ in range(2):
            ui.press(4)
            if 'TV Guide' in text(ui):
                break
        expect(ui, 'TV Guide')
        tap_node(ui, 'Menu')
        ordered(ui, ['Start Multiview', 'Resume Playback', 'Stop Playback', 'Search', 'Guide Filter', 'Recordings', 'Status', 'Exit Rooftop TV'])
        tap_node(ui, 'Resume Playback')
        assert watchers(ui) == single_viewer and len(watches(ui)) == single_watches
        ui.press(86)
        expect(ui, 'TV Guide')
        wait_until(lambda: not watchers(ui), 'TV single Stop did not release viewer')
        print('PASS TV single-channel Guide and Resume keep the existing attachment', flush=True)
        tap_node(ui, 'Menu')
        tap_node(ui, 'Start Multiview')
        expect(ui, 'Add Screen')
        ui.press(23)
        expect(ui, 'Assign Channel')
        assign(ui, '5.1')
        wait_until(lambda: len(watchers(ui)) == 1, 'TV tile did not start')
        first_channel = next(iter(board(ui)))
        ui.press(23)
        expect(ui, 'Remove Screen')
        ordered(ui, ['Add Screen', 'Remove Screen', 'Change Channel', 'Zoom', 'Captions On', 'Stop Playback', 'Exit Multiview', 'Close'])
        choose(ui, 'Add Screen')
        expect(ui, 'Assign Channel')
        ui.press(20)
        ui.press(20)
        assign(ui, '8.1')
        wait_until(lambda: len(watchers(ui)) == 2, 'Second TV tile did not start')
        attached = watchers(ui)
        ui.press(21)
        assert active(ui) == [first_channel]
        ui.press(21)
        assert info(ui, first_channel)
        time.sleep(5.3)
        assert not info(ui, first_channel) and active(ui) == [first_channel]
        count = len(watches(ui))
        ui.press(4)
        expect(ui, 'TV Guide')
        tap_node(ui, 'Menu')
        ordered(ui, ['Resume Multiview', 'Resume Playback', 'Stop Playback', 'Search', 'Guide Filter', 'Recordings', 'Status', 'Exit Rooftop TV'])
        tap_node(ui, 'Resume Playback')
        assert watchers(ui) == attached and len(watches(ui)) == count
        print('PASS TV info timeout and Guide/Resume preserve selection and viewers', flush=True)
        assert not any(label.startswith('Tile Actions') for label in text(ui))
        ui.press(23)
        time.sleep(5.3)
        expect(ui, 'Zoom')
        choose(ui, 'Zoom')
        assert watchers(ui) == attached
        ui.press(23)
        expect(ui, 'Back to Multiview')
        choose(ui, 'Back to Multiview')
        ui.press(23)
        expect(ui, 'Stop Playback')
        choose(ui, 'Stop Playback')
        wait_until(lambda: len(watchers(ui)) == 1, 'TV tile Stop did not isolate viewer')
        assert ui.state()['recordings']['active'] == 'recording'
        print('PASS TV menus, type filter, recording form, D-pad tile selection, OK actions, zoom and isolated Stop', flush=True)
    except Exception:
        screenshot(ui, 'failure.png')
        (ui.output / 'failure.xml').write_text(ui.run('exec-out', 'cat', '/sdcard/guide-stress.xml'), encoding='utf-8')
        raise
    finally:
        ui.press(3)
        wait_until(lambda: not watchers(ui), 'Fixture viewer remained after Home')
        ui.run('shell', 'am', 'force-stop', PACKAGE)
        set_prefs(ui, saved_prefs)


if __name__ == '__main__':
    main()
