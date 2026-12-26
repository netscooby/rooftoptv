#!/usr/bin/env python3
"""RooftopTV HDHomeRun signal scanner: parallel ATSC 1.0, serial NextGen/retries.

Python 3.9+ standard library. Keep this file alongside hdhr_common.py.
No device configuration changes, retained video, forced tuner release or services.
"""

import argparse
import csv
from datetime import datetime, timezone
import os
from pathlib import Path
import queue
import re
import signal
import socket
import sys
import tempfile
import threading
import time

from hdhr_common import Device, DeviceError, indexes, integer, seconds, text

METRICS = [('Signal Strength', 'signal_strength'), ('Signal Quality', 'signal_quality'),
           ('Symbol Quality', 'symbol_quality')]
CSV_FIELDS = ['timestamp', 'channel', 'name', 'tuner', 'frequency', 'program', 'modulation',
              'signal_strength_pct', 'signal_quality_pct', 'symbol_quality_pct', 'signal_strength_min',
              'signal_quality_min', 'symbol_quality_min', 'streaming_rate', 'samples', 'status', 'attempts',
              'phase', 'signal_status', 'transport_status', 'device_error', 'error', 'first_error',
              'bytes_received', 'duration_s']
KNOWN_NEXTGEN = {'HDFX-4K': {0, 1}, 'HDHR5-4K': {0, 1}}


def log(message):
    print(text(message), file=sys.stderr, flush=True)


def channel_key(value):
    return tuple(int(part) for part in value.split('.'))


class Job:
    def __init__(self, channel, nextgen_channels=()):
        self.channel = channel
        self.number = str(channel['GuideNumber'])
        self.nextgen = (str(channel.get('VideoCodec', '')).upper() in ('HEVC', 'H265')
                        or str(channel.get('AudioCodec', '')).upper() in ('AC4', 'AC-4')
                        or self.number in nextgen_channels)
        self.drm = bool(channel.get('DRM')) or 'drm' in str(channel.get('Tags', '')).lower().split(',')
        self.attempts = 0
        self.row = self.blank()

    def blank(self):
        row = {key: '' for key in CSV_FIELDS}
        row.update(timestamp=datetime.now(timezone.utc).isoformat(timespec='seconds'), channel=self.number,
                   name=text(self.channel.get('GuideName', '')), samples=0, attempts=self.attempts,
                   status='not scanned yet', phase='pending', transport_status='not scanned', bytes_received=0)
        return row


class Stream(threading.Thread):
    """Owned stream with immediate socket shutdown and a whole-attempt deadline."""
    def __init__(self, device, channel, tuner, timeout, deadline):
        super().__init__(daemon=True)
        self.device, self.channel, self.tuner = device, channel, tuner
        self.timeout, self.deadline = timeout, deadline
        self.ready, self.halt = threading.Event(), threading.Event()
        self.guard = threading.RLock()
        self.sock = None
        self.error, self.code, self.bytes_received = '', '', 0
        self.timer = threading.Timer(max(0.001, deadline - time.monotonic()), self.expire)
        self.timer.daemon = True

    def start(self):
        self.timer.start()
        super().start()

    def attach(self, sock):
        with self.guard:
            self.sock = sock
            if self.halt.is_set():
                self.shutdown()

    def shutdown(self):
        if self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def stop(self):
        self.halt.set()
        with self.guard:
            self.shutdown()

    def expire(self):
        self.error = self.error or 'whole-attempt deadline exceeded'
        self.stop()

    def run(self):
        try:
            target = self.device.stream_target(self.channel, self.tuner)
            remaining = max(0.001, self.deadline - time.monotonic())
            with self.device.open(*target, timeout=min(self.timeout, remaining), on_socket=self.attach) as response:
                while not self.halt.is_set():
                    chunk = response.read1(65536)
                    if not chunk:
                        if not self.halt.is_set():
                            self.error = 'stream ended before dwell completed'
                        break
                    self.bytes_received += len(chunk)
                    self.ready.set()
        except Exception as exc:
            if not self.halt.is_set():
                self.error = text(exc) or type(exc).__name__
                self.code = getattr(exc, 'code', '')
        finally:
            self.ready.set()

    def close(self):
        self.stop()
        self.timer.cancel()
        self.join(self.timeout + 1)
        return not self.is_alive()


