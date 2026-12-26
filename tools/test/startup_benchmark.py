"""Opt-in Linux ATSC 1.0 benchmark; never edits/restarts the installed service.

Uses installed command builders and tuner transport, one capture at a time.
Output contains private host/channel evidence: keep it outside release payloads.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import random
import re
import signal
import subprocess
import threading
import time
import urllib.request


OPTIONS = {
    'baseline': [],
    'format': ['-f', 'mpegts'],
    'analysis2m': ['-analyzeduration', '2000000', '-probesize', '2000000'],
    'analysis1m': ['-analyzeduration', '1000000', '-probesize', '1000000'],
    'analysis_only2m': ['-analyzeduration', '2000000'],
    'probe_only2m': ['-probesize', '2000000'],
}
MEDIA_KEYS = ('codec_type', 'codec_name', 'profile', 'width', 'height', 'pix_fmt',
              'field_order', 'r_frame_rate', 'avg_frame_rate', 'sample_rate',
              'channels', 'channel_layout', 'closed_captions', 'start_time', 'duration',
              'level', 'sample_aspect_ratio', 'display_aspect_ratio', 'color_range',
              'color_space', 'color_transfer', 'color_primaries', 'chroma_location',
              'bits_per_raw_sample', 'has_b_frames')


def write_json(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value, indent=2))
    tmp.replace(path)


def status():
    with urllib.request.urlopen('http://127.0.0.1:8108/api/status', timeout=5) as r:
        return json.load(r)


def require_idle():
    s = status()
    if s.get('sessions') or s.get('playbacks') or s.get('recordings') or s.get('tuners', {}).get('used'):
        raise RuntimeError('Stopped: production playback/capture became active')
    if any(x.get('start', 0) < time.time() + 180 for x in s.get('upcoming', [])):
        raise RuntimeError('Stopped: scheduled recording is near')
    return s


def probe(path, frames=False):
    cmd = ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json']
    if frames:
        cmd += ['-read_intervals', '%+2', '-show_frames', '-show_entries',
                'frame=media_type,key_frame,best_effort_timestamp_time,side_data_list:stream:format']
    p = subprocess.run(cmd + [str(path)], capture_output=True, timeout=30)
    obj = json.loads(p.stdout or '{}')
    return {'returncode': p.returncode, 'stderr': p.stderr.decode(errors='replace'),
            'streams': [{k: s[k] for k in MEDIA_KEYS if k in s} for s in obj.get('streams', [])],
            'format': obj.get('format'), 'frames': obj.get('frames', []) if frames else None}


def stop_process(p):
    if p is not None and p.poll() is None:
        p.send_signal(signal.SIGINT)
        try:
            p.wait(timeout=12)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=5)


def progress_frames(path):
    try:
        values = re.findall(r'^frame=(\d+)', path.read_text(), re.M)
        return int(values[-1]) if values else 0
    except OSError:
        return 0


def build_command(runtime, source, directory, option, adaptive):
    if adaptive:
        command = runtime.build_adaptive_ffmpeg(source, str(directory), runtime.cfg['captions'], 'live', False)
    else:
        command = runtime.build_ffmpeg(source, str(directory))
    i = command.index('-i')
    command[i:i] = OPTIONS[option]
    command[command.index('-loglevel') + 1] = 'info'
    command[command.index('-i') + 1] = 'pipe:0'
    i = command.index('-i')
    command[i:i] = ['-protocol_whitelist', 'pipe', '-format_whitelist', 'mpegts']
    command[1:1] = ['-stats_period', '0.1', '-progress', str(directory / 'encode-progress.txt')]
    return command


def analyze(directory, record):
    record['variants'] = {}
    for name in ('.', 'medium', 'low'):
        root = directory / name
        playlist = root / 'index.m3u8'
        if not playlist.exists():
            continue
        text = playlist.read_text()
        files = [root / line for line in text.splitlines() if line and not line.startswith('#')]
        durations = [float(x) for x in re.findall(r'#EXTINF:([\d.]+)', text)]
        full = files[:-1]  # graceful shutdown can publish a short final segment
        concat = root / 'closed.ts'
        with concat.open('wb') as out:
            for file in full:
                with file.open('rb') as src:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
        detail = {'segments': len(files), 'durations': durations,
                  'fullSegmentBytes': sum(x.stat().st_size for x in full),
                  'probe': probe(full[0], frames=True) if full else None}
        if full:
            # Decode every completed segment, not just metadata. No re-encoding.
            p = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(concat),
                                '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'],
                               capture_output=True, timeout=90)
            detail['decodeReturncode'] = p.returncode
            detail['decodeErrors'] = p.stderr.decode(errors='replace')[:12000]
            p = subprocess.run(['ffprobe', '-v', 'error', '-show_packets', '-show_entries',
                                'packet=stream_index,pts_time,dts_time,duration_time,flags',
                                '-of', 'json', str(concat)], capture_output=True, timeout=30)
            packets = json.loads(p.stdout or '{}').get('packets', [])
            clocks = {}
            for packet in packets:
                si = str(packet['stream_index'])
                c = clocks.setdefault(si, {'packets': 0, 'nonmonotonicDTS': 0,
                                          'maxDTSGap': 0, 'firstPTS': None, 'lastPTS': None})
                c['packets'] += 1
                if 'pts_time' in packet:
                    pts = float(packet['pts_time'])
                    if c['firstPTS'] is None:
                        c['firstPTS'] = pts
                    c['lastPTS'] = max(pts, c['lastPTS'] or pts)
                if 'dts_time' in packet:
                    dts = float(packet['dts_time'])
                    if 'lastDTS' in c:
                        c['nonmonotonicDTS'] += dts <= c['lastDTS']
                        c['maxDTSGap'] = max(c['maxDTSGap'], dts - c['lastDTS'])
                    c['lastDTS'] = dts
            detail['packetClocks'] = clocks
        record['variants'][name] = detail
    log = (directory / 'ffmpeg.log').read_text(errors='replace')
    record['logBytes'] = len(log)
    record['logTail'] = log[-12000:]
    record['warningCounts'] = {word: len(re.findall(word, log, re.I)) for word in
                               ['error', 'corrupt', 'non.monoton', 'buffer', 'codec parameters', 'caption']}
    return record


def run_case(runtime, guide, source, directory, option, seconds, adaptive, sample=None, replay=None):
    require_idle()
    directory.mkdir()
    command = build_command(runtime, source, directory, option, adaptive)
    (directory / 'command.json').write_text(json.dumps(command, indent=2))
    start = time.monotonic()
    record = {'channel': guide, 'option': option, 'directory': str(directory),
              'secondsRequested': seconds, 'adaptive': adaptive, 'replay': str(replay) if replay else None,
              'events': {}, 'publications': {}, 'sourceBytes': 0, 'relayError': None}
    events = record['events']
    def event(name):
        events.setdefault(name, time.monotonic() - start)
    stop = threading.Event()
    child = [None]
    response = [None]
    log = (directory / 'ffmpeg.log').open('w')
    sample_file = sample.open('wb') if sample else None

    def relay():
        try:
            if replay:
                response[0] = replay.open('rb')
            else:
                response[0] = runtime.media_security.open_source(source, runtime.cfg['tuner_host'], timeout=10)
            event('httpHeaders' if not replay else 'fileOpen')
            if stop.is_set():
                return
            p = subprocess.Popen(command, stdin=subprocess.PIPE, bufsize=0, stdout=log, stderr=log)
            child[0] = p
            event('encoderSpawned')
            while not stop.is_set() and p.poll() is None:
                chunk = response[0].read(64 * 1024) if replay else response[0].read1(64 * 1024)
                if not chunk:
                    break
                event('firstSourceBytes')
                record['sourceBytes'] += len(chunk)
                if sample_file:
                    sample_file.write(chunk)
                pending = memoryview(chunk)
                while pending and not stop.is_set():
                    n = p.stdin.write(pending)
                    if not n:
                        raise BrokenPipeError('encoder closed input')
                    pending = pending[n:]
            if not p.stdin.closed:
                p.stdin.close()
        except Exception as exc:
            if not stop.is_set():
                record['relayError'] = type(exc).__name__ + ': ' + str(exc)
        finally:
            if response[0]:
                response[0].close()
            if sample_file:
                sample_file.close()

    thread = threading.Thread(target=relay, daemon=True)
    thread.start()
    peak_rss = 0
    cpu_ticks = 0
    next_guard = 0
    try:
        while time.monotonic() - start < seconds:
            elapsed = time.monotonic() - start
            if elapsed >= next_guard:
                require_idle()
                next_guard = elapsed + 2
            for variant in ('.', 'medium', 'low') if adaptive else ('.',):
                playlist = directory / variant / 'index.m3u8'
                if playlist.exists():
                    event('firstPlaylist:' + variant)
                    published = record['publications'].setdefault(variant, {})
                    for line in playlist.read_text().splitlines():
                        if line and not line.startswith('#'):
                            published.setdefault(line, elapsed)
            if progress_frames(directory / 'encode-progress.txt') > 0:
                event('firstEncodeProgress')
            diagnostic = (directory / 'ffmpeg.log').read_text(errors='replace')
            if 'Input #0' in diagnostic:
                event('inputIdentified')
            if 'Output #0' in diagnostic:
                event('outputInitialized')
            p = child[0]
            if p:
                try:
                    stat = Path('/proc/%s/stat' % p.pid).read_text().rsplit(')', 1)[1].split()
                    cpu_ticks = int(stat[11]) + int(stat[12])
                    rss = next(x for x in Path('/proc/%s/status' % p.pid).read_text().splitlines() if x.startswith('VmRSS:'))
                    peak_rss = max(peak_rss, int(rss.split()[1]))
                except (OSError, StopIteration):
                    pass
                if p.poll() is not None:
                    event('encoderExitedEarly')
                    break
            elif not thread.is_alive():
                break
            time.sleep(.025)
    finally:
        event('captureStopRequested')
        stop.set()
        p = child[0]
        if p:
            # EOF is how the installed capture worker normally finalizes output.
            thread.join(timeout=3)
            if thread.is_alive():
                stop_process(p)
            else:
                try:
                    p.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    stop_process(p)
            record['encoderReturncode'] = p.returncode
        thread.join(timeout=12)
        if thread.is_alive():
            raise RuntimeError('relay did not stop')
        log.close()
    record['cpuCorePercent'] = cpu_ticks / os.sysconf('SC_CLK_TCK') / max(.001, events['captureStopRequested']) * 100
    record['peakEncoderRSSMiB'] = peak_rss / 1024
    analyze(directory, record)
    for variant, detail in record['variants'].items():
        closed = directory / variant / 'closed.ts'
        detail['captionServices'] = sorted(runtime.observed_caption_services(str(closed))) if closed.exists() else []
    if sample and sample.exists():
        record['sourceProbe'] = probe(sample, frames=True)
    return record


def fingerprint(paths):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-isolated-test', action='store_true', required=True)
    parser.add_argument('--server-code', default='/opt/rooftoptv/server.py')
    parser.add_argument('--output', required=True)
    parser.add_argument('--channels', nargs='+', required=True)
    parser.add_argument('--options', nargs='+', choices=OPTIONS,
                        default=['baseline', 'format', 'analysis2m', 'analysis1m'])
    parser.add_argument('--rounds', type=int, default=3)
    parser.add_argument('--seconds', type=int, default=20)
    parser.add_argument('--replay', action='store_true', help='Reuse saved source samples instead of tuning')
    parser.add_argument('--samples', required=True)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.mkdir(exist_ok=False)
    samples = Path(args.samples).resolve()
    samples.mkdir(exist_ok=True)
    spec = importlib.util.spec_from_file_location('startup_runtime', args.server_code)
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)  # definitions only; never calls main or launch
    adaptive = runtime.cfg['use_vaapi'] and runtime.playback_bitrate(runtime.cfg['video_bitrate']) > 1200000 and runtime.cfg.get('playback_rendition_limit', 4) > 0
    paths = [Path(args.server_code), Path(runtime.CONFIG_PATH), Path(runtime.cfg['state_file'])]
    protected = fingerprint(paths)
    before = require_idle()
    with urllib.request.urlopen(runtime.tuner_url('/lineup.json'), timeout=10) as r:
        lineup = {x['GuideNumber']: x for x in json.load(r)}
    for guide in args.channels:
        if guide not in lineup or runtime.is_nextgen(lineup[guide]) or lineup[guide].get('DRM'):
            raise SystemExit('Only unencrypted ATSC 1.0 channels are allowed')
    mode = 'fixed-input-replay' if args.replay else 'live-tuner'
    report = {'mode': mode, 'startedUTC': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
              'settings': {k: runtime.cfg[k] for k in ['use_vaapi', 'hw_decode', 'segment_seconds',
                          'video_bitrate', 'audio_bitrate', 'captions', 'playback_rendition_limit']},
              'ffmpegVersion': subprocess.check_output(['ffmpeg', '-version'], text=True).splitlines()[0],
              'protectedBefore': protected, 'before': before, 'runs': [],
              'limitations': ['Server playlist publication, not TV/browser first displayed frame',
                              'Isolated adaptive encoding; production broker/player not used',
                              'Live trials use different broadcast content; replay uses identical saved input',
                              'No subjective picture quality or human lip-sync assessment',
                              'Source reception can cause transient startup decode warnings']}
    write_json(output / 'report.json', report)
    print(json.dumps({'mode': mode, 'channels': args.channels, 'options': args.options,
                      'rounds': args.rounds, 'seconds': args.seconds}), flush=True)
    try:
        for rnd in range(args.rounds):
            matrix = [(g, o) for g in args.channels for o in args.options]
            random.Random(20261210 + rnd).shuffle(matrix)
            for guide, option in matrix:
                require_idle()
                name = '%02d-%s-%s' % (rnd + 1, guide.replace('.', '_'), option)
                sample = samples / (guide.replace('.', '_') + '.ts')
                record = run_case(runtime, guide, lineup[guide]['URL'], output / name, option,
                                  args.seconds, adaptive, sample=sample if not args.replay and not sample.exists() else None,
                                  replay=sample if args.replay else None)
                record['round'] = rnd + 1
                report['runs'].append(record)
                write_json(output / 'report.json', report)
                print(json.dumps({'completed': len(report['runs']), 'total': args.rounds * len(matrix),
                                  'channel': guide, 'option': option, 'events': record['events'],
                                  'relayError': record['relayError'], 'returncode': record.get('encoderReturncode')}), flush=True)
                time.sleep(1)
    except BaseException as exc:
        report['aborted'] = type(exc).__name__ + ': ' + str(exc)
        raise
    finally:
        report['protectedAfter'] = fingerprint(paths)
        report['protectedUnchanged'] = report['protectedAfter'] == protected
        report['after'] = status()
        report['finishedUTC'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        write_json(output / 'report.json', report)
        print(json.dumps({'output': str(output), 'protectedUnchanged': report['protectedUnchanged'],
                          'runs': len(report['runs']), 'aborted': report.get('aborted')}), flush=True)


if __name__ == '__main__':
    main()
