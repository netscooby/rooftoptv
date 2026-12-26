"""Check tracked content, Git history and release archives without logging values.

Heuristics supplement manual review; they do not prove absence of private data.
Use ROOFTOPTV_PRIVACY_DENYLIST for an ignored JSON list of private local identifiers.
Only rule names, counts and opaque location IDs are printed, including on failure.
"""
import argparse
import gzip
import hashlib
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MAX_MEMBER = 256 * 1024 * 1024
MAX_EXPANDED = 1024 * 1024 * 1024
RULES = {
    'private-user-path': re.compile(r'(?i)(?:[a-z]:[/\\]Users[/\\](?!<|PUBLIC\b|DEFAULT\b)[^/\\\s]+|(?<![\w])/(?:home|Users)/[a-z][a-z0-9_.-]+)'),
    'local-workspace-path': re.compile(r'''(?ix)(?:\b[a-z]:[/\\](?!(?:Windows|Program[ ]Files(?:[ ]\(x86\))?|PATH)(?:[/\\]|\b)|<)|(?<!\w)/mnt/[a-z]/(?!<|PATH\b))(?:[a-z][a-z0-9_.\ -]{2,}[/\\])+[a-z0-9_.\ -]{2,}(?=$|[\s"'<>])'''),
    'deployment-alias': re.compile(r'(?i)\b(?:r|tv|media|stream|api)[-_]?(?:dev|test|staging|prod|production)\b'),
    'recording-history-id': re.compile(r'\b20\d{6}-\d{4}-\d+_\d+\b'),
    'private-key': re.compile(r'-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----'),
    'access-token': re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|AKIA[A-Z0-9]{16})\b'),
    'encoded-keystore': re.compile(r'(?i)\b01000000d08c9ddf[0-9a-f]{80,}\b'),
}
IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])')
RFC1918 = tuple(map(ipaddress.ip_network, ('10.'+'0.0.0/8', '172.'+'16.0.0/12', '192.'+'168.0.0/16')))
# Existing UI placeholders and isolated fixtures use these explicitly synthetic
# addresses. Docs should prefer RFC 5737 examples. No real deployment is exempt.
SYNTHETIC_IPS = {'192.168.1.50', '192.168.1.100', '10.0.0.3', '10.0.0.5', '10.0.0.9'}
PRIVATE_NAMES = re.compile(r'(?i)(?:^|/)(?:\.env(?:\..*)?|admin-auth\.json|password\.dpapi|[^/]+\.(?:p12|pfx|jks|keystore)|id_(?:rsa|ed25519|ecdsa|dsa))$')
SSH_TARGET = re.compile(r'\b(?:ssh|sftp)\s+(?:-[A-Za-z]+\s+\S+\s+)*(?:[\w.-]+@)?([\w.-]+)')
PLACEHOLDER_EMAIL_DOMAINS = {'example.com', 'example.net', 'example.org'}
# GitHub creates merge commits with this public automation identity. This is an
# exact exception, not an allowance for personal GitHub noreply addresses.
PUBLIC_AUTOMATION_EMAILS = {'noreply@github.com'}


def git(*args, cwd=ROOT, input=None):
    return subprocess.check_output(['git', *args], cwd=cwd, input=input, stderr=subprocess.PIPE)


class _TarHeaderReader:
    """Inspect decompressed reads while tarfile parses headers/extensions.

    Raw extension reads retain PAX records that tarfile may later override or
    normalize. Member payloads are inspected separately by Scanner.scan().
    """
    def __init__(self, stream, inspect):
        self.stream, self.inspect, self.enabled = stream, inspect, True

    def read(self, size=-1):
        if self.enabled and (size < 0 or size > MAX_MEMBER):
            raise ValueError('Tar metadata inspection limit exceeded')
        offset = self.stream.tell()
        data = self.stream.read(size)
        if self.enabled:
            self.inspect(data, offset)
        return data

    def seek(self, offset, whence=0):
        return self.stream.seek(offset, whence)

    def tell(self):
        return self.stream.tell()


