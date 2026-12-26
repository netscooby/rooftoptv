"""Single-stream Android TV memory/recovery sweep against loopback fixtures, never a physical TV."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.request import urlopen
from xml.etree import ElementTree as ET

from heap_census import census
from navigation_revision import expect, text, wait_until
from navigation_stress import PACKAGE, Stress
from phone_navigation import set_prefs, tap_node


class Sweep:
    def __init__(self, args):
        self.args = args
        self.ui = Stress(args)
        self.output = args.output
        self.started = time.monotonic()
        self.phase = 'setup'
        self.index = 0
        self.pid = None
        self.samples = []
        self.last_sample = 0

    def endpoint(self, path, upstream=False):
        port = self.args.upstream if upstream else self.args.port
        with urlopen(f'http://127.0.0.1:{port}{path}', timeout=8) as response:
            return json.load(response)

    def fault(self, mode):
        self.endpoint(f'/__fault?mode={mode}')
        print(f'{self.elapsed():.1f}s {self.phase}: network {mode}', flush=True)

    def elapsed(self):
        return time.monotonic() - self.started

    def capture(self):
        pid = self.ui.run('shell', 'pidof', PACKAGE)
        assert pid == self.pid, f'PID changed from {self.pid} to {pid}'
        prefix = self.output / f'{self.index:03}-{self.phase}'
        self.index += 1
        mem = self.ui.run('shell', 'dumpsys', 'meminfo', self.pid)
        prefix.with_suffix('.meminfo.txt').write_text(mem, encoding='utf-8')
        status = self.ui.run('shell', 'run-as', PACKAGE, 'cat', f'/proc/{self.pid}/status')
        prefix.with_suffix('.status.txt').write_text(status, encoding='utf-8')
        fd = self.ui.run('shell', 'run-as', PACKAGE, 'sh', '-c', f"'ls /proc/{self.pid}/fd | wc -l'")
        state = self.endpoint('/fixture/state', upstream=True)
        proxy = self.endpoint('/__state')
        def match(pattern, body=mem):
            value = re.search(pattern, body, re.M)
            return int(value[1]) if value else None
        row = dict(utc=datetime.now(timezone.utc).isoformat(), seconds=round(self.elapsed(), 2), phase=self.phase,
                   pid=self.pid, pss_kib=match(r'^\s*TOTAL(?: PSS)?:?\s+(\d+)'),
                   java_pss_kib=match(r'^\s*Java Heap:\s+(\d+)'), native_pss_kib=match(r'^\s*Native Heap:\s+(\d+)'),
                   java_alloc_kib=match(r'^\s*Dalvik Heap\s+(?:\d+\s+){5}(\d+)'),
                   native_alloc_kib=match(r'^\s*Native Heap\s+(?:\d+\s+){5}(\d+)'),
                   threads=match(r'^Threads:\s+(\d+)', status), fds=int(fd), viewers=len(state['viewers']),
                   watches=sum(event['op'] == 'watch' for event in state['requests']), proxy_active=proxy['active'])
        self.samples.append(row)
        with (self.output / 'samples.csv').open('w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=row.keys())
            writer.writeheader()
            writer.writerows(self.samples)
        self.last_sample = time.monotonic()
        return row

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if time.monotonic() - self.last_sample >= self.args.interval:
                self.capture()
            time.sleep(min(1, max(0, end - time.monotonic())))

    def heap(self, label):
        self.capture()
        device = f'/data/local/tmp/rooftoptv-{label}.hprof'
        result = self.ui.run('shell', 'am', 'dumpheap', '-g', self.pid, device)
        (self.output / f'{label}.dump-command.txt').write_text(result, encoding='utf-8')
        raw = self.output / f'{label}.android.hprof'
        for _ in range(30):
            stat = self.ui.run('shell', 'stat', '-c', '%s', device)
            if stat.isdecimal() and int(stat) > 10000:
                time.sleep(2)
                if self.ui.run('shell', 'stat', '-c', '%s', device) == stat:
                    break
            time.sleep(1)
        self.ui.run('pull', device, str(raw))
        standard = self.output / f'{label}.hprof'
        subprocess.run([self.args.hprof_conv, str(raw), str(standard)], check=True, timeout=60)
        summary = census(standard)
        (self.output / f'{label}.census.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        (self.output / f'{label}.resources.txt').write_text(self.ui.run('shell', 'dumpsys', 'media.resource_manager'), encoding='utf-8')
        self.ui.run('shell', 'rm', '-f', device)
        counts = {row['class']: row['count'] for row in summary['interesting']}
        print(f'{self.elapsed():.1f}s heap {label}: owner={counts.get("com.netscooby.rooftoptv.LivePlayback", 0)} '
              f'player={counts.get("androidx.media3.exoplayer.ExoPlayerImpl", 0)} '
              f'controller={counts.get("com.netscooby.rooftoptv.Controller", 0)}', flush=True)

    def settled(self, label, seconds):
        self.phase = label
        self.wait(seconds)
        self.capture()

    def run(self):
        ui = self.ui
        assert not self.endpoint('/fixture/state', upstream=True)['viewers'], 'Start a fresh fixture'
        saved = ui.run('shell', 'run-as', PACKAGE, 'cat', 'shared_prefs/rooftoptv.xml')
        # Keep the preference copy local; it is never included in the public summary.
        (self.output / 'saved-prefs.xml').write_text(saved, encoding='utf-8')
        prefs = ET.fromstring(saved)
        def put(kind, name, value):
            old = prefs.find(f"{kind}[@name='{name}']")
            if old is None:
                old = ET.SubElement(prefs, kind, name=name)
            if kind == 'string':
                old.text = str(value)
            else:
                old.set('value', str(value))
        put('string', 'server', f'http://127.0.0.1:{self.args.port}')
        put('string', f'lastPlayed:http://127.0.0.1:{self.args.port}', '8.1')
        put('boolean', 'playLastChannel', 'true')
        put('int', 'backBufferSec', self.args.back_buffer)
        ui.run('shell', 'am', 'force-stop', PACKAGE)
        set_prefs(ui, ET.tostring(prefs, encoding='unicode'))
        ui.run('logcat', '-c')
        try:
            ui.start()
            self.pid = ui.run('shell', 'pidof', PACKAGE)
            metadata = dict(pid=self.pid, back_buffer_seconds=self.args.back_buffer, start_utc=datetime.now(timezone.utc).isoformat(),
                            model=ui.run('shell', 'getprop', 'ro.product.model'),
                            api=ui.run('shell', 'getprop', 'ro.build.version.sdk'))
            (self.output / 'metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
            wait_until(lambda: len(self.endpoint('/fixture/state', upstream=True)['viewers']) == 1, 'Autoplay did not attach')
            self.settled('warmup', self.args.warmup)
            self.heap('baseline')
            self.settled('baseline-post-dump', 20)
            for index, (mode, seconds) in enumerate([('disconnect', 5), ('disconnect', 28), ('http503', 28)] * self.args.rounds, 1):
                self.phase = f'drop-{index}-{mode}'
                self.fault(mode)
                self.wait(seconds)
                self.fault('online')
                self.settled(f'recovered-{index}', self.args.recovery)
                labels = text(ui)
                if 'Retry' in labels:
                    print(f'{self.elapsed():.1f}s manual Retry after bounded recovery', flush=True)
                    tap_node(ui, 'Retry')
                    self.wait(25)
                if index % 3 == 0:
                    self.heap(f'after-{index}-drops')
            self.phase = 'blackhole'
            self.fault('hang')
            self.wait(55)
            self.fault('online')
            self.settled('blackhole-restored', 110)
            labels = text(ui)
            if 'Retry' in labels:
                tap_node(ui, 'Retry')
                self.wait(35)
            self.heap('after-blackhole')
            self.settled('final-healthy', 60)
            self.heap('final-active')
            ui.press(86)
            wait_until(lambda: not self.endpoint('/fixture/state', upstream=True)['viewers'], 'Viewer leaked after Stop', timeout=60)
            self.settled('stopped', 30)
            self.heap('stopped')
            expect(ui, 'TV Guide')
            tap_node(ui, 'Menu')
            tap_node(ui, 'Exit Rooftop TV')
            self.settled('activity-finished', 20)
            self.heap('finished')
            (self.output / 'proxy-final.json').write_text(json.dumps(self.endpoint('/__state'), indent=2), encoding='utf-8')
            (self.output / 'fixture-final.json').write_text(json.dumps(self.endpoint('/fixture/state', upstream=True), indent=2), encoding='utf-8')
            print('PASS sweep completed with one PID; snapshots require analysis before a leak conclusion', flush=True)
        finally:
            try:
                self.fault('online')
                if self.pid:
                    log = ui.run('logcat', '-d', '-v', 'threadtime', '--pid', self.pid)
                    (self.output / 'logcat.txt').write_text(log, encoding='utf-8')
                    diagnostic_prefs = ET.fromstring(ui.run('shell', 'run-as', PACKAGE, 'cat', 'shared_prefs/rooftoptv.xml'))
                    events = diagnostic_prefs.find("string[@name='events']")
                    event_text = (events.text or '') if events is not None else ''
                    (self.output / 'playback-events.txt').write_text(event_text, encoding='utf-8')
            finally:
                ui.run('shell', 'am', 'force-stop', PACKAGE)
                set_prefs(ui, saved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('serial')
    parser.add_argument('output', type=Path)
    parser.add_argument('--adb', default='adb')
    parser.add_argument('--port', type=int, default=18767)
    parser.add_argument('--upstream', type=int, default=18765)
    parser.add_argument('--hprof-conv', required=True)
    parser.add_argument('--warmup', type=int, default=90)
    parser.add_argument('--recovery', type=int, default=45)
    parser.add_argument('--rounds', type=int, default=2)
    parser.add_argument('--interval', type=int, default=10)
    parser.add_argument('--back-buffer', type=int, default=60)
    args = parser.parse_args()
    if not args.serial.startswith('emulator-'):
        parser.error('This automated fault sweep is restricted to a disposable emulator')
    args.cadence = 120
    args.output.mkdir(parents=True, exist_ok=False)
    Sweep(args).run()


if __name__ == '__main__':
    main()