def measure(device, job, tuner, args, scanner):
    row = job.blank()
    row['tuner'] = tuner
    started = time.monotonic()
    deadline = started + (args.attempt_timeout or args.timeout + args.dwell + 5)
    stream = Stream(device, job.channel, tuner, args.timeout, deadline)
    samples = {label: [] for label, _ in METRICS}
    unlocked = []

    def sample():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        try:
            status = device.status(tuner, min(args.timeout, remaining))
        except (OSError, ValueError):
            return
        value = status.get('Virtual Channel', '')
        if value != job.number and not value.startswith(job.number + ' '):
            return
        for column, label in [('frequency', 'Frequency'), ('program', 'Program Number'),
                              ('modulation', 'Modulation Lock'), ('streaming_rate', 'Streaming Rate')]:
            if status.get(label, '').lower() not in ('', 'none'):
                row[column] = status[label]
        values = {}
        for label, _ in METRICS:
            match = re.search(r'-?\d+(?:\.\d+)?', status.get(label, ''))
            values[label] = float(match.group()) if match else None
        if values['Signal Quality'] is not None:
            for label, value in values.items():
                if value is not None:
                    samples[label].append(value)
        elif values['Signal Strength'] is not None:
            unlocked.append(values['Signal Strength'])

    scanner.register(stream)
    stream.start()
    try:
        while not stream.ready.wait(min(args.interval, 0.25)):
            if scanner.stopped.is_set():
                break
            sample()
        if stream.bytes_received and not stream.error and not scanner.stopped.is_set():
            for values in samples.values():
                values.clear()
            until = min(deadline, time.monotonic() + args.dwell)
            while not scanner.stopped.is_set() and not stream.error and stream.is_alive():
                sample()
                if time.monotonic() >= until:
                    break
                scanner.stopped.wait(min(args.interval, max(0, until - time.monotonic())))
            if not scanner.stopped.is_set() and not stream.error and time.monotonic() >= deadline:
                stream.error = 'whole-attempt deadline exceeded'
        if scanner.stopped.is_set():
            stream.error = stream.error or 'cancelled'
    finally:
        closed = stream.close()
        if closed:
            scanner.unregister(stream)
        else:
            stream.error = 'stream cleanup unconfirmed; scan stopped before tuner reuse'
            scanner.fatal = True
            scanner.cancel()
    if not samples['Signal Strength']:
        samples['Signal Strength'] = unlocked
    for label, column in METRICS:
        if samples[label]:
            row[column + '_pct'] = round(sum(samples[label]) / len(samples[label]), 1)
            row[column + '_min'] = min(samples[label])
    row['samples'] = len(samples['Signal Strength'])
    quality = row['signal_quality_pct']
    row['signal_status'] = 'unknown' if quality == '' else ('good' if quality >= 60 else 'weak')
    row.update(bytes_received=stream.bytes_received, error=stream.error, device_error=stream.code,
               duration_s=round(time.monotonic() - started, 3))
    row['transport_status'] = 'ok' if not stream.error and stream.bytes_received else 'failed'
    if row['transport_status'] == 'ok':
        row['status'] = 'ok' if quality != '' else 'ok (no signal reading)'
    elif stream.code in ('803', '804', '805'):
        row['transport_status'], row['status'] = 'busy', 'device/tuner busy'
    elif stream.code == '811' or (job.drm and stream.code == '807'):
        row['status'] = 'encrypted (DRM)' if stream.code == '811' else 'DRM flagged; stream failed'
    else:
        row['status'] = f'{row["signal_status"]} signal; stream failed'
    return row


