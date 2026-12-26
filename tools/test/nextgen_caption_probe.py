"""Offline NextGen caption diagnosis; never opens a tuner or changes Rooftop TV.

Convert the observed STPP/TTML absolute-clock profile to a sample WebVTT track.
This intentionally does not implement production live subtitle retention.
"""
import argparse
import html
import json
import math
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

PTS_WRAP_SECONDS = 2 ** 33 / 90000
TTML = '{http://www.w3.org/ns/ttml}'


def packet_bytes(dump):
    chunks = []
    for line in dump.splitlines():
        if not re.match(r'^[0-9a-fA-F]{8}: ', line):
            continue
        # ffprobe separates its fixed-width hexadecimal column and ASCII with two spaces.
        column = line.split(': ', 1)[1].split('  ', 1)[0]
        chunks.append(bytes.fromhex(column))
    return b''.join(chunks)


def clock_seconds(value):
    match = re.fullmatch(r'(\d+):([0-5]\d):([0-5]\d(?:\.\d+)?)', value)
    if not match:
        raise ValueError('unsupported TTML time expression: ' + value)
    hours, minutes, seconds = match.groups()
    result = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    if not math.isfinite(result):
        raise ValueError('non-finite caption time')
    return result


def relative_time(value, packet_pts, source_start):
    # Broadcasters use long-running clock or epoch hours. TS PTS wraps every 26.5h.
    # Anchor each cue to its own packet, preserving both pre-roll and wrap crossings.
    raw = clock_seconds(value) % PTS_WRAP_SECONDS
    difference = (raw - packet_pts + PTS_WRAP_SECONDS / 2) % PTS_WRAP_SECONDS - PTS_WRAP_SECONDS / 2
    return packet_pts - source_start + difference


def paragraph_text(node):
    def visit(element):
        pieces = [element.text or '']
        for child in element:
            pieces.append('\0' if child.tag == TTML + 'br' else visit(child))
            pieces.append(child.tail or '')
        return ''.join(pieces)
    # Only explicit br elements introduce lines, never XML formatting whitespace.
    lines = [re.sub(r'\s+', ' ', line).strip() for line in visit(node).split('\0')]
    return '\n'.join(line for line in lines if line)


def document_cues(data, packet_pts, source_start, duration):
    if len(data) > 2 * 1024 * 1024 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('unsafe or oversized TTML document')
    root = ET.fromstring(data)
    if root.tag != TTML + 'tt':
        raise ValueError('not a TTML document')
    result = []
    for p in root.iter(TTML + 'p'):
        if 'begin' not in p.attrib or 'end' not in p.attrib:
            raise ValueError('this probe requires explicit paragraph clock boundaries')
        start = relative_time(p.attrib['begin'], packet_pts, source_start)
        end = relative_time(p.attrib['end'], packet_pts, source_start)
        content = paragraph_text(p)
        if content and end > max(0, start) and start < duration:
            result.append((max(0, start), min(duration, end), content))
    return result


def vtt_time(seconds):
    millis = round(seconds * 1000)
    hours, rest = divmod(millis, 3600000)
    minutes, rest = divmod(rest, 60000)
    seconds, millis = divmod(rest, 1000)
    return f'{hours:02}:{minutes:02}:{seconds:02}.{millis:03}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--ffprobe', default='ffprobe')
    args = parser.parse_args()
    proc = subprocess.run([args.ffprobe, '-v', 'error', '-select_streams', 'd:0',
                           '-show_format', '-show_packets', '-show_data', '-of', 'json',
                           str(args.source)], capture_output=True, check=True, timeout=120)
    source = json.loads(proc.stdout)
    start = float(source['format']['start_time'])
    duration = float(source['format']['duration'])
    cues = set()
    rejected = []
    for packet in source.get('packets', []):
        try:
            data = packet_bytes(packet.get('data', ''))
            cues.update(document_cues(data, float(packet['pts_time']), start, duration))
        except (ValueError, KeyError, ET.ParseError) as error:
            rejected.append(str(error))
    if not cues:
        raise SystemExit('No supported TTML cues: ' + '; '.join(rejected[:3]))
    lines = ['WEBVTT', '']
    for begin, end, content in sorted(cues):
        lines += [f'{vtt_time(begin)} --> {vtt_time(end)}', html.escape(content, quote=False), '']
    args.output.write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps({'source': str(args.source), 'output': str(args.output),
                      'cues': len(cues), 'sourceStart': start, 'duration': duration,
                      'rejectedPackets': len(rejected), 'errors': rejected[:5]}))


if __name__ == '__main__':
    main()
