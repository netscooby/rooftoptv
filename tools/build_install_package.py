"""Build and verify an allowlisted full Linux installation snapshot of the working tree."""
import argparse
import gzip
import hashlib
import io
import json
import posixpath
from pathlib import Path
import re
import subprocess
import tarfile
import urllib.parse

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'rooftoptv-install'
PAYLOAD = [
    'install.sh', 'LICENSE', 'NOTICE', 'README.md', 'SECURITY.md', 'docs/ATTRIBUTION.md', 'docs/INSTALL.md', 'docs/USAGE.md',
    'docs/MAINTENANCE.md', 'docs/SETTINGS.md', 'docs/CHANGELOG.md',
    'docs/FEATURES.md', 'docs/WEB_TOOLS.md',
    'docs/images/features/guide.png', 'docs/images/features/multiview.png',
    'docs/images/features/multiview-focused.png', 'docs/images/features/multiview-focused-bottom.png',
    'docs/images/features/timeshift.png', 'docs/images/features/timeshift-single.png',
    'docs/images/features/dvr.png', 'docs/images/features/series.png',
    'docs/images/features/commercial-log.png', 'docs/images/features/status.png',
    'docs/images/web-tools/scan-running.png', 'docs/images/web-tools/scan-table.png',
    'docs/images/web-tools/monitor-scan.png', 'docs/images/web-tools/antenna-alignment.png',
    'docker/README.md', 'docker/MAINTENANCE.md',
    'docs/EPG.md', 'tools/epg/setup-epg-host.sh', 'tools/epg/setup_epg.py', 'tools/epg/epg.py', 'tools/epg/configure.py',
    'tools/hdhr/README.md', 'tools/hdhr/hdhr_common.py', 'tools/hdhr/hdhr_signal_scan.py', 'tools/hdhr/hdhr_tuner_monitor.py',
    'server/hdhr_web.py', 'server/storage_rules.py', 'server/server.py', 'server/nextgen.py', 'server/media_security.py', 'server/admin_auth.py', 'server/capture.py', 'server/commercials.py', 'server/commercial_detector.py', 'server/config.json', 'server/install-support.py', 'server/preflight.py', 'server/prepare-recording-folder.py',
    'server/rooftoptv.service', 'server/rooftoptv.nginx.conf',
    'web/antenna.html', 'web/antenna.css', 'web/antenna.js',
    'web/hdhr-monitor.html', 'web/hdhr-scan.html', 'web/hdhr.css', 'web/hdhr.js', 'web/index.html', 'web/brand-mark.svg', 'web/hls.min.js', 'web/hls.LICENSE.txt', 'web/status.html', 'web/config.html',
]
TEXT_SUFFIXES = frozenset({'.conf', '.css', '.html', '.js', '.json', '.md',
                           '.py', '.service', '.sh', '.svg', '.txt'})
TEXT_NAMES = frozenset({'LICENSE', 'NOTICE'})


def sha(data):
    return hashlib.sha256(data).hexdigest()


def local_source_member(config):
    match = re.search(rb'href="/(rooftoptv-source-[A-Za-z0-9_.-]+\.tar\.gz)"', config)
    return 'web/' + match[1].decode('ascii') if match else None


def documentation_links(files):
    """Validate shipped Markdown links against only the release payload.

    No checkout fallback: a link that works only in the maintainer's tree fails.
    Returns the number of relative file/heading links checked.
    """
    def anchors(data):
        counts, result = {}, set()
        for heading in re.findall(r'^#{1,6}\s+(.+)$', data.decode('utf-8-sig'), re.M):
            heading = re.sub(r'[`*_]', '', heading).lower()
            slug = ''.join(c for c in heading if c.isalnum() or c in '-_ ').replace(' ', '-')
            count = counts.get(slug, 0)
            counts[slug] = count + 1
            result.add(slug + ('-' + str(count) if count else ''))
        return result

    checked = 0
    for name, data in files.items():
        if not name.endswith('.md'):
            continue
        for link in re.findall(r'!?\[[^\]]*\]\(([^)]+)\)', data.decode('utf-8-sig')):
            url = urllib.parse.urlsplit(link)
            if url.scheme or url.netloc or link.startswith('/'):
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), urllib.parse.unquote(url.path))) if url.path else name
            if target not in files:
                raise ValueError('broken documentation link: %s -> %s' % (name, link))
            if url.fragment and urllib.parse.unquote(url.fragment) not in anchors(files[target]):
                raise ValueError('broken documentation heading: %s -> %s' % (name, link))
            checked += 1
    return checked


