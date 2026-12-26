#!/usr/bin/env python3
"""Opt-in NextGen capture worker. One HTTP input, private media tools, no tuner API.

The broker owns this process group exactly as it owns an ordinary FFmpeg capture.
No client or recording job starts an independent subtitle or source connection.
"""
import html
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

PTS_WRAP = 2 ** 33 / 90000
TTML = '{http://www.w3.org/ns/ttml}'
FORMAT_MARKER = 'ROOFTOPTV_NEXTGEN_FORMAT'
_spec = importlib.util.spec_from_file_location('nextgen_media_security', Path(__file__).with_name('media_security.py'))
security = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(security)


def private_environment(directory):
    base = security.trusted_tools(directory)
    clean = {k: v for k, v in os.environ.items() if not k.startswith(('LD_', 'DYLD_'))}
    return dict(clean, LD_LIBRARY_PATH=str(base/'lib')+':'+str(base),
                LIBVA_DRIVERS_PATH=str(base/'lib/dri'), LIBVA_DRIVER_NAME='iHD')


def check_tools(directory):
    environment = private_environment(directory)
    for option, required in (('-decoders', 'ac4'), ('-filters', 'tonemapx'), ('-encoders', 'h264_vaapi')):
        probe = subprocess.run([str(Path(directory)/'ffmpeg'), '-hide_banner', option],
                               capture_output=True, timeout=5, env=environment, check=True)
        if not re.search(rb'\b'+required.encode()+rb'\b', probe.stdout):
            raise ValueError('NextGen media tools do not provide '+required)
    return True


def clock_time(value):
    m = re.fullmatch(r'(\d+):([0-5]\d):([0-5]\d(?:\.\d+)?)', value)
    if not m:
        raise ValueError('unsupported TTML clock expression')
    result = int(m[1])*3600 + int(m[2])*60 + float(m[3])
    if not math.isfinite(result):
        raise ValueError('non-finite TTML clock')
    return result


def cue_time(value, packet_pts, origin):
    difference = (clock_time(value) % PTS_WRAP - packet_pts + PTS_WRAP/2) % PTS_WRAP - PTS_WRAP/2
    return packet_pts - origin + difference


def caption_text(element):
    def visit(node):
        parts = [node.text or '']
        for child in node:
            parts += ['\0' if child.tag == TTML+'br' else visit(child), child.tail or '']
        return ''.join(parts)
    lines = [re.sub(r'\s+', ' ', s).strip() for s in visit(element).split('\0')]
    return '\n'.join(s for s in lines if s)


def ttml_cues(data, pts, origin):
    if len(data) > 2*1024**2 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('unsafe or oversized TTML')
    root = ET.fromstring(data)
    if root.tag != TTML+'tt':
        raise ValueError('not TTML')
    cues = []
    for p in root.iter(TTML+'p'):
        start, end = (cue_time(p.attrib[k], pts, origin) for k in ('begin', 'end'))
        text = caption_text(p)
        if text and end > max(0, start):
            cues.append((max(0, start), end, text))
    return cues