class Scanner:
    def __init__(self, device, jobs, tuners, nextgen, args, output=None):
        self.device, self.jobs, self.tuners, self.nextgen = device, jobs, sorted(tuners), nextgen
        self.args, self.output = args, output
        self.stopped = threading.Event()
        self.lock, self.stream_lock = threading.RLock(), threading.RLock()
        self.streams, self.retired = set(), set()
        self.fatal = False

    def register(self, stream):
        with self.stream_lock:
            self.streams.add(stream)
            if self.stopped.is_set():
                stream.stop()

    def unregister(self, stream):
        with self.stream_lock:
            self.streams.discard(stream)

    def cancel(self):
        self.stopped.set()
        with self.stream_lock:
            for stream in self.streams:
                stream.stop()

    def available(self, candidates):
        summary = self.device.summary()
        return [index for index in candidates if index not in self.retired
                and summary.get(index, '').lower() == 'not in use']

    def save(self):
        if not self.output:
            return
        path = Path(self.output)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.' + path.name + '.',
                                             mode='w', newline='', encoding='utf-8', delete=False) as stream:
                temporary = Path(stream.name)
                writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
                writer.writeheader()
                writer.writerows(job.row for job in sorted(self.jobs, key=lambda j: channel_key(j.number)))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def attempt(self, job, tuner, phase):
        # Never tune a worker's assigned tuner if it has become busy since the
        # previous channel. A just-starting other client can still race this read.
        if tuner not in self.available([tuner]):
            return False
        job.attempts += 1
        try:
            row = measure(self.device, job, tuner, self.args, self)
        except Exception as exc:
            row = job.blank()
            row.update(status='scan error', transport_status='failed', error=text(exc))
        row.update(phase=phase, attempts=job.attempts,
                   first_error=job.row.get('first_error') or job.row.get('error') or row['error'])
        if row['transport_status'] == 'busy':
            self.retired.add(tuner)
        with self.lock:
            job.row = row
            self.save()
            log(f'[{phase}] {job.number} tuner {tuner}: {row["status"]}; attempt {job.attempts}')
        self.stopped.wait(0.5)  # device release settling, never a forced release
        return True

    def parallel(self, jobs):
        if not jobs:
            return
        work = queue.Queue()
        for job in jobs:
            work.put(job)
        tuners = self.available(self.tuners)[:self.args.workers or len(self.tuners)]
        log(f'ATSC 1.0 phase: {len(jobs)} channels, {len(tuners)} workers')

        def worker(tuner):
            try:
                while not self.stopped.is_set() and tuner in self.available([tuner]):
                    try:
                        job = work.get_nowait()
                    except queue.Empty:
                        break
                    if not self.attempt(job, tuner, 'atsc1'):
                        work.put(job)
                        break
            except (OSError, ValueError):
                self.retired.add(tuner)
        threads = [threading.Thread(target=worker, args=(tuner,)) for tuner in tuners]
        for thread in threads:
            thread.start()
        for thread in threads:
            while thread.is_alive():
                thread.join(0.1)

    def serial(self, jobs, phase):
        log(f'{phase} phase: {len(jobs)} channels, at most one stream')
        for job in jobs:
            if self.stopped.is_set():
                break
            candidates = sorted(self.nextgen) if job.nextgen else self.tuners
            free = self.available(candidates)
            if free:
                self.attempt(job, free[0], phase)
            elif job.attempts == 0:
                job.row.update(status='not scanned (no free capable tuner)', phase=phase)

    def retryable(self, job):
        row = job.row
        if row['transport_status'] == 'ok' or not job.attempts or job.drm or row['device_error'] == '811':
            return False
        limit = self.args.retry_attempts
        if row['signal_status'] != 'good':
            limit = min(limit, 1)
        return job.attempts <= limit

    def run(self):
        try:
            self.save()
            self.parallel([job for job in self.jobs if not job.nextgen])
            if not self.stopped.is_set():
                self.serial([job for job in self.jobs if job.nextgen], 'nextgen')
            for _ in range(self.args.retry_attempts):
                failed = [job for job in self.jobs if self.retryable(job)]
                if self.stopped.is_set() or not failed:
                    break
                self.serial(failed, 'retry')
        finally:
            if self.stopped.is_set():
                self.cancel()
            for job in self.jobs:
                if job.row['status'] == 'not scanned yet':
                    job.row['status'] = 'cancelled' if self.stopped.is_set() else 'not scanned (no free tuner)'
            with self.lock:
                self.save()
        return [job.row for job in sorted(self.jobs, key=lambda j: channel_key(j.number))]


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', help='HDHomeRun IP/hostname or HTTP(S) origin')
    parser.add_argument('-o', '--output', help='CSV path; updated atomically after each attempt (default stdout at end)')
    parser.add_argument('-w', '--workers', type=integer, help='maximum ATSC 1.0 workers (default all free tuners)')
    parser.add_argument('--dwell', type=seconds, default=3.0, help='seconds to measure after first bytes (default 3)')
    parser.add_argument('--interval', type=seconds, default=1.0, help='signal sample interval (default 1)')
    parser.add_argument('--timeout', type=seconds, default=15.0, help='per-socket/status timeout (default 15)')
    parser.add_argument('--attempt-timeout', type=seconds, help='whole attempt deadline (default timeout + dwell + 5)')
    parser.add_argument('--channels', help='comma-separated virtual channels')
    parser.add_argument('--favorites', action='store_true')
    parser.add_argument('--nextgen-tuners', type=indexes, help='override capable tuner IDs, e.g. 0,1 or none')
    parser.add_argument('--nextgen-channels', default='', help='explicit NextGen channel numbers when codec metadata is missing')
    parser.add_argument('--retry-attempts', type=int, default=5, help='maximum serial retries, weak/unknown signal at most one (default 5)')
    parser.add_argument('--no-retry-pass', action='store_true', help='disable the separate serial retry phase')
    args = parser.parse_args(argv)
    if args.retry_attempts < 0 or args.retry_attempts > 100:
        parser.error('--retry-attempts must be between 0 and 100')
    if args.no_retry_pass:
        args.retry_attempts = 0
    if args.attempt_timeout and args.attempt_timeout <= args.dwell:
        parser.error('--attempt-timeout must exceed --dwell')
    return args


