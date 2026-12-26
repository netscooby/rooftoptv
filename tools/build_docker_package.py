"""Build a Docker package with matching source from a clean checkout."""
import argparse
import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import tempfile
import sys
from pathlib import Path
import subprocess
import tarfile
import urllib.parse

from build_install_package import PAYLOAD, documentation_links
from release_metadata import version_from_tag

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'rooftoptv-docker-dev'
DOCKER = ['Dockerfile', '.dockerignore', 'compose.yaml', 'runtime.py', 'setup.py', 'setup.sh', 'rootless_check.py', 'README.md', 'MAINTENANCE.md']
SOURCE_NAME = 'rooftoptv-source-0.2.1-beta.tar.gz'
RELEASE_NAME = SOURCE_NAME.replace('rooftoptv-source-', 'rooftoptv-docker-', 1)


def payload_names():
    return {name for name in PAYLOAD if name.startswith(('server/', 'web/', 'tools/hdhr/', 'docs/', 'docker/'))} | {'README.md', 'SECURITY.md', 'LICENSE', 'NOTICE'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def docker_file(source, name):
    """Rebase guide links when copying docker/ documents to the package root."""
    data = source['docker/'+name]
    if not name.endswith('.md'):
        return data

    def relocate(match):
        link = match[2]
        url = urllib.parse.urlsplit(link)
        if url.scheme or url.netloc or not url.path or url.path.startswith('/'):
            return match[0]
        target = posixpath.normpath(posixpath.join('docker', urllib.parse.unquote(url.path)))
        target = target[len('docker/'):] if target.startswith('docker/') and target[len('docker/'):] in DOCKER else 'payload/'+target
        return match[1] + urllib.parse.urlunsplit(('', '', urllib.parse.quote(target, safe='/'), url.query, url.fragment)) + match[3]

    return re.sub(r'(!?\[[^\]]*\]\()([^)]+)(\))', relocate, data.decode('utf-8')).encode('utf-8')


def archive_bytes(files, prefix, compresslevel=9, modes=None):
    stream = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=stream, mtime=0, compresslevel=compresslevel) as compressed:
        with tarfile.open(fileobj=compressed, mode='w') as archive:
            for name, data in sorted(files.items()):
                info = tarfile.TarInfo(prefix+'/'+name)
                info.size = len(data)
                info.mode = modes[name] if modes is not None else (0o755 if name.endswith('.sh') or name.endswith('/gradlew') else 0o644)
                archive.addfile(info, io.BytesIO(data))
    return stream.getvalue()


def package_classification(metadata):
    if metadata.get('release') is True and metadata.get('development') is False:
        return 'release'
    if metadata.get('development') is True and metadata.get('release', False) is False:
        return 'development'
    raise ValueError('Invalid Docker package classification')


