"""Count post-GC object instances in HPROF; shallow census, not a dominator/leak analyzer."""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct


SIZES = {2: None, 4: 1, 5: 2, 6: 4, 7: 8, 8: 1, 9: 2, 10: 4, 11: 8}
ROOTS = {0xff: (1, 0), 0x01: (2, 0), 0x02: (1, 8), 0x03: (1, 8), 0x04: (1, 4),
         0x05: (1, 0), 0x06: (1, 4), 0x07: (1, 0), 0x08: (1, 8),
         0x89: (1, 0), 0x8a: (1, 0), 0x8b: (1, 0), 0x8c: (1, 0), 0x8d: (1, 0),
         0x8e: (1, 8), 0x90: (1, 0)}


def census(path):
    data = Path(path).read_bytes()
    header = data.index(b'\0') + 1
    idsize = struct.unpack_from('>I', data, header)[0]
    assert idsize in (4, 8)
    ident_format = '>I' if idsize == 4 else '>Q'
    def ident(offset):
        return struct.unpack_from(ident_format, data, offset)[0]
    def u4(offset):
        return struct.unpack_from('>I', data, offset)[0]
    def u2(offset):
        return struct.unpack_from('>H', data, offset)[0]
    def size(kind):
        return idsize if kind == 2 else SIZES[kind]
    strings, classes, sizes = {}, {}, {}
    counts, shallow, arrays = Counter(), Counter(), Counter()
    pos = header + 12
    while pos < len(data):
        tag, _, length = struct.unpack_from('>BII', data, pos)
        pos += 9
        end = pos + length
        if tag == 1:
            strings[ident(pos)] = data[pos + idsize:end].decode('utf-8', errors='replace')
        elif tag == 2:
            classes[ident(pos + 4)] = ident(pos + 8 + idsize)
        elif tag in (0x0c, 0x1c):
            while pos < end:
                code = data[pos]
                pos += 1
                if code in ROOTS:
                    ids, extra = ROOTS[code]
                    pos += ids * idsize + extra
                elif code == 0xfe:
                    pos += 4 + idsize
                elif code == 0x20:
                    cid = ident(pos)
                    pos += idsize + 4 + 6 * idsize
                    sizes[cid] = u4(pos)
                    pos += 4
                    num = u2(pos)
                    pos += 2
                    for _ in range(num):
                        kind = data[pos + 2]
                        pos += 3 + size(kind)
                    num = u2(pos)
                    pos += 2
                    for _ in range(num):
                        kind = data[pos + idsize]
                        pos += idsize + 1 + size(kind)
                    num = u2(pos)
                    pos += 2 + num * (idsize + 1)
                elif code == 0x21:
                    cid = ident(pos + idsize + 4)
                    num = u4(pos + 2 * idsize + 4)
                    counts[cid] += 1
                    shallow[cid] += num
                    pos += 2 * idsize + 8 + num
                elif code == 0x22:
                    num = u4(pos + idsize + 4)
                    cid = ident(pos + idsize + 8)
                    counts[cid] += 1
                    shallow[cid] += num * idsize
                    pos += 2 * idsize + 8 + num * idsize
                elif code in (0x23, 0xc3):
                    num = u4(pos + idsize + 4)
                    kind = data[pos + idsize + 8]
                    arrays[kind] += num * size(kind)
                    pos += idsize + 9 + (num * size(kind) if code == 0x23 else 0)
                else:
                    raise ValueError(f'Unsupported heap tag {code:#x} at {pos - 1:#x}')
            assert pos == end
        pos = end
    names = {cid: strings.get(sid, f'unknown:{cid:x}').replace('/', '.') for cid, sid in classes.items()}
    rows = [{'class': names.get(cid, str(cid)), 'count': count, 'shallow_payload_bytes': shallow[cid]}
            for cid, count in counts.items()]
    interesting = [row for row in rows if any(x in row['class'] for x in (
        'com.netscooby.rooftoptv', 'ExoPlayerImpl', 'DefaultAllocator', 'DefaultLoadControl', 'DefaultAnalyticsCollector',
        'HlsMediaSource', 'HlsMediaPeriod', 'HlsSampleStreamWrapper', 'SampleQueue', 'DefaultHttpDataSource',
        'StandaloneCoroutine', 'SupervisorJobImpl', 'java.lang.Thread', 'HttpURLConnection',
        'PlayerView', 'TextureView', 'Bitmap', 'Recomposer', 'MediaCodec', 'ComponentActivity'))]
    return dict(file=Path(path).name, id_size=idsize, primitive_array_payload_bytes=dict(arrays),
                interesting=sorted(interesting, key=lambda row: row['class']),
                top_instance_counts=sorted(rows, key=lambda row: row['count'], reverse=True)[:30])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('hprof', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    result = census(args.hprof)
    body = json.dumps(result, indent=2)
    if args.out:
        args.out.write_text(body, encoding='utf-8')
    else:
        print(body)


if __name__ == '__main__':
    main()
