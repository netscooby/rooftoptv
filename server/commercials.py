"""Optional, single-worker commercial metadata queue for the playback marker API.

The supervisor budgets CPU for its own isolated process group (including decoder
children). No privileged helper, system service restart or user-supplied command.
"""
import bisect
import ctypes
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

_spec = importlib.util.spec_from_file_location('rooftoptv_commercial_detector', Path(__file__).with_name('commercial_detector.py'))
detector = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(detector)
ID = re.compile(r'[A-Za-z0-9_-]{1,96}\Z')
SPEEDS = {'quiet': .5, 'normal': 1., 'fast': 2.}
MAX_PENDING, MAX_HISTORY, MAX_ATTEMPTS = 50, 100, 2
INI = ('output_edl=1\nedl_skip_field=3\nverbose=10\noutput_framearray=1\n'
       'delete_logo_file=0\ndelete_show_after_last_commercial=0\n'
       'delete_show_before_first_commercial=0\ndelete_show_before_or_after_current=0\n'
       'delete_block_after_commercial=0\nremove_before=0\nremove_after=0\npadding=0\n'
       'detect_method=123\nmin_show_segment_length=120\nmax_commercial_size=120\n'
       'shrink_logo=5\nbefore_logo=0\nafter_logo=0\nlogo_threshold=0.8\n'
       'logo_fraction=0.4\nconnect_blocks_with_logo=1\npunish_no_logo=1\n')


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.commercial-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as handle:
            os.chmod(tmp, 0o600)
            json.dump(value, handle, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path):
    with open(path) as handle:
        return json.load(handle)


def playlist(directory):
    """Accept finalized local media only, never nested/network/key playlists."""
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Recording folder is unavailable')
    source = root/'index.m3u8'
    if source.is_symlink() or not source.is_file() or source.stat().st_size > 4*1024*1024:
        raise ValueError('Recording playlist is unavailable')
    text = source.read_text()
    if '#EXT-X-ENDLIST' not in text:
        raise ValueError('Recording is not finalized')
    segments, snapshots, pos, duration = [], {}, 0., None
    snapshots['index.m3u8'] = [source.stat().st_size, source.stat().st_mtime_ns]
    for line in text.splitlines():
        if line.startswith(('#EXT-X-KEY', '#EXT-X-MAP', '#EXT-X-STREAM-INF', '#EXT-X-BYTERANGE', '#EXT-X-DISCONTINUITY')):
            raise ValueError('Unsupported recording playlist structure')
        if line.startswith('#EXTINF:'):
            duration = float(line.split(':', 1)[1].split(',')[0])
            if not math.isfinite(duration) or not 0 < duration <= 60:
                raise ValueError('Invalid recording segment duration')
        elif line and not line.startswith('#'):
            if duration is None or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.ts', line):
                raise ValueError('Recording playlist must reference local TS segments')
            item = root/line
            if item.is_symlink() or not item.is_file():
                raise ValueError('Recording segment is missing or unsafe')
            info = item.stat()
            snapshots[line] = [info.st_size, info.st_mtime_ns]
            segments.append((pos, duration, str(item.resolve())))
            pos += duration
            duration = None
    if not segments or not 10 <= pos <= 24*3600:
        raise ValueError('Recording must contain 10 seconds to 24 hours of completed media')
    signature = hashlib.sha256(json.dumps([str(root.resolve()), text, snapshots], sort_keys=True).encode()).hexdigest()
    return segments, pos, signature


def adjusted(blocks, duration, start=0, end=0):
    if not all(math.isfinite(v) for v in (duration, start, end)):
        raise ValueError('Marker adjustments must be finite')
    output = []
    for block in blocks:
        if not all(math.isfinite(block[k]) for k in ('start', 'end')) or not 0 <= block['start'] < block['end'] <= duration:
            raise ValueError('Invalid recommended marker')
        a, z = max(0, block['start']+start), min(duration, block['end']+end)
        if a >= z:
            continue
        if output and a <= output[-1]['end']:
            output[-1]['end'] = round(max(z, output[-1]['end']), 3)
        else:
            output.append(dict(start=round(a, 3), end=round(z, 3)))
    return output