def verify(path, *, require_release=False, source_path=None):
    with tarfile.open(path) as archive:
        files = {}
        for member in archive:
            if not member.isfile() or not member.name.startswith(PREFIX+'/') or '..' in member.name.split('/'):
                raise ValueError('Unexpected Docker package member')
            name = member.name[len(PREFIX)+1:]
            if name in files:
                raise ValueError('Duplicate Docker package member')
            files[name] = archive.extractfile(member).read()
    manifest = json.loads(files.pop('MANIFEST.json'))
    commit = manifest.get('commit', '')
    if not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', commit):
        raise ValueError('Docker package requires an identified source commit')
    classification = package_classification(manifest)
    if require_release and classification != 'release':
        raise ValueError('A Docker release package is required')
    if manifest['files'] != {n:sha(d) for n,d in sorted(files.items())}:
        raise ValueError('Docker package manifest mismatch')
    expected = set(DOCKER) | {'payload/'+name for name in payload_names()}
    expected.update({'payload/web/'+SOURCE_NAME, 'SOURCE_SNAPSHOT.json'})
    if set(files) != expected:
        raise ValueError('Docker package allowlist mismatch')
    source_data = files['payload/web/'+SOURCE_NAME]
    if source_path is not None and source_data != source_path.read_bytes():
        raise ValueError('Docker embedded source differs from supplied canonical archive')
    source = {}
    with tarfile.open(fileobj=io.BytesIO(files['payload/web/'+SOURCE_NAME])) as archive:
        for member in archive:
            if not member.isfile() or not member.name.startswith(SOURCE_NAME[:-7]+'/') or '..' in member.name.split('/'):
                raise ValueError('Unexpected corresponding-source member')
            name = member.name[len(SOURCE_NAME[:-7]+'/'):]
            if name in source:
                raise ValueError('Duplicate corresponding-source member')
            source[name] = archive.extractfile(member).read()
    snapshot = json.loads(files['SOURCE_SNAPSHOT.json'])
    if snapshot.get('source_name') != SOURCE_NAME or snapshot.get('source_sha256') != sha(source_data):
        raise ValueError('Canonical source identity mismatch')
    if snapshot.get('commit') != commit:
        raise ValueError('Docker package/source commit mismatch')
    if package_classification(snapshot) != classification:
        raise ValueError('Docker package/source classification mismatch')
    if snapshot['files'] != {n:sha(d) for n,d in sorted(source.items())}:
        raise ValueError('Corresponding-source manifest mismatch')
    for name, data in files.items():
        original = name[len('payload/'):] if name.startswith('payload/') else 'docker/'+name
        expected = docker_file(source, name) if name in DOCKER else source.get(original)
        if name not in ('payload/web/'+SOURCE_NAME, 'SOURCE_SNAPSHOT.json') and expected != data:
            raise ValueError('Runtime files differ from corresponding source')
    links = documentation_links(files)
    print('VERIFIED Docker %s package:' % classification,len(files),'files and matching source')
    print('VERIFIED Docker documentation links:', links)


def committed_source():
    if subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=no'], cwd=ROOT).strip():
        raise ValueError('Docker distribution requires tracked files and the index to match HEAD')
    commit = subprocess.check_output(['git', 'rev-parse', '--verify', 'HEAD'], cwd=ROOT).decode().strip()
    rows = subprocess.check_output(['git', 'ls-tree', '-r', '-z', commit], cwd=ROOT).split(b'\0')
    entries = []
    for row in rows:
        if not row:
            continue
        metadata, name = row.split(b'\t', 1)
        mode, kind, oid = metadata.split()
        if kind != b'blob' or mode not in (b'100644', b'100755'):
            raise ValueError('Unsupported committed source member')
        entries.append((name.decode(), int(mode, 8) & 0o777, oid))
    raw = subprocess.check_output(['git', 'cat-file', '--batch'], cwd=ROOT,
                                  input=b'\n'.join(row[2] for row in entries)+b'\n')
    source, modes, offset = {}, {}, 0
    for name, mode, oid in entries:
        end = raw.index(b'\n', offset)
        found, kind, size = raw[offset:end].split()
        if found != oid or kind != b'blob':
            raise ValueError('Could not read committed source')
        size = int(size); offset = end+1
        source[name] = raw[offset:offset+size]; modes[name] = mode; offset += size+1
    return commit, source, modes


def privacy_check(path):
    subprocess.run([sys.executable, str(ROOT/'tools/privacy_check.py'), '--archive', str(path.resolve())],
                   check=True, cwd=ROOT)


