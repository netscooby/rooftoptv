"""Compare decoded payloads from an isolated startup benchmark's fixed-input runs."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


def caption_hash(files):
    payloads = {}
    for file in files:
        data = Path(file).read_bytes()
        for offset in range(0, len(data) - 187, 188):
            packet = data[offset:offset + 188]
            if packet[0] != 0x47 or packet[1] & 0x80:
                continue
            control = (packet[3] >> 4) & 3
            if not control & 1:
                continue
            start = 5 + packet[4] if control & 2 else 4
            if start < 188:
                pid = ((packet[1] & 31) << 8) | packet[2]
                payloads.setdefault(pid, bytearray()).extend(packet[start:])
    blocks = []
    for pid, payload in sorted(payloads.items()):
        payload = bytes(payload).replace(b'\x00\x00\x03', b'\x00\x00')
        for match in re.finditer(b'\xb5\x00\x31GA94\x03', payload):
            at = match.end()
            if at + 2 > len(payload) or not payload[at] & 0x40:
                continue
            count = payload[at] & 31
            block = payload[at:at + 2 + count * 3]
            if len(block) == 2 + count * 3:
                blocks.append(block)
    return {'blocks': len(blocks), 'sha256': hashlib.sha256(b''.join(blocks)).hexdigest()}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--report', required=True)
    p.add_argument('--output', required=True)
    args = p.parse_args()
    report = json.loads(Path(args.report).read_text())
    results = []
    for run in report['runs']:
        if not run.get('replay'):
            raise SystemExit('Only fixed-input replay reports can be compared')
        result = {k: run[k] for k in ('channel', 'option', 'round')}
        result['sourceSHA256'] = hashlib.sha256(Path(run['replay']).read_bytes()).hexdigest()
        result['variants'] = {}
        for variant in run['variants']:
            directory = Path(run['directory']) / variant
            playlist = (directory / 'index.m3u8').read_text()
            files = [str(directory / line) for line in playlist.splitlines() if line and not line.startswith('#')]
            command = ['ffmpeg', '-v', 'error', '-nostdin', '-i', 'concat:' + '|'.join(files),
                       '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'rawvideo', '-pix_fmt', 'yuv420p',
                       '-c:a', 'pcm_s16le', '-f', 'streamhash', '-hash', 'sha256', '-']
            proc = subprocess.run(command, capture_output=True, timeout=120)
            result['variants'][variant] = {'returncode': proc.returncode,
                                          'decodedSHA256': proc.stdout.decode().strip().splitlines(),
                                          'stderr': proc.stderr.decode(errors='replace')[:4000],
                                          'streams': run['variants'][variant]['probe']['streams'],
                                          'captionServices': run['variants'][variant]['captionServices'],
                                          'captionPayload': caption_hash(files),
                                          'firstVideoKeyframe': next((f.get('key_frame') for f in
                                              run['variants'][variant]['probe']['frames']
                                              if f.get('media_type') == 'video'), None)}
        results.append(result)
        Path(args.output).write_text(json.dumps({'runs': results}, indent=2))
        print(json.dumps(result), flush=True)
    comparisons = []
    for channel in sorted({r['channel'] for r in results}):
        baseline = next(r for r in results if r['channel'] == channel and r['option'] == 'baseline')
        for run in (r for r in results if r['channel'] == channel):
            same = baseline['sourceSHA256'] == run['sourceSHA256']
            matches = {v: (same and data['returncode'] == 0 and
                           data['decodedSHA256'] == baseline['variants'][v]['decodedSHA256'])
                       for v, data in run['variants'].items()}
            metadata = {v: data['streams'] == baseline['variants'][v]['streams'] for v, data in run['variants'].items()}
            captions = {v: data['captionServices'] == baseline['variants'][v]['captionServices'] for v, data in run['variants'].items()}
            caption_payloads = {v: data['captionPayload'] == baseline['variants'][v]['captionPayload'] for v, data in run['variants'].items()}
            comparisons.append({'channel': channel, 'option': run['option'], 'matchesBaseline': matches,
                                'metadataMatchesBaseline': metadata, 'captionsMatchBaseline': captions,
                                'captionPayloadMatchesBaseline': caption_payloads})
    Path(args.output).write_text(json.dumps({'runs': results, 'comparisons': comparisons}, indent=2))
    print(json.dumps({'comparisons': comparisons}), flush=True)


if __name__ == '__main__':
    main()