def main(argv=None):
    args = arguments(argv)
    device = Device(args.host, args.timeout)
    info, lineup, summary = device.discover(), device.lineup(), device.summary()
    if args.channels:
        wanted = {value.strip() for value in args.channels.split(',')}
        if wanted - {str(row['GuideNumber']) for row in lineup}:
            raise ValueError('requested channel is absent from the lineup')
        lineup = [row for row in lineup if str(row['GuideNumber']) in wanted]
    if args.favorites:
        lineup = [row for row in lineup if row.get('Favorite') or 'favorite' in str(row.get('Tags', '')).split(',')]
    if not lineup:
        raise ValueError('no channels to scan')
    nextgen = args.nextgen_tuners if args.nextgen_tuners is not None else KNOWN_NEXTGEN.get(str(info.get('ModelNumber')), set())
    if nextgen - set(summary):
        raise ValueError('NextGen tuner override/model metadata lists a nonexistent tuner')
    jobs = [Job(row, args.nextgen_channels.split(',')) for row in lineup]
    if any(job.nextgen for job in jobs) and not nextgen:
        log('NextGen capability unknown/disabled: use --nextgen-tuners for an unlisted model; those channels will be unscanned.')
    log('For best results, stop existing streams/recordings and avoid imminent recordings; reduce --workers if streams must remain.')
    log(f'{text(info.get("FriendlyName") or "HDHomeRun")}: {len(jobs)} channels; {len(summary)} tuners')
    scanner = Scanner(device, jobs, summary, nextgen, args, args.output)
    previous = {}
    def cancel(signum, frame):
        scanner.cancel()
    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            previous[signum] = signal.signal(signum, cancel)
        rows = scanner.run()
        if not args.output:
            writer = csv.DictWriter(sys.stdout, fieldnames=CSV_FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        ok = sum(row['transport_status'] == 'ok' for row in rows)
        log(f'Finished: {ok}/{len(rows)} successful; report ' + (str(args.output) if args.output else 'stdout'))
        return 3 if scanner.fatal else 130 if scanner.stopped.is_set() else 0 if ok == len(rows) else 2
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as exc:
        log(f'Scan failed: {exc}')
        sys.exit(1)