def sample_frame(segments, t):
    origins = [s[0] for s in segments]
    origin, length, filename = segments[max(0, bisect.bisect_right(origins, t)-1)]
    cmd = [shutil.which('ffmpeg') or '/usr/bin/ffmpeg', '-hide_banner', '-loglevel', 'error', '-threads', '1',
           '-protocol_whitelist', 'file', '-i', filename, '-ss', str(min(t-origin, length-.1)), '-an',
           '-filter_threads', '1', '-vf', 'scale=320:180,format=gray', '-frames:v', '1', '-f', 'rawvideo', 'pipe:1']
    result = subprocess.run(cmd, capture_output=True, check=True)
    if len(result.stdout) != 320*180:
        raise ValueError('Could not obtain a complete logo sample')
    return result.stdout


def available():
    if not sys.platform.startswith('linux') or not all(shutil.which(name) for name in ('comskip', 'ffmpeg')):
        return False
    try:
        group_resources(os.getpgrp())
        return True
    except (OSError, ValueError, RuntimeError):
        return False


def group_resources(pgid):
    # Own + waited-for child time avoids losing accounting when a child exits.
    # Enumerate the process group directly: some Linux environments omit the
    # task/children interface even though per-process stat accounting works.
    # Comskip and its descendants inherit the worker's isolated group and UID.
    total, resident_pages = 0, 0
    found = False
    for item in Path('/proc').iterdir():
        if not item.name.isdecimal():
            continue
        try:
            if item.stat().st_uid != os.geteuid():
                continue
            fields = (item/'stat').read_text().rsplit(') ', 1)[1].split()
            if int(fields[2]) == pgid:
                found = True
                total += sum(int(fields[i]) for i in (11, 12, 13, 14))
                resident_pages += int(fields[21])
        except (FileNotFoundError, ProcessLookupError):
            # A process may disappear between enumeration and the stat read.
            continue
        except (OSError, ValueError, IndexError) as error:
            # Incomplete accounting must stop analysis, never silently remove
            # active decoder CPU/RSS from the advertised resource budget.
            raise RuntimeError('Commercial process-group accounting is unavailable') from error
    if not found:
        raise RuntimeError('Commercial process group is not visible for accounting')
    return total/os.sysconf('SC_CLK_TCK'), resident_pages*os.sysconf('SC_PAGE_SIZE')


def exited(proc):
    # Keep the group leader unreaped until all descendants are stopped. Its PID
    # cannot be reused for another process group while we clean up this one.
    return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None


def group_signal(proc, sig):
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass


def stop_group(proc):
    group_signal(proc, signal.SIGCONT)
    group_signal(proc, signal.SIGTERM)
    deadline = time.monotonic()+2
    while time.monotonic() < deadline and not exited(proc):
        time.sleep(.05)
    group_signal(proc, signal.SIGCONT)
    group_signal(proc, signal.SIGKILL)
    proc.wait(timeout=3)