def validate_release_tag(tag, commit, source):
    version = version_from_tag(tag)
    if SOURCE_NAME != 'rooftoptv-source-' + version + '.tar.gz':
        raise ValueError('Docker source version does not match the release tag')
    gradle = source.get('android/app/build.gradle.kts', b'').decode('utf-8')
    if re.findall(r'versionName = "([^"]+)"', gradle) != [version]:
        raise ValueError('Android version does not match the release tag')
    ref = 'refs/tags/' + tag
    if subprocess.run(['git', 'cat-file', '-t', ref], cwd=ROOT, capture_output=True).stdout.strip() != b'tag':
        raise ValueError('An annotated release tag is required')
    if subprocess.check_output(['git', 'rev-parse', '--verify', ref + '^{commit}'], cwd=ROOT).decode().strip() != commit:
        raise ValueError('Release tag does not identify HEAD')
    if subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=normal'], cwd=ROOT).strip():
        raise ValueError('A Docker release requires a clean checkout')


def build(output, *, source_path, release_tag=None):
    commit, source, modes = committed_source()
    if release_tag is not None:
        validate_release_tag(release_tag, commit, source)
        if output.name != RELEASE_NAME:
            raise ValueError('Docker release filename must be '+RELEASE_NAME)
    metadata = {'development': release_tag is None, 'release': release_tag is not None, 'commit': commit}
    if source_path.name != SOURCE_NAME:
        raise ValueError('Canonical source filename must match the Settings source link')
    source_data = source_path.read_bytes()
    # Validate supplied source against HEAD, including directory, bytes and modes.
    with tarfile.open(fileobj=io.BytesIO(source_data)) as archive:
        members = archive.getmembers()
        expected = {SOURCE_NAME[:-7]+'/'+name: (data, modes[name]) for name, data in source.items()}
        if len(members) != len(expected) or {m.name for m in members} != set(expected):
            raise ValueError('Canonical source must contain the complete committed tree')
        for member in members:
            data, mode = expected[member.name]
            if not member.isfile() or archive.extractfile(member).read() != data or member.mode != mode:
                raise ValueError('Canonical source differs from committed bytes or modes')
    files = {name:docker_file(source, name) for name in DOCKER}
    for name in payload_names():
        files['payload/'+name] = source[name]
    files['payload/web/'+SOURCE_NAME] = source_data
    files['SOURCE_SNAPSHOT.json'] = json.dumps({**metadata,
        'source_name': SOURCE_NAME, 'source_sha256': sha(source_data),
        'files': {n:sha(d) for n,d in sorted(source.items())}},indent=2,sort_keys=True).encode()+b'\n'
    files['MANIFEST.json'] = json.dumps({**metadata,
        'files':{n:sha(d) for n,d in sorted(files.items())}},indent=2,sort_keys=True).encode()+b'\n'
    output.parent.mkdir(parents=True, exist_ok=True)
    # Nothing at the public output paths changes until both inspection gates pass.
    with tempfile.TemporaryDirectory(prefix='.rooftoptv-build-', dir=output.parent) as temporary:
        staged = Path(temporary)/output.name
        staged.write_bytes(archive_bytes(files, PREFIX, compresslevel=0))
        verify(staged, require_release=release_tag is not None, source_path=source_path)
        privacy_check(staged)
        checksum = staged.with_name(staged.name+'.sha256')
        checksum.write_bytes((sha(staged.read_bytes())+'  '+output.name+'\n').encode('ascii'))
        os.replace(staged, output)
        os.replace(checksum, output.with_name(output.name+'.sha256'))
    print('Built Docker %s package.' % ('release' if release_tag is not None else 'development'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--output', type=Path)
    action.add_argument('--verify', type=Path)
    parser.add_argument('--source', type=Path, help='Canonical source archive to embed unchanged or compare during verification')
    parser.add_argument('--release-tag', help='Build a release from the matching annotated version tag')
    parser.add_argument('--require-release', action='store_true', help='Reject development packages during verification')
    args = parser.parse_args()
    if args.verify:
        if args.release_tag is not None:
            parser.error('--release-tag requires --output')
        verify(args.verify, require_release=args.require_release, source_path=args.source)
    else:
        if args.require_release:
            parser.error('--require-release requires --verify')
        if args.source is None:
            parser.error('--source is required with --output')
        build(args.output, source_path=args.source, release_tag=args.release_tag)