class CaptionInput:
    """Bounded STPP PES assembly from the SAME MPEG-TS bytes sent to FFmpeg."""
    def __init__(self, pid, origin):
        self.pid, self.origin = pid, origin
        self.pending = bytearray()
        self.pes = bytearray()
        self.continuity = None
        self.cues = set()
        self.errors = 0
        self.documents = 0
        self.last_pts = origin

    def consume_pes(self):
        data = bytes(self.pes)
        self.pes.clear()
        if len(data) < 14 or data[:3] != b'\0\0\1' or not data[7] & 0x80 or data[8] < 5:
            return
        try:
            p = data[9:14]
            if not all(p[i] & 1 for i in (0, 2, 4)):
                raise ValueError('invalid caption PTS')
            pts = (((p[0] >> 1) & 7) << 30 | p[1] << 22 | (p[2] >> 1) << 15 |
                   p[3] << 7 | p[4] >> 1) / 90000
            pts = self.last_pts + (pts-self.last_pts+PTS_WRAP/2) % PTS_WRAP-PTS_WRAP/2
            self.last_pts = pts
            content = data[9+data[8]:]
            self.cues.update(ttml_cues(content, pts, self.origin))
            self.documents += 1
        except (ValueError, KeyError, ET.ParseError):
            self.errors += 1
            if self.errors == 1:
                print('NextGen captions: damaged or unsupported TTML packet skipped', file=sys.stderr, flush=True)

    def feed(self, chunk):
        self.pending.extend(chunk)
        while len(self.pending) >= 188:
            if self.pending[0] != 0x47:
                del self.pending[0]
                continue
            packet = bytes(self.pending[:188]); del self.pending[:188]
            if ((packet[1] & 31) << 8 | packet[2]) != self.pid:
                continue
            if packet[1] & 0x80 or packet[3] & 0xc0:
                self.pes.clear(); self.continuity = None
                continue
            adaptation = (packet[3] >> 4) & 3
            if adaptation not in (1, 3):
                continue
            offset = 4 if adaptation == 1 else 5 + packet[4]
            if offset >= 188:
                continue
            counter = packet[3] & 15
            if self.continuity is not None and counter != (self.continuity+1) % 16:
                self.pes.clear(); self.errors += 1
            self.continuity = counter
            if packet[1] & 0x40:
                if self.pes:
                    self.consume_pes()
            elif not self.pes:
                continue
            self.pes.extend(packet[offset:])
            if len(self.pes) >= 6:
                length = int.from_bytes(self.pes[4:6], 'big')
                if length and len(self.pes) >= length+6:
                    del self.pes[length+6:]
                    self.consume_pes()
                elif len(self.pes) > 2*1024**2:
                    self.pes.clear(); self.errors += 1