class Queue:
    def __init__(self, settings, catalog, busy):
        self.settings, self.catalog, self.busy = settings, catalog, busy
        self.root = Path(settings()['state_file']).parent/'commercials'
        self.guard = threading.RLock()
        self.wake, self.halt = threading.Event(), threading.Event()
        self.jobs, self.current, self.thread = {}, None, None
        self.problem = ''
        try:
            if (self.root/'queue.json').exists():
                if (self.root/'queue.json').stat().st_size > 1024*1024:
                    raise ValueError('Queue state is too large')
                saved = read_json(self.root/'queue.json')
                if saved.get('schema_version') != 1 or not isinstance(saved.get('jobs'), dict):
                    raise ValueError('Unsupported queue state')
                self.jobs = saved['jobs']
                if len(self.jobs) > MAX_PENDING+MAX_HISTORY:
                    raise ValueError('Saved job history exceeds its limit')
                for rid, job in self.jobs.items():
                    if not ID.fullmatch(rid) or job['state'] not in ('queued', 'running', 'paused', 'ready', 'failed', 'cancelled'):
                        raise ValueError('Invalid queue entry')
                    if (job.get('id') != rid or not re.fullmatch('[0-9a-f]{32}', job.get('token', ''))
                            or not re.fullmatch('[0-9a-f]{64}', job.get('source', ''))
                            or type(job.get('attempts')) is not int or not 0 <= job['attempts'] <= MAX_ATTEMPTS):
                        raise ValueError('Invalid queue ownership metadata')
                    if job['state'] in ('running', 'paused'):
                        job['state'] = 'queued' if job.get('attempts', 0) < MAX_ATTEMPTS else 'failed'
                        job['note'] = 'Interrupted analysis; retry pending' if job['state'] == 'queued' else 'Analysis interrupted twice; reanalyze to retry'
                if sum(j['state'] == 'queued' for j in self.jobs.values()) > MAX_PENDING:
                    raise ValueError('Saved queue exceeds its limit')
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.problem = 'Commercial queue could not be loaded: %s. Preserve queue.json before repairing it.' % error
            self.jobs = {}

    def save(self):
        if self.problem:
            return  # Preserve corrupt state for recovery; never overwrite it on deletion.
        terminal = sorted((j for j in self.jobs.values() if j['state'] not in ('queued', 'running', 'paused')), key=lambda j: j.get('updated', 0))
        for job in terminal[:-MAX_HISTORY]:
            self.jobs.pop(job['id'], None)
        atomic(self.root/'queue.json', dict(schema_version=1, jobs=self.jobs))

    def start(self):
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self.cleanup_scratch()
        except OSError as error:
            self.problem = 'Commercial scratch storage is unavailable: %s' % error
        self.thread = threading.Thread(target=self.run, name='commercial-queue', daemon=True)
        self.thread.start()

    def cleanup_scratch(self):
        # Scratch is disposable; take the same lease as the child before cleaning
        # interrupted attempts. Never touch a live worker's directory.
        if sys.platform.startswith('linux') and (self.root/'work').is_dir():
            import fcntl
            with open(self.root/'worker.lock', 'a') as lease:
                try:
                    fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    for item in (self.root/'work').iterdir():
                        if re.fullmatch('[0-9a-f]{32}', item.name) and not item.is_symlink() and item.resolve().parent == (self.root/'work').resolve():
                            shutil.rmtree(item, ignore_errors=True)
                except BlockingIOError:
                    pass

    def enqueue(self, rid, force=False):
        if not ID.fullmatch(rid):
            raise ValueError('Invalid recording ID')
        item = self.catalog().get(rid)
        if not item or item['status'] != 'done':
            raise ValueError('Choose a completed recording')
        if not self.settings().get('commercial_enabled', False):
            raise ValueError('Enable commercial analysis before adding jobs')
        if not available():
            raise ValueError('Commercial analysis requires Linux, Comskip, FFmpeg and readable process-group accounting. Check dependencies and process-accounting access.')
        _, _, source = playlist(item['directory'])
        with self.guard:
            if self.problem:
                raise ValueError(self.problem)
            prior = self.jobs.get(rid)
            if prior and prior['state'] in ('queued', 'running', 'paused'):
                return dict(prior)
            if not force and self.result(rid, source) is not None:
                return dict(id=rid, state='ready', note='Existing analysis retained; use Reanalyze to replace it')
            if sum(j['state'] in ('queued', 'running', 'paused') for j in self.jobs.values()) >= MAX_PENDING:
                raise ValueError('Commercial queue is full (50 jobs); try again after it drains')
            mode = self.settings().get('commercial_mode', 'comskip')
            detector.profile(mode)
            job = dict(id=rid, source=source, mode=mode, token=uuid.uuid4().hex, state='queued', attempts=0,
                       queued=time.time(), updated=time.time(), progress=0, note='Waiting for analysis')
            self.jobs[rid] = job
            try:
                self.save()
            except OSError:
                if prior is None:
                    self.jobs.pop(rid, None)
                else:
                    self.jobs[rid] = prior
                raise
            self.wake.set()
            return dict(job)

    def cancel(self, rid):
        with self.guard:
            job = self.jobs.get(rid)
            if job and job['state'] in ('queued', 'running', 'paused'):
                job.update(state='cancelled', updated=time.time(), note='Canceled; any previous markers retained')
                self.save()
            self.wake.set()

    def forget(self, rid):
        self.cancel(rid)
        with self.guard:
            self.jobs.pop(rid, None)
            self.save()
            try:
                (self.root/(rid+'.json')).unlink()
            except FileNotFoundError:
                pass

    def result(self, rid, source=None):
        try:
            result = read_json(self.root/(rid+'.json'))
            if result.get('schema_version') != 1 or (source and result.get('source') != source):
                return None
            settings = self.settings()
            result['markers'] = adjusted(result['recommended_markers'], result['duration_seconds'],
                                          settings.get('commercial_start_offset', 0), settings.get('commercial_end_offset', 0))
            result['offsets'] = dict(start=settings.get('commercial_start_offset', 0), end=settings.get('commercial_end_offset', 0))
            return result
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def view(self):
        settings = self.settings()
        with self.guard:
            jobs = [dict(j) for j in self.jobs.values()]
        jobs.sort(key=lambda j: j.get('queued', 0), reverse=True)
        return dict(enabled=bool(settings.get('commercial_enabled', False)), available=available(),
                    detector=detector.profile(settings.get('commercial_mode', 'comskip'))[0],
                    mode=settings.get('commercial_mode', 'comskip'), speed=settings.get('commercial_speed', 'quiet'),
                    cpu_limit_cores=SPEEDS.get(settings.get('commercial_speed'), .5),
                    activity=settings.get('commercial_activity', 'continue'), problem=self.problem,
                    queue_limit=MAX_PENDING, jobs=jobs, playback_integration=True)

    def close(self, timeout=5):
        self.halt.set()
        self.wake.set()
        if self.thread:
            self.thread.join(timeout)
        return not self.thread or not self.thread.is_alive()

    def run(self):
        while not self.halt.is_set():
            job = None
            try:
                settings = self.settings()
                if not self.problem and settings.get('commercial_enabled') and not (settings.get('commercial_activity') == 'pause' and self.busy()):
                    with self.guard:
                        pending = [j for j in self.jobs.values() if j['state'] == 'queued' and j.get('retry_after', 0) <= time.time()]
                        job = min(pending, key=lambda j: j['queued']) if pending else None
                    if job and self.lease_available():
                        self.execute(job)
            except Exception as error:
                print('Commercial worker error: %s' % error, flush=True)
                with self.guard:
                    try:
                        if not self.root.is_dir():
                            raise OSError('Commercial queue storage is unavailable')
                        if job is not None and self.jobs.get(job['id']) is job and job['state'] in ('queued', 'running', 'paused'):
                            job.update(state='failed', updated=time.time(), note=str(error)[:400])
                            self.save()
                    except (OSError, ValueError, TypeError, KeyError) as storage_error:
                        self.problem = 'Commercial queue could not be saved: %s' % storage_error
                        print(self.problem, flush=True)
            self.wake.wait(1)
            self.wake.clear()

    def lease_available(self):
        path = self.root/'worker.lock'
        if not path.exists():
            return True
        import fcntl
        with open(path, 'r+') as lease:
            try:
                fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                return False

    def execute(self, job):
        rid, work, proc = job['id'], self.root/'work'/uuid.uuid4().hex, None
        try:
            item = self.catalog().get(rid)
            if not item or item['status'] != 'done' or playlist(item['directory'])[2] != job['source']:
                raise ValueError('Recording changed or is no longer available')
            work.mkdir(parents=True, exist_ok=True)
            with self.guard:
                if job['state'] != 'queued' or self.halt.is_set():
                    return
                job.update(state='running', attempts=job['attempts']+1, updated=time.time(), progress=0, note='Starting')
                self.save()
            atomic(work/'job.json', dict(directory=item['directory'], source=job['source'], work=str(work),
                                        mode=job.get('mode', 'conservative')))
            with open(work/'worker.log', 'wb') as output:
                proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--job', str(work/'job.json')],
                                        stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
                self.current = proc
                self.control(proc, job, work)
            if proc.returncode != 0:
                message = 'Analysis failed'
                if (work/'error.json').exists():
                    message = str(read_json(work/'error.json').get('error', message))[:400]
                raise RuntimeError(message)
            result = read_json(work/'result.json')
            item = self.catalog().get(rid)
            if not item or item['status'] != 'done' or playlist(item['directory'])[2] != job['source']:
                raise ValueError('Recording changed during analysis; markers were not published')
            for block in result['recommended_markers']:
                if not 0 <= block['start'] < block['end'] <= result['duration_seconds']:
                    raise ValueError('Invalid analysis output')
            with self.guard:
                if job['state'] == 'cancelled' or self.halt.is_set():
                    return
                result.update(recording_id=rid, job_token=job['token'])
                atomic(self.root/(rid+'.json'), result)
                job.update(state='ready', progress=100, updated=time.time(), note='Analysis complete',
                           marker_count=len(result['recommended_markers']))
                self.save()
        except Exception as error:
            with self.guard:
                if job['state'] != 'cancelled':
                    # Keep one bounded diagnostic after disposable scratch is removed.
                    tail = ''
                    try:
                        with open(work/'decode.log', 'rb') as log:
                            log.seek(max(0, os.fstat(log.fileno()).st_size-8192))
                            tail = log.read().decode('utf-8', 'replace')
                        atomic(self.root/'last-failure.json', dict(id=rid, time=time.time(), error=str(error)[:400], decoder_tail=tail))
                    except OSError:
                        pass
                    retry = not isinstance(error, ValueError) and job['attempts'] < MAX_ATTEMPTS
                    job.update(state='queued' if retry else 'failed', updated=time.time(),
                               retry_after=time.time()+60, note=str(error)[:400])
                    self.save()
                    print('commercial analysis %s attempt %s: %s' % (rid, job['attempts'], job['note']), flush=True)
        finally:
            if proc is not None and proc.returncode is None:
                stop_group(proc)
            self.current = None
            # Only our random-token scratch folder; result sidecars are elsewhere.
            if work.parent == self.root/'work' and re.fullmatch('[0-9a-f]{32}', work.name):
                shutil.rmtree(work, ignore_errors=True)
            with self.guard:
                if self.halt.is_set() and job['state'] in ('running', 'paused'):
                    job.update(state='queued', updated=time.time(), note='Interrupted by shutdown')
                    self.save()

    def control(self, proc, job, work):
        last, previous_cpu, balance, stopped = time.monotonic(), 0., 0., False
        started = last
        active, persisted, inspected, progress = 0., 0., 0., {}
        while not exited(proc):
            now = time.monotonic()
            settings = self.settings()
            paused = settings.get('commercial_activity') == 'pause' and self.busy()
            if self.halt.is_set() or job['state'] == 'cancelled':
                stop_group(proc)
                return
            consumed, resident = group_resources(proc.pid)
            if resident > 1536*1024**2:
                group_signal(proc, signal.SIGSTOP)
                raise RuntimeError('Commercial analysis exceeded its 1536 MiB resident-memory budget')
            cpu = max(previous_cpu, consumed)
            cores = min(SPEEDS.get(settings.get('commercial_speed'), .5), len(os.sched_getaffinity(0)))
            balance = min(.05, balance+cores*(now-last)-(cpu-previous_cpu))
            if not paused:
                active += now-last
            else:
                balance = min(0, balance)
            want_stop = paused or balance < 0
            # Do not freeze the interpreter until its parent-death guard exists.
            # Otherwise a parent crash during startup could strand a stopped child.
            ready = (work/'worker.ready').exists()
            if not ready and now-started > 5:
                raise RuntimeError('Commercial worker did not initialize its ownership guard')
            want_stop = want_stop and ready
            if want_stop != stopped:
                group_signal(proc, signal.SIGSTOP if want_stop else signal.SIGCONT)
                stopped = want_stop
            if now-inspected >= 2:
                inspected = now
                if shutil.disk_usage(work).free < 128*1024*1024 or sum(p.stat().st_size for p in work.iterdir() if p.is_file()) > 2*1024**3:
                    group_signal(proc, signal.SIGSTOP)
                    raise RuntimeError('Commercial analysis scratch space limit reached')
            if active > 12*3600:
                raise RuntimeError('Commercial analysis exceeded its active-time limit')
            if now-persisted >= 2:
                try:
                    progress = read_json(work/'progress.json')
                except (OSError, ValueError):
                    pass
                with self.guard:
                    if job['state'] != 'cancelled':
                        job.update(state='paused' if paused else 'running', updated=time.time(),
                                   progress=progress.get('percent', 0), note='Paused while streaming or recording' if paused else progress.get('stage', 'Analyzing'))
                        self.save()
                persisted = now
            last, previous_cpu = now, cpu
            self.wake.wait(.05)
            self.wake.clear()
        # Reap only after stopping any remaining owned descendants.
        group_signal(proc, signal.SIGCONT)
        group_signal(proc, signal.SIGKILL)
        proc.wait()


