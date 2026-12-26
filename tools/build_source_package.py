"""Build complete corresponding source from a clean committed tree."""
import argparse
import gzip
import hashlib
import io
import re
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from release_metadata import validate_source_offer

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def privacy_check(candidate):
    subprocess.run([sys.executable, str(ROOT/'tools/privacy_check.py'), '--archive', str(candidate)], cwd=ROOT, check=True)


def build(output):
    if git('status', '--porcelain', '--untracked-files=normal').strip():
        raise ValueError('source package requires a clean committed checkout')
    match = re.search(r'href="/rooftoptv-source-([A-Za-z0-9_.-]+)\.tar\.gz"', (ROOT/'web/config.html').read_text(encoding='utf-8'))
    if not match:
        raise ValueError('Settings must advertise a local versioned source archive')
    version = match[1]
    name = validate_source_offer(ROOT, version)
    if output.name != name:
        raise ValueError('source output filename must match the Settings source link')
    rows = []
    for row in git('ls-tree', '-r', '-z', 'HEAD').split(b'\0'):
        if row:
            meta, path = row.split(b'\t', 1)
            mode, kind, oid = meta.split()
            if kind != b'blob' or mode not in (b'100644', b'100755'):
                raise ValueError('unsupported source tree member')
            rows.append((path.decode(), int(mode, 8) & 0o777, oid))
    raw = subprocess.check_output(['git', 'cat-file', '--batch'], cwd=ROOT,
                                  input=b'\n'.join(row[2] for row in rows) + b'\n')
    entries, offset = {}, 0
    for path, mode, oid in rows:
        end = raw.index(b'\n', offset)
        found, kind, size = raw[offset:end].split()
        if found != oid or kind != b'blob':
            raise ValueError('unexpected Git source object')
        offset = end + 1
        size = int(size)
        entries[path] = (raw[offset:offset+size], mode)
        offset += size + 1
    stream = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=stream, mtime=0, compresslevel=0) as gz:
        with tarfile.open(fileobj=gz, mode='w') as archive:
            for path, (data, mode) in sorted(entries.items()):
                member = tarfile.TarInfo('rooftoptv-source-' + version + '/' + path)
                member.mode, member.size = mode, len(data)
                archive.addfile(member, io.BytesIO(data))
    data = stream.getvalue()
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        members = archive.getmembers()
        if len(members) != len(entries):
            raise ValueError('incomplete source archive')
        for member in members:
            path = member.name[len('rooftoptv-source-' + version + '/'):]
            expected, mode = entries[path]
            if not member.isfile() or archive.extractfile(member).read() != expected or member.mode != mode:
                raise ValueError('source archive differs from committed bytes or modes')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.rooftoptv-source-', dir=output.parent) as temporary:
        candidate = Path(temporary)/name
        candidate.write_bytes(data)
        privacy_check(candidate)
        candidate.replace(output)
    output.with_name(name+'.sha256').write_bytes((hashlib.sha256(data).hexdigest()+'  '+name+'\n').encode('ascii'))
    print('VERIFIED complete corresponding source:', len(entries), 'committed files')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    build(parser.parse_args().output)