def atomic_text(path, content):
    temporary = path.with_name(path.name+'.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as f:
        f.write(content)
    os.replace(temporary, path)


def vtt_time(value):
    millis = max(0, round(value*1000))
    hours, rest = divmod(millis, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return '%02d:%02d:%02d.%03d' % (hours, minutes, seconds, millis)


def source_profile(probe):
    video = next((s for s in probe.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video or video.get('codec_name') != 'hevc' or not video.get('width'):
        raise ValueError('NextGen source has no recognized HEVC video')
    transfer = video.get('color_transfer')
    if transfer not in ('bt709', 'smpte2084'):
        raise ValueError('NextGen transfer characteristic is not supported: %s' % transfer)
    return 'tonemapx=format=nv12:range=tv' if transfer == 'smpte2084' else 'format=nv12'


def media_entries(directory):
    text = (directory/'index.m3u8').read_text()
    entries, duration, discontinuity = [], None, False
    for line in text.splitlines():
        if line == '#EXT-X-DISCONTINUITY':
            discontinuity = True
        elif line.startswith('#EXTINF:'):
            duration = float(line[8:].split(',')[0])
        elif re.fullmatch(r'seg_[0-9]+\.ts', line):
            if duration is None or not math.isfinite(duration) or not 0 < duration <= 30:
                raise ValueError('invalid HLS duration')
            entries.append((line, duration, discontinuity))
            duration, discontinuity = None, False
    return text, entries


class CaptionOutput:
    def __init__(self, root, parser, tools, environment):
        self.root, self.parser = root, parser
        self.tools, self.environment = tools, environment
        self.directory = root/'captions'
        self.directory.mkdir(exist_ok=True)
        if self.directory.is_symlink():
            raise ValueError('caption directory must not be a symlink')
        self.clock_map = None
        self.offsets = {}
        self.cursor = 0
        self.last_playlist = None
        self.last_signature = None
        self.next_poll = 0
        try:
            _, old = media_entries(root)
        except FileNotFoundError:
            old = []
        self.prior = {name for name, _, _ in old}
        missing = [name for name in self.prior if not (self.directory/(Path(name).stem+'.vtt')).exists()]
        if missing:
            for name in missing:
                atomic_text(self.directory/(Path(name).stem+'.vtt'), 'WEBVTT\n\n')
            audit = root/'caption-recovery.json'
            try:
                previous = json.loads(audit.read_text()).get('missing', [])
            except (OSError, ValueError):
                previous = []
            atomic_text(audit, json.dumps({'missing': sorted(set(previous+missing))}))

    def publish(self, force=False):
        stamp = time.monotonic()
        if not force and stamp < self.next_poll:
            return
        self.next_poll = stamp+.1
        try:
            stat = (self.root/'index.m3u8').stat()
            signature = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
            if not force and signature == self.last_signature:
                return
            text, entries = media_entries(self.root)
        except FileNotFoundError:
            return
        if not entries:
            return
        for name, seconds, _ in entries:
            if name in self.prior or name in self.offsets:
                continue
            self.offsets[name] = self.cursor
            self.cursor += seconds
        new = [(name, seconds, disc) for name, seconds, disc in entries if name not in self.prior]
        if self.clock_map is None and new:
            # AAC priming precedes PCM time zero by one encoder frame. Audio is
            # explicitly resampled to 48 kHz by the capture command.
            q = subprocess.run([str(self.tools/'ffprobe'), '-v', 'error', '-select_streams', 'a:0',
                                '-read_intervals', '%+0.1', '-show_packets', '-show_entries',
                                'packet=pts_time', '-of', 'json', str(self.root/new[0][0])],
                               capture_output=True, timeout=4, env=self.environment, check=True)
            packets = json.loads(q.stdout).get('packets', [])
            if not packets:
                return
            self.clock_map = round((float(packets[0]['pts_time']) + 1024/48000)*90000) % 2**33
        for name, seconds, _ in new:
            target = self.directory/(Path(name).stem+'.vtt')
            if target.exists():
                continue
            start = self.offsets[name]
            lines = ['WEBVTT', 'X-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:%d' % self.clock_map, '']
            for begin, end, content in sorted(self.parser.cues):
                if end > start and begin < start+seconds:
                    lines += [vtt_time(max(begin, start))+' --> '+vtt_time(min(end, start+seconds)),
                              html.escape(content, quote=False), '']
            atomic_text(target, '\n'.join(lines)+'\n')
        lines = ['#EXTM3U', '#EXT-X-VERSION:3',
                 '#EXT-X-TARGETDURATION:%d' % math.ceil(max(seconds for _, seconds, _ in entries))]
        sequence = re.search(r'(?m)^#EXT-X-MEDIA-SEQUENCE:(\d+)', text)
        if sequence:
            lines.append(sequence[0])
        if '#EXT-X-PLAYLIST-TYPE:EVENT' in text:
            lines.append('#EXT-X-PLAYLIST-TYPE:EVENT')
        for name, seconds, discontinuity in entries:
            if not (self.directory/(Path(name).stem+'.vtt')).exists():
                return  # no advertisement of an incomplete subtitle suffix
            if discontinuity:
                lines.append('#EXT-X-DISCONTINUITY')
            lines += ['#EXTINF:%.6f,' % seconds, Path(name).stem+'.vtt']
        if '#EXT-X-ENDLIST' in text:
            lines.append('#EXT-X-ENDLIST')
        content = '\n'.join(lines)+'\n'
        if content != self.last_playlist:
            atomic_text(self.directory/'index.m3u8', content)
            self.last_playlist = content
        self.parser.cues = {cue for cue in self.parser.cues if cue[1] >= self.cursor-30}
        for f in self.directory.glob('seg_*.vtt'):
            if not (self.root/(f.stem+'.ts')).exists():
                f.unlink()
        self.last_signature = signature


def run_worker(settings):
    """Probe buffered bytes, then replay them: metadata never opens a second tuner."""
    directory = Path(settings['tools'])
    environment = private_environment(directory)
    command = list(settings['command'])
    source = command[command.index('-i')+1]
    response = None
    child = None
    captions = None
    output = None
    interrupted = False

    def stopping(*_):
        nonlocal interrupted
        if interrupted:
            return
        interrupted = True
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, stopping)
    signal.signal(signal.SIGTERM, stopping)
    try:
        response = security.open_source(source, settings['tuner'], timeout=15)
        initial = response.read(128*1024)
        for attempt in range(4):
            if not initial:
                raise ValueError('NextGen source ended before media probing')
            probe = subprocess.run([str(directory/'ffprobe'), '-v', 'error', '-analyzeduration', '100000',
                                    '-probesize', str(len(initial)), '-show_streams', '-show_format', '-of', 'json',
                                    '-protocol_whitelist', 'pipe', '-format_whitelist', 'mpegts', '-i', 'pipe:0'],
                                   input=initial, capture_output=True, timeout=8, env=environment)
            metadata = json.loads(probe.stdout or b'{}')
            video = next((s for s in metadata.get('streams', []) if s.get('codec_type') == 'video'), {})
            if (video.get('width') and video.get('color_transfer') not in (None, 'unknown', 'unspecified')
                    and metadata.get('format', {}).get('start_time')):
                break
            if attempt < 3:
                extra = response.read(min(len(initial), 512*1024))
                if not extra:
                    break
                initial += extra
        conversion = source_profile(metadata)
        root = Path(settings['directory'])
        stream = next((s for s in metadata['streams'] if s.get('codec_tag_string') == 'STPP'), None)
        pid = int(stream['id'], 0) if stream and settings.get('captions') else None
        if pid is not None:
            captions = CaptionInput(pid, float(metadata['format']['start_time']))
            captions.feed(initial)
            output = CaptionOutput(root, captions, directory, environment)
        atomic_text(root/'nextgen-source.json', json.dumps({
            'transfer': next(s['color_transfer'] for s in metadata['streams'] if s.get('codec_type') == 'video'),
            'captions_pid': pid, 'captions_language': (stream or {}).get('tags', {}).get('language'),
            'tools': str(directory), 'adaptive': '-var_stream_map' in command}))
        command = [str(directory/'ffmpeg') if i == 0 else v.replace(FORMAT_MARKER, conversion)
                   for i, v in enumerate(command)]
        command[command.index('-i')+1] = 'pipe:0'
        index = command.index('-i')
        command[index:index] = ['-protocol_whitelist', 'pipe', '-format_whitelist', 'mpegts']
        # Accurate source timestamps are retained by replaying the entire probe buffer.
        child = subprocess.Popen(command, stdin=subprocess.PIPE, bufsize=0, env=environment)

        def send(data):
            pending = memoryview(data)
            while pending:
                written = child.stdin.write(pending)
                if not written:
                    raise BrokenPipeError('NextGen encoder closed its input')
                pending = pending[written:]

        send(initial)
        while not interrupted and child.poll() is None:
            chunk = response.read1(64*1024)
            if not chunk:
                break
            if captions:
                captions.feed(chunk)
            send(chunk)
            if output:
                output.publish()
        child.stdin.close()
        return child.wait(timeout=30)
    except KeyboardInterrupt:
        return 0
    finally:
        if child is not None and child.stdin is not None and not child.stdin.closed:
            # FFmpeg may be blocked reading stdin after a stop signal. EOF must
            # precede waiting for it, otherwise normal viewer detach forces a kill.
            try:
                child.stdin.close()
            except OSError:
                pass
        if response is not None:
            response.close()
        if child is not None:
            if child.poll() is None:
                # A broker stop already signalled the whole process group.
                # Do not interrupt FFmpeg twice during final playlist publication.
                if not interrupted:
                    child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill(); child.wait()
            if output:
                output.publish(force=True)


if __name__ == '__main__':
    try:
        if sys.argv[1] == '--check':
            check_tools(sys.argv[2])
        else:
            sys.exit(run_worker(json.loads(sys.argv[1])))
    except urllib.error.HTTPError as error:
        print('HTTP error %d\nError opening input: NextGen tuner request' % error.code, file=sys.stderr, flush=True)
        reason = re.sub(r'[^0-9A-Za-z ._-]', '', error.headers.get('X-HDHomeRun-Error', ''))[:160]
        if reason:
            print('HDHomeRun source reason: '+reason, file=sys.stderr, flush=True)
        sys.exit(8)
    except Exception as error:
        print('NextGen capture failed: %s' % error, file=sys.stderr, flush=True)
        sys.exit(1)