def verify(archive):
    with tarfile.open(archive, 'r:gz') as tar:
        members = tar.getmembers()
        names = [m.name for m in members]
        if len(set(names)) != len(names) or any(not m.isfile() or not m.name.startswith(PREFIX + '/') or
                                              '..' in m.name.split('/') for m in members):
            raise ValueError('unexpected archive member/type')
        files = {m.name[len(PREFIX) + 1:]: tar.extractfile(m).read() for m in members}
    manifest = json.loads(files['MANIFEST.json'])
    expected = set(manifest['files']) | {'MANIFEST.json', 'SHA256SUMS'}
    optional = {'rooftoptv.apk'}
    source_member = local_source_member(files.get('web/config.html', b''))
    if source_member:
        optional.add(source_member)
    if set(files) != expected or not set(PAYLOAD).issubset(files) or not set(manifest['files']).issubset(set(PAYLOAD) | optional):
        raise ValueError('package allowlist mismatch')
    for name, entry in manifest['files'].items():
        if sha(files[name]) != entry['bundled_sha256']:
            raise ValueError('manifest mismatch: ' + name)
    checks = files['SHA256SUMS'].decode().splitlines()
    if len(checks) != len(files) - 1 or {line.split('  ', 1)[1] for line in checks} != set(files) - {'SHA256SUMS'}:
        raise ValueError('incomplete SHA256SUMS')
    for line in checks:
        digest, name = line.split('  ', 1)
        if name not in files or sha(files[name]) != digest:
            raise ValueError('checksum mismatch: ' + name)
    outer = archive.with_name(archive.name + '.sha256')
    if not outer.exists() or outer.read_text().strip() != sha(archive.read_bytes()) + '  ' + archive.name:
        raise ValueError('archive checksum mismatch')
    links = documentation_links(files)
    print('VERIFIED %d files, allowlist, manifest, inner and outer SHA256' % len(files))
    print('VERIFIED %d relative documentation links in archive payload' % links)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'tools/test/.work/bundles/rooftoptv-install.tar.gz')
    parser.add_argument('--apk', type=Path, help='Optional explicit APK; no build credentials are packaged')
    parser.add_argument('--source', type=Path, help='Optional matching source archive for the installed local source link')
    parser.add_argument('--verify', type=Path)
    parser.add_argument('--require-clean', action='store_true', help='Require all packaged sources to match the recorded Git commit')
    args = parser.parse_args()
    if args.verify:
        verify(args.verify)
        return
    if args.require_clean:
        if subprocess.check_output(['git', 'status', '--porcelain', '--untracked-files=normal'], cwd=ROOT):
            raise ValueError('release builds require a clean repository, including Android sources')
        tracked = subprocess.check_output(['git', 'ls-files', '--', *PAYLOAD], cwd=ROOT, text=True).splitlines()
        if set(tracked) != set(PAYLOAD):
            raise ValueError('release sources must all be tracked')
        subprocess.run(['git', 'diff', '--quiet', 'HEAD', '--', *PAYLOAD], cwd=ROOT, check=True)
    entries = {}
    commit = subprocess.run(['git','rev-parse','--verify','HEAD'],cwd=ROOT,text=True,capture_output=True)
    manifest = dict(base_commit=commit.stdout.strip() if commit.returncode==0 else None,
                    snapshot='current working tree; text normalized to LF', files={})
    if args.require_clean:
        manifest['snapshot'] = 'verified Git commit; text normalized to LF'
    supplied = {'rooftoptv.apk': args.apk} if args.apk else {}
    if args.source:
        member = local_source_member((ROOT/'web/config.html').read_bytes())
        if not member or Path(member).name != args.source.name:
            raise ValueError('source archive must match the local Settings source link')
        supplied[member] = args.source
    for name in PAYLOAD + list(supplied):
        source = supplied.get(name, ROOT / name)
        # A clean release uses committed bytes, independent of checkout eol rules.
        # Explicit APK bytes remain external and are recorded exactly as supplied.
        raw = (subprocess.check_output(['git', 'show', 'HEAD:' + name], cwd=ROOT)
               if args.require_clean and name not in supplied else source.read_bytes())
        text_file = Path(name).suffix.lower() in TEXT_SUFFIXES or Path(name).name in TEXT_NAMES
        data = raw.replace(b'\r\n', b'\n') if text_file else raw
        entries[name] = data
        manifest['files'][name] = dict(source_sha256=sha(raw), bundled_sha256=sha(data))
    entries['MANIFEST.json'] = (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()
    entries['SHA256SUMS'] = ''.join(sha(data) + '  ' + name + '\n' for name, data in sorted(entries.items())).encode()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('wb') as stream, gzip.GzipFile(filename='', mode='wb', fileobj=stream, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode='w') as tar:
            for name, data in sorted(entries.items()):
                info = tarfile.TarInfo(PREFIX + '/' + name)
                info.size = len(data)
                info.mode = 0o755 if name.endswith('.sh') else 0o644
                info.uid = info.gid = info.mtime = 0
                tar.addfile(info, io.BytesIO(data))
    digest = sha(args.output.read_bytes())
    args.output.with_name(args.output.name + '.sha256').write_bytes((digest + '  ' + args.output.name + '\n').encode())
    verify(args.output)
    print(str(args.output))
    print('SHA256 ' + digest)


if __name__ == '__main__':
    main()
