"""Memory-only web adapter for the standalone HDHomeRun diagnostics."""
import importlib.util
from pathlib import Path
import secrets
import sys
import threading
import time
import re
import shutil


def load(name):
    folder = Path(__file__).parent
    if not (folder / 'hdhr_common.py').is_file():
        folder = folder.parent / 'tools/hdhr'
    spec = importlib.util.spec_from_file_location(name, folder / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


common = load('hdhr_common')
scan = load('hdhr_signal_scan')
monitor = load('hdhr_tuner_monitor')
# Channel identities and raw device errors must not enter service logs.
scan.log = lambda message: None


class Tools:
    def __init__(self, host):
        self.host = host
        self.lock = threading.RLock()
        self.monitor_lock = threading.Lock()
        self.snapshot = None
        self.scanner = None
        self.running = False
        self.token = ''
        self.cancel_lock = threading.Lock()
        self.cancelled = {}
        self.error = ''
        self.alignment = None

    def device(self):
        return common.Device(self.host(), 3)

    def lineup(self):
        return [{'guide': str(c['GuideNumber']), 'name': c.get('GuideName', '')}
                for c in self.device().lineup()]

    def tuners(self):
        with self.monitor_lock:
            host = self.host()
            if self.snapshot is None or self.monitor_host != host:
                self.snapshot = monitor.Snapshot(self.device())
                self.monitor_host = host
            self.snapshot.poll()
            return {'error': self.snapshot.summary_error, 'tuners': [
                {'tuner': i, 'state': self.snapshot.state(i), 'values': values}
                for i, values in sorted(self.snapshot.rows.items())]}

    def start(self, body):
        channels = body.get('channels')
        workers = body.get('workers', 1)
        token = body.get('token', secrets.token_hex(16))
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('Invalid scan session.')
        if (not isinstance(channels, list) or not channels or len(channels) > 1000
                or any(not isinstance(c, str) for c in channels)
                or type(workers) is not int or not 1 <= workers <= 4):
            raise ValueError('Select stations and between one and four workers.')
        with self.lock:
            if self.was_cancelled(token):
                return self.cancelled_view(token)
            if self.alignment and self.alignment.busy():
                raise ValueError('Stop antenna alignment before starting a scan.')
            if self.running:
                raise ValueError('A scan is already running. Wait for it to finish or stop it first.')
            if self.scanner and self.scanner.fatal:
                raise ValueError('Previous stream cleanup failed. Check tuner status before restarting the service.')
            device = self.device()
            info, lineup, summary = device.discover(), device.lineup(), device.summary()
            wanted = set(channels)
            if wanted - {str(c['GuideNumber']) for c in lineup}:
                raise ValueError('A selected station is no longer in the lineup.')
            args = scan.arguments([self.host(), '--workers', str(workers), '--timeout', '3',
                                   '--retry-attempts', '1'])
            jobs = [scan.Job(c) for c in lineup if str(c['GuideNumber']) in wanted]
            nextgen = scan.KNOWN_NEXTGEN.get(str(info.get('ModelNumber')), set()) & set(summary)
            if self.was_cancelled(token):
                return self.cancelled_view(token)
            self.scanner = scan.Scanner(device, jobs, summary, nextgen, args)
            self.token, self.error, self.running = token, '', True
            self.last_poll = time.monotonic()
            threading.Thread(target=self.run, daemon=True).start()
            threading.Thread(target=self.expire, args=(self.token,), daemon=True).start()
            return self.view(self.token)

    @staticmethod
    def cancelled_view(token):
        return {'token': token, 'running': False, 'rows': [], 'cancelled': True,
                'error': '', 'cleanup_failed': False}

    def was_cancelled(self, token):
        with self.cancel_lock:
            return token in self.cancelled

    def cancel(self, token):
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('Invalid scan session.')
        # Record cancellation independently of a slow device discovery holding
        # the session lock. A close beacon may also arrive before start itself.
        with self.cancel_lock:
            now = time.monotonic()
            self.cancelled = {key: stamp for key, stamp in self.cancelled.items() if now-stamp < 120}
            if len(self.cancelled) >= 128:
                self.cancelled.pop(next(iter(self.cancelled)))
            self.cancelled[token] = now
        with self.lock:
            if token != self.token or self.scanner is None:
                return self.cancelled_view(token)
            return self.view(token, stop=True)

    def run(self):
        try:
            self.scanner.run()
        except Exception:
            with self.lock:
                self.error = 'Scan could not complete. Check tuner connectivity and try again.'
            self.scanner.cancel()
        finally:
            with self.lock:
                self.running = False

    def expire(self, token):
        while True:
            time.sleep(2)
            with self.lock:
                if token != self.token or not self.running:
                    return
                if time.monotonic() - self.last_poll > 30:
                    self.scanner.cancel()
                    return

    def view(self, token, stop=False):
        with self.lock:
            if not token or token != self.token:
                raise ValueError('Scan expired or belongs to another page. Start a new scan.')
            self.last_poll = time.monotonic()
            if stop:
                self.scanner.cancel()
            with self.scanner.lock:
                rows = [dict(j.row) for j in self.scanner.jobs]
            return {'token': self.token, 'running': self.running, 'rows': rows,
                    'cancelled': self.scanner.stopped.is_set(), 'error': self.error,
                    'cleanup_failed': self.scanner.fatal}


class Alignment:
    """One page-owned tuner reservation, independent of preview recovery."""
    LEASE = 30

    def __init__(self, tools, reserve, update, release, launch, kill, exited, classify=None):
        self.tools = tools
        self.reserve, self.update, self.release = reserve, update, release
        self.launch, self.kill, self.exited = launch, kill, exited
        self.classify = classify or (lambda channel: scan.Job(channel).nextgen)
        self.session = None
        self.cancelled = {}
        tools.alignment = self

    def busy(self):
        return self.session is not None

    def start(self, body):
        token, channel = body.get('token'), body.get('channel')
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('Invalid alignment session.')
        if not isinstance(channel, str) or not re.fullmatch(r'\d+(?:\.\d+)?', channel):
            raise ValueError('Select a station.')
        with self.tools.lock:
            now = time.monotonic()
            self.cancelled = {t: at for t, at in self.cancelled.items() if now-at < 60}
            if token in self.cancelled:
                raise ValueError('Alignment was stopped. Press Play to start again.')
            if self.session:
                if token == self.session['token']:
                    return self.view(token)
                raise ValueError('Antenna alignment is already in use by another page.')
            if self.tools.running or (self.tools.scanner and self.tools.scanner.fatal):
                raise ValueError('Stop the signal scan and confirm tuner cleanup first.')
            device = self.tools.device()
            info = device.discover()
            selected = next((c for c in device.lineup() if str(c['GuideNumber']) == channel), None)
            if not selected:
                raise ValueError('The selected station is no longer in the lineup.')
            if scan.Job(selected).drm:
                raise ValueError('Encrypted stations cannot be previewed. Select an unencrypted station.')
            summary = device.summary()
            nextgen = self.classify(selected)
            capable = scan.KNOWN_NEXTGEN.get(str(info.get('ModelNumber')), set())
            candidates = [i for i, state in sorted(summary.items()) if state.lower() == 'not in use'
                          and (not nextgen or i in capable)]
            if not candidates:
                raise ValueError('No idle capable tuner. Stop another stream or try again later.')
            target = device.stream_target(selected, candidates[0])
            claim = self.reserve(target, selected)
            if claim is None:
                raise ValueError('No tuner capacity available. Stop another stream or try again later.')
            s = dict(token=token, channel=channel, tuner=candidates[0], device=device,
                     target=target, nextgen=nextgen, host=self.tools.host(), claim=claim, last_ping=time.monotonic(), stop=threading.Event(),
                     proc=None, directory=None, playlist=None, attempts=0,
                     state='Starting', values={}, sampled=None, error='', preview_at=now)
            self.session = s
            thread = threading.Thread(target=self.run, args=(s,), daemon=True)
            s['thread'] = thread
            try:
                thread.start()
            except BaseException:
                self.session = None
                self.release(claim)
                raise
            return self.view(token)

    def view(self, token):
        with self.tools.lock:
            s = self.session
            if not s or token != s['token']:
                raise ValueError('Alignment ended. Press Play to start again.')
            return dict(running=not s['stop'].is_set(), channel=s['channel'], tuner=s['tuner'],
                        state=s['state'], attempts=s['attempts'], playlist=s['playlist'],
                        values=dict(s['values']), stale=s['sampled'] is None or time.monotonic()-s['sampled'] > 4,
                        error=s['error'])

    def ping(self, token):
        with self.tools.lock:
            result = self.view(token)
            self.session['last_ping'] = time.monotonic()
            return result

    def stop(self, token):
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('Invalid alignment session.')
        with self.tools.lock:
            # A close beacon can arrive before a slow start request.
            if len(self.cancelled) >= 128:
                self.cancelled.pop(next(iter(self.cancelled)))
            self.cancelled[token] = time.monotonic()
            s = self.session
            if not s or token != s['token']:
                return {'running': False}
            s['stop'].set()
            s['state'] = 'Stopping'
        s['thread'].join(8)
        with self.tools.lock:
            return {'running': False, 'cleanup_pending': self.session is s}

    def close(self):
        with self.tools.lock:
            token = self.session['token'] if self.session else None
        return not self.stop(token).get('cleanup_pending', False) if token else True

    def retire(self, s):
        proc = s['proc']
        if proc is not None:
            self.kill(proc)
            if not self.exited(proc):
                s['state'], s['error'] = 'Stopping', 'Waiting for capture cleanup; tuner remains reserved.'
                return False
            self.update(s['claim'], None)
            s['proc'] = None
        if s['directory']:
            shutil.rmtree(s['directory'], ignore_errors=True)
        s['directory'], s['playlist'] = None, None
        return True

    def step(self, s):
        now = time.monotonic()
        if now-s['last_ping'] > self.LEASE or s['host'] != self.tools.host():
            s['stop'].set()
        if s['stop'].is_set():
            return
        try:
            fields = s['device'].status(s['tuner'], 2)
            virtual = fields.get('Virtual Channel', '').split(' ')[0]
            # Do not attribute another owner's readings to this station.
            if virtual not in (s['channel'], 'none', ''):
                s['values'], s['sampled'] = {}, None
                s['error'] = 'Tuner is in use by another client; waiting without retuning it.'
            else:
                s['values'] = {k: fields.get(k, '') for k in (
                    'Signal Strength', 'Signal Quality', 'Symbol Quality', 'Frequency',
                    'Modulation Lock', 'Streaming Rate')}
                s['sampled'], s['error'] = time.monotonic(), ''
        except Exception:
            s['error'] = 'Signal readings unavailable; retrying.'
        proc = s['proc']
        if proc is not None:
            playlist = Path(s['directory']) / 'index.m3u8'
            if playlist.is_file():
                stamp = playlist.stat().st_mtime
                if stamp != s.get('stamp'):
                    s['stamp'], s['preview_at'] = stamp, time.monotonic()
                    s['playlist'] = '/hls/.streams/' + Path(s['directory']).name + '/index.m3u8'
                    s['state'] = 'Receiving'
            # Finite input reads plus an output watchdog recover decoder hangs.
            if proc.poll() is None and time.monotonic()-s['preview_at'] < 20:
                if time.monotonic()-s['preview_at'] > 6:
                    s['state'] = 'Signal lost · retrying'
                return
            if not self.retire(s):
                return
            s['state'] = 'Signal lost · retrying'
        if s['stop'].is_set():
            return
        # Recheck on every reconnect. Never force-release or retune a busy tuner.
        summary = s['device'].summary()
        if summary.get(s['tuner'], '').lower() != 'not in use':
            s['state'] = 'Waiting for tuner'
            return
        s['attempts'] += 1
        s['state'] = 'Tuning · retrying' if s['attempts'] > 1 else 'Tuning'
        s['proc'], s['directory'] = self.launch(s['target'], s['nextgen'])
        self.update(s['claim'], s['proc'])
        s['preview_at'], s['stamp'] = time.monotonic(), None

    def run(self, s):
        try:
            while not s['stop'].is_set():
                try:
                    self.step(s)
                except Exception:
                    s['state'], s['error'] = 'Retrying', 'Tuning unavailable; retrying automatically.'
                s['stop'].wait(1)
        finally:
            # Keep the claim until the owned child is confirmed dead, even if
            # Stop raced a launch or a process was temporarily unkillable.
            while not self.retire(s):
                time.sleep(1)
            self.release(s['claim'])
            with self.tools.lock:
                if self.session is s:
                    self.session = None