def analyze_features(features, transitions, native, duration, mode, sample, progress):
    """Keep direct Comskip free of custom logo learning and boundary refinement."""
    _, parameters = detector.profile(mode)
    if mode == 'comskip':
        progress('Reading Comskip commercial markers', 95)
        return detector.direct(native, duration), dict(reliable=False, anchors=0,
                    verified=False, rejected_islands=0, protected_cards=0)
    progress('Learning and verifying recording logo', 85)
    logo = detector.verify_logo(features, sample, protect_short=True)
    progress('Refining commercial boundaries', 95)
    result = detector.detect(features, transitions, native, duration, parameters)
    return result, dict(reliable=result['automatic_logo_reliable'], anchors=result['anchor_count'],
                       verified=bool(logo['model'] and logo['model']['reliable_for_rejection']),
                       rejected_islands=sum(r['automatic_reject'] for r in logo['islands']),
                       protected_cards=len(features.get('program_logo_spans', [])))


def worker(spec):
    mode = spec.get('mode', 'conservative')
    version, parameters = detector.profile(mode)
    import resource
    import fcntl
    os.nice(19)
    # Comskip preallocates large sparse buffers; virtual size is much larger
    # than resident memory. The parent separately budgets the whole group's RSS.
    resource.setrlimit(resource.RLIMIT_AS, (4*1024**3, 4*1024**3))
    parent = os.getppid()
    # Resume on parent death even if budget-paused, then the watchdog kills the
    # entire group. systemd's default control-group cleanup is an additional guard.
    if ctypes.CDLL(None).prctl(1, signal.SIGCONT, 0, 0, 0) != 0:
        raise RuntimeError('Could not install analysis parent-death guard')
    def orphan_guard():
        while True:
            if os.getppid() != parent or parent == 1:
                os.killpg(os.getpgrp(), signal.SIGCONT)
                os.killpg(os.getpgrp(), signal.SIGKILL)
            time.sleep(.25)
    threading.Thread(target=orphan_guard, daemon=True).start()
    work = Path(spec['work'])
    lease = open(work.parent.parent/'worker.lock', 'a')
    fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    atomic(work/'worker.ready', dict(pid=os.getpid()))
    if shutil.which('ionice'):
        subprocess.run(['ionice', '-c', '3', '-p', str(os.getpid())], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    segments, duration, source = playlist(spec['directory'])
    if source != spec['source']:
        raise ValueError('Recording changed before analysis')
    def progress(stage, percent):
        atomic(work/'progress.json', dict(stage=stage, percent=percent))
    private = '#EXTM3U\n#EXT-X-TARGETDURATION:60\n'+''.join('#EXTINF:%s,\n%s\n' % (d, p) for _, d, p in segments)+'#EXT-X-ENDLIST\n'
    (work/'input.m3u8').write_text(private)
    (work/'detector.ini').write_text(INI)
    progress('Decoding recording features', 1)
    command = [shutil.which('comskip') or '/usr/bin/comskip', '--threads=2', '--ini='+str(work/'detector.ini'), '--output='+str(work), str(work/'input.m3u8')]
    with open(work/'decode.log', 'wb') as log:
        proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        decode_percent = 0
        while proc.poll() is None:
            time.sleep(1)
            with open(work/'decode.log', 'rb') as tail:
                tail.seek(max(0, os.fstat(tail.fileno()).st_size-4096))
                matches = re.findall(rb'fps\),\s*(\d{1,3})%', tail.read())
            if matches:
                decode_percent = max(decode_percent, min(100, int(matches[-1])))
            progress('Decoding recording features', max(1, min(84, decode_percent*.84)))
        empty_result = False
        if proc.returncode != 0:
            # Comskip reports a successful complete decode with no native ads as
            # exit 1. Accept only its explicit completion message; still validate
            # feature coverage and block diagnostics before publishing anything.
            with open(work/'decode.log', 'rb') as tail:
                tail.seek(max(0, os.fstat(tail.fileno()).st_size-8192))
                finished = tail.read()
            empty_result = proc.returncode == 1 and b'Frames Processed' in finished and b'Commercials were not found.' in finished
            if not empty_result:
                raise RuntimeError('Comskip feature decode failed (exit %s)' % proc.returncode)
    features, transitions = detector.read_features(work/'input.csv', duration, boundary=True)
    native = detector.read_native(work/'input.log', work/'input.edl', allow_empty=empty_result)
    result, logo = analyze_features(features, transitions, native, duration, mode,
                                    lambda t: sample_frame(segments, t), progress)
    if playlist(spec['directory'])[2] != source:
        raise ValueError('Recording changed during analysis')
    atomic(work/'result.json', dict(schema_version=1, detector=version,
           detector_code_sha256=hashlib.sha256(Path(detector.__file__).read_bytes()).hexdigest(),
           comskip_ini_sha256=hashlib.sha256(INI.encode()).hexdigest(),
           native_exit_code=proc.returncode,
           parameters=parameters, source=source, duration_seconds=duration,
           generated=time.time(), mode=mode, recommended_markers=result['ranges'],
           logo=logo,
           playback_integration=False))
    progress('Analysis complete', 100)


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--job':
        raise SystemExit('Usage: commercials.py --job PRIVATE_JOB_JSON')
    job_spec = read_json(sys.argv[2])
    try:
        worker(job_spec)
    except Exception as error:
        atomic(Path(job_spec['work'])/'error.json', dict(error=str(error)[:400]))
        raise SystemExit(1)
