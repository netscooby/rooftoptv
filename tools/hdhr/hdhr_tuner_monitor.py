#!/usr/bin/env python3
"""RooftopTV read-only HDHomeRun monitor with per-tuner stale/error state.

Python 3.9+ standard library. Keep this file alongside hdhr_common.py.
Interactive output refreshes until Ctrl-C; redirected output defaults to one snapshot.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
import shutil
import sys
import time

from hdhr_common import Device, integer, seconds, text

COLUMNS = [('Channel', 'Virtual Channel'), ('Frequency', 'Frequency'), ('Prog', 'Program Number'),
           ('Mod', 'Modulation Lock'), ('Strength', 'Signal Strength'), ('Quality', 'Signal Quality'),
           ('Symbol', 'Symbol Quality'), ('Rate', 'Streaming Rate'), ('In use by', 'Resource Lock')]
ALT_SCREEN_ON = '\x1b[?1049h\x1b[?25l'
ALT_SCREEN_OFF = '\x1b[?25h\x1b[?1049l'


class Snapshot:
    def __init__(self, device):
        self.device, self.rows, self.errors, self.updated = device, {}, {}, {}
        self.summary_error = ''

    def poll(self):
        try:
            indexes = list(self.device.summary())
            self.summary_error = ''
        except (OSError, ValueError) as exc:
            self.summary_error = text(exc)
            indexes = list(self.rows)
            count = self.device.info.get('TunerCount')
            if not indexes and isinstance(count, int) and 0 < count <= 64:
                indexes = list(range(count))
        if not indexes:
            return
        # One slow/broken tuner does not discard successful rows from other tuners.
        with ThreadPoolExecutor(max_workers=min(4, len(indexes))) as pool:
            requests = {index: pool.submit(self.device.status, index) for index in indexes}
            for index, future in requests.items():
                try:
                    self.rows[index] = future.result()
                    self.updated[index] = time.monotonic()
                    self.errors.pop(index, None)
                except (OSError, ValueError) as exc:
                    self.rows.setdefault(index, {})
                    self.errors[index] = text(exc)

    def state(self, index):
        if index not in self.updated:
            return 'NO RESPONSE (no successful reading)'
        age = max(0, time.monotonic() - self.updated[index])
        if index in self.errors:
            return f'STALE {age:.0f}s: {self.errors[index]}'
        return f'updated {age:.0f}s ago'


def value(status, label):
    result = text(status.get(label, ''))
    return '-' if result.lower() in ('', 'none') else result


def render(snapshot, width=120, compact=False):
    if not snapshot.rows:
        return ['NO RESPONSE: waiting for device; ' + snapshot.summary_error]
    rows = [[str(index)] + [value(status, label) for _, label in COLUMNS]
            for index, status in sorted(snapshot.rows.items())]
    headings = ['Tuner'] + [heading for heading, _ in COLUMNS]
    widths = [max(len(headings[n]), *(len(row[n]) for row in rows)) for n in range(len(headings))]
    table_width = sum(widths) + 3 * len(widths) + 1
    if compact or table_width > width:
        lines = []
        for index, status in sorted(snapshot.rows.items()):
            lines.extend([f'Tuner {index}: {value(status, "Virtual Channel")} | {snapshot.state(index)}',
                          f'  RF {value(status, "Frequency")} | prog {value(status, "Program Number")} | {value(status, "Modulation Lock")}',
                          f'  strength {value(status, "Signal Strength")} | quality {value(status, "Signal Quality")} | symbol {value(status, "Symbol Quality")}',
                          f'  rate {value(status, "Streaming Rate")} | owner {value(status, "Resource Lock")}'])
        return lines
    rule = '+' + '+'.join('-' * (size + 2) for size in widths) + '+'
    def line(row):
        return '|' + '|'.join(f' {cell:<{size}} ' for cell, size in zip(row, widths)) + '|'
    lines = [rule, line(headings), rule] + [line(row) for row in rows] + [rule]
    return lines + [f'Tuner {index}: {snapshot.state(index)}' for index in sorted(snapshot.rows)]


def enable_ansi():
    if os.name != 'nt':
        return True
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32')
    kernel.GetStdHandle.restype = wintypes.HANDLE
    kernel.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.SetConsoleMode.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    handle = kernel.GetStdHandle(wintypes.DWORD(-11 & 0xffffffff))
    mode = wintypes.DWORD()
    return bool(kernel.GetConsoleMode(handle, ctypes.byref(mode))
                and kernel.SetConsoleMode(handle, mode.value | 4))


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host')
    parser.add_argument('-i', '--interval', type=seconds, default=5, help='delay after each poll (default 5 seconds)')
    parser.add_argument('--timeout', type=seconds, default=5, help='per-socket timeout (default 5 seconds)')
    count = parser.add_mutually_exclusive_group()
    count.add_argument('--once', action='store_true', help='one snapshot, no terminal control sequences')
    count.add_argument('--count', type=integer, help='print this many snapshots, including when redirected')
    parser.add_argument('--compact', action='store_true', help='always use the stacked narrow-terminal layout')
    return parser.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    device = Device(args.host, args.timeout)
    try:
        device.discover()
    except (OSError, ValueError):
        pass
    snapshot = Snapshot(device)
    live = sys.stdout.isatty() and not args.once and args.count is None
    count = None if live else args.count or 1
    ansi = live and enable_ansi()
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(errors='replace')
    polls = 0
    try:
        if ansi:
            sys.stdout.write(ALT_SCREEN_ON)
        while True:
            snapshot.poll()
            size = shutil.get_terminal_size((120, 40))
            lines = [text(device.info.get('FriendlyName') or 'HDHomeRun') + ' at ' + text(args.host),
                     time.strftime('%Y-%m-%d %H:%M:%S') + f' | poll delay {args.interval:g}s', '']
            if snapshot.summary_error:
                lines.append('SUMMARY ERROR: ' + snapshot.summary_error)
            lines += render(snapshot, size.columns - 1, args.compact)
            if live:
                lines.append('Ctrl-C to quit; each row shows its own freshness')
            if ansi:
                sys.stdout.write('\x1b[H' + ''.join(line[:max(1, size.columns - 1)] + '\x1b[K\n'
                                                   for line in lines[:max(1, size.lines - 1)]) + '\x1b[J')
            else:
                print('\n'.join(lines) + '\n')
            sys.stdout.flush()
            polls += 1
            if count is not None and polls >= count:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        if ansi:
            sys.stdout.write(ALT_SCREEN_OFF)
            sys.stdout.flush()
    return 0 if snapshot.rows and snapshot.updated and not snapshot.errors and not snapshot.summary_error else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        print('Monitor failed: ' + text(exc), file=sys.stderr)
        sys.exit(1)