class Scanner:
    def __init__(self, denylist=()):
        self.denylist = tuple(re.compile(r'(?<!\w)' + re.escape(s) + r'(?!\w)', re.I) for s in denylist if s)
        self.findings = []
        self.items = 0
        self.expanded = 0

    def flag(self, name, rule, line=0):
        self.findings.append(dict(location=name, line=line, rule=rule))

    def filename(self, location, member_name):
        normalized = member_name.replace('\\', '/')
        self.text(location + ':name', normalized.encode())
        basename = normalized.rsplit('/', 1)[-1].lower()
        if PRIVATE_NAMES.search(normalized) and basename != '.env.example':
            self.flag(location, 'private-file-name')

    def metadata(self, name, kind, data):
        required = ('author', 'committer') if kind == 'commit' else ('tagger',)
        headers = data.split(b'\n\n', 1)[0].decode('utf-8', 'replace').splitlines()
        for field in required:
            identities = [line for line in headers if line.startswith(field + ' ')]
            if len(identities) != 1:
                self.flag(name, 'invalid-git-identity')
                continue
            match = re.fullmatch(re.escape(field) + r' .+ <([^<>\s]+)> \d+ [+-]\d{4}', identities[0])
            if not match:
                self.flag(name, 'invalid-git-identity')
                continue
            email = match[1].lower()
            local, separator, domain = email.rpartition('@')
            valid = (separator and local and email.count('@') == 1 and
                     re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*', domain))
            allowed = valid and (email in PUBLIC_AUTOMATION_EMAILS or
                                 domain in PLACEHOLDER_EMAIL_DOMAINS or domain.endswith(('.invalid', '.example')))
            if not allowed:
                self.flag(name, 'non-placeholder-git-email')

    def text(self, name, data):
        # UTF-8 replacement preserves ASCII in DEX/native members. Inspect
        # printable UTF-16 runs without interpreting an entire binary as text.
        texts = [data.decode('utf-8', 'replace')]
        if b'\0' in data:
            texts += [m.group().decode('utf-16-le') for m in re.finditer(rb'(?:[\x20-\x7e]\x00){4,}', data)]
            texts += [m.group().decode('utf-16-be') for m in re.finditer(rb'(?:\x00[\x20-\x7e]){4,}', data)]
        for content in texts:
            for number, line in enumerate(content.splitlines(), 1):
                for rule, pattern in RULES.items():
                    if pattern.search(line):
                        self.flag(name, rule, number)
                for candidate in IPV4.findall(line):
                    try:
                        address = ipaddress.ip_address(candidate)
                    except ValueError:
                        continue
                    if candidate not in SYNTHETIC_IPS and any(address in network for network in RFC1918):
                        self.flag(name, 'private-network-address', number)
                if any(pattern.search(line) for pattern in self.denylist):
                    self.flag(name, 'private-local-identifier', number)
                for host in SSH_TARGET.findall(line):
                    if not (host.isupper() or host in ('localhost', '127.0.0.1') or host.startswith('192.0.2.') or host.endswith(('.example', '.invalid'))):
                        self.flag(name, 'concrete-ssh-target', number)

    def scan(self, name, data, depth=0, member_name=None):
        self.items += 1
        self.expanded += len(data)
        if depth > 8 or len(data) > MAX_MEMBER or self.expanded > MAX_EXPANDED:
            raise ValueError('Archive inspection limit exceeded')
        normalized = (member_name if member_name is not None else name).replace('\\', '/')
        # A container label is diagnostic context, not part of the member path.
        # In particular, "archive.zip!.env" must be checked as root ".env".
        self.filename(name, normalized)
        self.text(name, data)
        if zipfile.is_zipfile(io.BytesIO(data)):
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for member in archive.infolist():
                    if member.is_dir():
                        continue
                    if member.file_size > MAX_MEMBER or member.flag_bits & 1:
                        raise ValueError('Oversized or encrypted archive member')
                    self.scan(name + '!' + member.filename, archive.read(member), depth + 1, member.filename)
        elif data.startswith(b'\x1f\x8b') or (len(data) > 262 and data[257:262] == b'ustar'):
            def inspect_header(header, offset):
                self.expanded += len(header)
                if self.expanded > MAX_EXPANDED:
                    raise ValueError('Tar metadata inspection limit exceeded')
                self.text(name + ':tar-header@' + str(offset), header)

            decoded = gzip.GzipFile(fileobj=io.BytesIO(data)) if data.startswith(b'\x1f\x8b') else io.BytesIO(data)
            with decoded:
                reader = _TarHeaderReader(decoded, inspect_header)
                with tarfile.open(fileobj=reader, mode='r:') as archive:
                    for member in archive:
                        # Header reads include owner fields and every raw global/
                        # member PAX record. Avoid scanning payloads twice here.
                        # Also inspect parsed owner/numeric fields separately:
                        # adjacent fixed-width fields need not have delimiters.
                        for field in ('uname', 'gname', 'uid', 'gid', 'mtime', 'devmajor', 'devminor'):
                            value = str(getattr(member, field)).encode('utf-8', 'replace')
                            self.expanded += len(value)
                            if len(value) > MAX_MEMBER or self.expanded > MAX_EXPANDED:
                                raise ValueError('Tar metadata inspection limit exceeded')
                            self.text(name + '!' + member.name + ':tar-' + field, value)
                        reader.enabled = False
                        try:
                            if member.isfile():
                                if member.size > MAX_MEMBER:
                                    raise ValueError('Oversized archive member')
                                self.scan(name + '!' + member.name, archive.extractfile(member).read(), depth + 1, member.name)
                            elif member.issym() or member.islnk():
                                self.filename(name + ':link-name', member.name)
                                self.filename(name + ':link-target', member.linkname)
                        finally:
                            reader.enabled = True
        elif normalized.lower().endswith(('.zip', '.apk', '.jar', '.aar', '.tar', '.tar.gz', '.tgz')):
            raise ValueError('Archive could not be inspected')


def batch_objects(ids, cwd=ROOT):
    ids = list(dict.fromkeys(ids))
    output = io.BytesIO(git('cat-file', '--batch', cwd=cwd, input=('\n'.join(ids)+'\n').encode()))
    for expected in ids:
        header = output.readline().decode().strip().split()
        if len(header) != 3 or header[0] != expected:
            raise ValueError('Git object inventory mismatch')
        data = output.read(int(header[2]))
        if output.read(1) != b'\n':
            raise ValueError('Git object inventory truncated')
        yield expected, header[1], data


def scan_history(scanner, refs=(), cwd=ROOT):
    # App-owned local undo/snapshot trees are private storage, like ignored
    # recovery bundles. They are not distribution refs and must never be pushed.
    # Include HEAD so detached CI checkouts and pending review commits are covered.
    if not refs:
        refs = ['HEAD', *git('for-each-ref', '--format=%(refname)', 'refs/heads', 'refs/tags', 'refs/remotes', cwd=cwd).decode().splitlines()]
    rows = git('rev-list', '--objects', *refs, cwd=cwd).decode().splitlines()
    names = {}
    for row in rows:
        oid, _, name = row.partition(' ')
        names[oid] = name or 'git-metadata'
    # rev-list includes commit messages/authors but not annotated tag messages.
    tags = git('for-each-ref', '--format=%(objectname)', 'refs/tags', cwd=cwd).decode().splitlines()
    objects = list(batch_objects([*names, *tags], cwd))
    trees = {oid: data for oid, kind, data in objects if kind == 'tree'}
    # Each reachable tree is also a valid root for a raw-tree/tag push. Walking
    # (tree, prefix), rather than blobs, preserves every historical path even
    # when identical file contents or subtrees occur at several different paths.
    pending, seen = [(oid, '') for oid in trees], set()
    while pending:
        tree, prefix = pending.pop()
        if (tree, prefix) in seen:
            continue
        seen.add((tree, prefix))
        data, offset, oid_size = trees[tree], 0, len(tree) // 2
        while offset < len(data):
            end = data.index(b'\0', offset)
            mode, entry = data[offset:end].split(b' ', 1)
            start, offset = end + 1, end + 1 + oid_size
            if offset > len(data):
                raise ValueError('Truncated Git tree entry')
            child = data[start:offset].hex()
            path = prefix + entry.decode('utf-8')
            scanner.filename('git-tree:' + tree + ':' + path, path)
            if mode in (b'40000', b'040000'):
                if child not in trees:
                    raise ValueError('Missing reachable Git subtree')
                pending.append((child, path + '/'))
    for oid, kind, data in objects:
        if kind in ('blob', 'commit', 'tag'):
            name = names.get(oid, 'tag-metadata')
            scanner.scan(name, data)
            if kind in ('commit', 'tag'):
                scanner.metadata(name, kind, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--staged', action='store_true', help='scan the entire Git index')
    mode.add_argument('--history', nargs='*', help='scan refs; default covers HEAD, all branches, tags and remotes')
    parser.add_argument('--archive', action='append', type=Path, default=[])
    parser.add_argument('--private-report', type=Path, help='optional report in a verified ignored path')
    args = parser.parse_args()
    try:
        denylist = []
        sources = [os.environ.get('ROOFTOPTV_PRIVACY_DENYLIST_JSON')]
        if os.environ.get('ROOFTOPTV_PRIVACY_DENYLIST'):
            sources.append(Path(os.environ['ROOFTOPTV_PRIVACY_DENYLIST']).read_text())
        for source in filter(None, sources):
            values = json.loads(source)
            if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                raise ValueError('Invalid private denylist')
            denylist.extend(values)
        scanner = Scanner(denylist)
        if args.history is not None:
            scan_history(scanner, args.history)
        elif not args.archive or args.staged:
            for row in git('ls-files', '-s', '-z').split(b'\0'):
                if not row:
                    continue
                metadata, path = row.split(b'\t', 1)
                mode, oid, stage = metadata.split()
                if stage != b'0':
                    raise ValueError('Resolve unmerged files before scanning')
                name = path.decode('utf-8')
                local = ROOT/name
                data = git('cat-file', 'blob', oid.decode()) if args.staged else (os.readlink(local).encode() if mode == b'120000' else local.read_bytes())
                scanner.scan(name, data)
        for archive in args.archive:
            scanner.scan(archive.name, archive.read_bytes())
        # Do not print private filenames, matching values or raw exception text.
        findings = list({(f['location'], f['line'], f['rule']):f for f in scanner.findings}.values())
        if args.private_report:
            report = args.private_report.resolve()
            relative = report.relative_to(ROOT).as_posix()
            git('check-ignore', '--no-index', '-q', relative)
            if relative in git('ls-files', '--', relative).decode().splitlines():
                raise ValueError('Private report path is tracked')
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps(findings, indent=2)+'\n')
        print('Privacy check: %d items inspected; %d findings.' % (scanner.items, len(findings)))
        for finding in findings[:40]:
            opaque = hashlib.sha256(finding['location'].encode()).hexdigest()[:12]
            print('  %s:%s %s' % (opaque, finding['line'], finding['rule']))
        return bool(findings)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError, tarfile.TarError, zipfile.BadZipFile, RuntimeError):
        print('Privacy check could not complete; publication is blocked. Inspect inputs privately.', file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
