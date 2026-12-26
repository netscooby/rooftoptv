"""Privacy gates reject synthetic leaks without revealing their values in logs."""
import importlib.util
import gzip
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('privacy_fixture', ROOT/'tools/privacy_check.py')
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)


class PrivacyTests(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix', 'POSIX Git hook execution')
    def test_push_hook_blocks_private_refs_and_unreferenced_private_objects(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args, input=None):
                return subprocess.check_output(['git', *args], cwd=root, input=input, stderr=subprocess.PIPE)
            git('init', '-q'); git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            git('config', 'privacy.python', p.sys.executable)
            (root/'tools').mkdir()
            (root/'tools/privacy_check.py').write_bytes((ROOT/'tools/privacy_check.py').read_bytes())
            (root/'README.md').write_text('Public synthetic fixture')
            git('add', 'README.md'); git('commit', '-qm', 'Fixture initial')
            clean = git('rev-parse', 'HEAD').decode().strip()
            hook = ['bash', str(ROOT/'.githooks/pre-push')]
            denied = subprocess.run(hook, cwd=root, input=f'HEAD {clean} refs/codex/private {"0"*40}\n', capture_output=True, text=True)
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn('only branch/tag', denied.stderr)
            blob = git('hash-object', '-w', '--stdin', input=('10.'+'77.66.55').encode()).decode().strip()
            tree = git('mktree', input=f'100644 blob {blob}\tprivate.txt\n'.encode()).decode().strip()
            denied = subprocess.run(hook, cwd=root, input=f'HEAD {tree} refs/tags/raw-fixture {"0"*40}\n', capture_output=True, text=True)
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn('private-network-address', denied.stdout)

    def test_private_data_rules(self):
        cases = [
            ('private-user-path', 'C:' + '/Users/' + 'synthetic-person/work'),
            ('private-user-path', '/' + 'home/' + 'synthetic-person/work'),
            ('local-workspace-path', 'Q:' + '/Codex/' + 'example'),
            ('local-workspace-path', 'Q:' + '/ArbitraryWorkspace/' + 'example'),
            ('local-workspace-path', '/mnt/' + 'q/' + 'Codex/' + 'example'),
            ('local-workspace-path', '/MNT/' + 'r/' + 'Signing/' + 'example'),
            ('deployment-alias', 'media' + '-staging'),
            ('private-network-address', '10.' + '77.66.55'),
            ('recording-history-id', '20260101' + '-1234' + '-5_1'),
            ('private-key', '-----BEGIN ' + 'PRIVATE KEY-----'),
            ('access-token', 'ghp_' + 'a'*40),
            ('encoded-keystore', '01000000' + 'd08c9ddf' + 'a'*100),
        ]
        for rule, value in cases:
            with self.subTest(rule=rule):
                scanner = p.Scanner()
                scanner.scan('fixture.txt', value.encode())
                self.assertIn(rule, [f['rule'] for f in scanner.findings])

    def test_portable_examples_and_public_identity_are_allowed(self):
        scanner = p.Scanner()
        scanner.scan('fixture.md', b'http://192.0.2.10:8108 ADMIN@SERVER <USER_HOME> <EXTERNAL_SIGNING_DIRECTORY>\n'
                     b'contributors@rooftoptv.invalid com.netscooby.rooftoptv identity/home/shell\n')
        self.assertEqual(scanner.findings, [])

    def test_incidental_binary_and_javascript_path_tokens_are_not_workspace_paths(self):
        scanner = p.Scanner()
        scanner.scan('fixture.bin', b'\x00r:/ab/\xff\nconst value = x:/[a-z]/;')
        self.assertEqual(scanner.findings, [])

    def test_private_denylist_and_utf16(self):
        scanner = p.Scanner(['synthetic-confidential-host'])
        scanner.scan('fixture.bin', 'SYNTHETIC-CONFIDENTIAL-HOST'.encode('utf-16-le'))
        self.assertIn('private-local-identifier', [f['rule'] for f in scanner.findings])

    def test_concrete_ssh_target_is_blocked_and_placeholders_are_allowed(self):
        scanner = p.Scanner()
        scanner.scan('fixture.txt', ('ssh '+'operator@synthetic-personal-host').encode())
        self.assertIn('concrete-ssh-target', [f['rule'] for f in scanner.findings])
        scanner = p.Scanner()
        scanner.scan('fixture.txt', b'ssh ADMIN@SERVER\nssh -L 18108:127.0.0.1:8108 ADMIN@SERVER\nssh admin@host.example')
        self.assertEqual(scanner.findings, [])

    def test_json_denylist_blocks_local_identifier_without_raw_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = Path(temporary)/'fixture.txt'
            fixture.write_text('synthetic-confidential-host')
            result = subprocess.run([p.sys.executable, str(ROOT/'tools/privacy_check.py'), '--archive', str(fixture)],
                                    env={**p.os.environ, 'ROOFTOPTV_PRIVACY_DENYLIST_JSON':'["synthetic-confidential-host"]'},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn('private-local-identifier', result.stdout)
            self.assertNotIn('synthetic-confidential-host', result.stdout+result.stderr)
            for invalid in ('{"bad":"synthetic-confidential-host"}', '[42]'):
                result = subprocess.run([p.sys.executable, str(ROOT/'tools/privacy_check.py'), '--archive', str(fixture)],
                                        env={**p.os.environ, 'ROOFTOPTV_PRIVACY_DENYLIST_JSON':invalid}, capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn('synthetic-confidential-host', result.stdout+result.stderr)

    def test_nested_source_apk_and_installer_contents(self):
        apk = io.BytesIO()
        with zipfile.ZipFile(apk, 'w') as archive:
            archive.writestr('classes.dex', ('prefix 10.'+'77.66.55 suffix').encode())
        installer = io.BytesIO()
        with tarfile.open(fileobj=installer, mode='w:gz') as archive:
            info = tarfile.TarInfo('fixture.apk'); info.size = len(apk.getvalue())
            archive.addfile(info, io.BytesIO(apk.getvalue()))
        scanner = p.Scanner()
        scanner.scan('installer.tar.gz', installer.getvalue())
        self.assertIn('private-network-address', [f['rule'] for f in scanner.findings])
        self.assertEqual(scanner.items, 3)

    def test_secret_filename_and_archive_limits_fail_closed(self):
        scanner = p.Scanner()
        scanner.scan('nested/password.dpapi', b'fixture')
        self.assertIn('private-file-name', [f['rule'] for f in scanner.findings])
        with self.assertRaises(ValueError):
            scanner.scan('invalid.apk', b'not an inspectable APK')
        with self.assertRaises(ValueError):
            scanner.scan('too-deep', b'fixture', depth=9)

    def test_private_member_names_at_archive_roots_and_nested_paths(self):
        for member in ('.env', 'nested/.env', '.env.local', 'password.dpapi', 'identity.p12', '.env.secret.env.example'):
            for kind in ('zip', 'tar'):
                with self.subTest(member=member, kind=kind):
                    stream = io.BytesIO()
                    if kind == 'zip':
                        with zipfile.ZipFile(stream, 'w') as archive:
                            archive.writestr(member, b'synthetic harmless contents')
                        name = 'fixture.zip'
                    else:
                        with tarfile.open(fileobj=stream, mode='w:gz') as archive:
                            info = tarfile.TarInfo(member); info.size = 7
                            archive.addfile(info, io.BytesIO(b'fixture'))
                        name = 'fixture.tar.gz'
                    scanner = p.Scanner()
                    scanner.scan(name, stream.getvalue())
                    self.assertIn('private-file-name', [f['rule'] for f in scanner.findings])
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('.env.example', b'SYNTHETIC_PLACEHOLDER=')
        scanner = p.Scanner(); scanner.scan('fixture.zip', stream.getvalue())
        self.assertEqual(scanner.findings, [])

    def test_nested_archive_root_and_link_targets_are_checked(self):
        inner = io.BytesIO()
        with zipfile.ZipFile(inner, 'w') as archive:
            archive.writestr('.env', b'synthetic harmless contents')
        outer = io.BytesIO()
        with zipfile.ZipFile(outer, 'w') as archive:
            archive.writestr('inner.zip', inner.getvalue())
        scanner = p.Scanner(); scanner.scan('outer.zip', outer.getvalue())
        self.assertIn('private-file-name', [f['rule'] for f in scanner.findings])
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w:gz') as archive:
            info = tarfile.TarInfo('safe-link'); info.type = tarfile.SYMTYPE; info.linkname = '.env'
            archive.addfile(info)
        scanner = p.Scanner(); scanner.scan('fixture.tar.gz', stream.getvalue())
        self.assertIn('private-file-name', [f['rule'] for f in scanner.findings])

    def test_git_identity_domains_do_not_require_a_private_denylist(self):
        for kind, fields in (('commit', ('author', 'committer')), ('tag', ('tagger',))):
            for unsafe in fields:
                for email in ('fixture@synthetic-mail.test', '12345+fixture@users.noreply.github.com', 'fixture@@example.invalid', 'fixture@invalid..invalid'):
                    headers = [f'{field} Fixture <' + (email if field == unsafe else 'fixture@example.invalid') + '> 1 +0000' for field in fields]
                    scanner = p.Scanner(); scanner.metadata('fixture', kind, ('\n'.join(headers)+'\n\nFixture message').encode())
                    self.assertIn('non-placeholder-git-email', [f['rule'] for f in scanner.findings])
            for email in ('fixture@example.invalid', 'fixture@project.example', 'fixture@example.org', 'noreply@github.com'):
                scanner = p.Scanner(); scanner.metadata('fixture', kind, ('\n'.join(f'{field} Fixture <{email}> 1 +0000' for field in fields)+'\n\nFixture message').encode())
                self.assertEqual(scanner.findings, [])
            scanner = p.Scanner(); scanner.metadata('fixture', kind, b'malformed\n\nFixture message')
            self.assertIn('invalid-git-identity', [f['rule'] for f in scanner.findings])

    def test_history_checks_author_committer_and_tagger_emails(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.PIPE)
            git('init', '-q'); git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@synthetic-mail.test')
            (root/'fixture.txt').write_text('Synthetic fixture')
            git('add', '.'); git('commit', '-qm', 'Synthetic metadata fixture')
            git('tag', '-a', 'fixture', '-m', 'Synthetic metadata fixture')
            scanner = p.Scanner(); p.scan_history(scanner, cwd=root)
            self.assertEqual(sum(f['rule'] == 'non-placeholder-git-email' for f in scanner.findings), 3)

    def test_history_scans_deleted_and_renamed_shared_blob_paths(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.PIPE)
            git('init', '-q'); git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            for name in ('README.txt', '.env'):
                (root/name).write_text('Public synthetic shared contents')
            git('add', '-f', 'README.txt', '.env'); git('commit', '-qm', 'Synthetic shared blob')
            git('rm', '-q', '.env'); git('commit', '-qm', 'Remove synthetic private filename')
            git('mv', 'README.txt', '.env.local'); git('commit', '-qm', 'Rename shared blob privately')
            git('mv', '.env.local', 'README.txt'); git('commit', '-qm', 'Restore public filename')
            scanner = p.Scanner(); p.scan_history(scanner, cwd=root)
            findings = [f for f in scanner.findings if f['rule'] == 'private-file-name']
            self.assertTrue(any(f['location'].endswith('.env') for f in findings))
            self.assertTrue(any(f['location'].endswith('.env.local') for f in findings))

    def test_raw_tree_and_reused_subtree_paths_are_scanned(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.PIPE)
            git('init', '-q')
            for name in ('README.txt', 'nested/.env', 'public/fixture.txt', 'synthetic-confidential-parent/fixture.txt'):
                path = root/name; path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('Public synthetic shared contents')
            git('add', '-f', '.'); tree = git('write-tree').decode().strip()
            scanner = p.Scanner(['synthetic-confidential-parent/fixture.txt'])
            p.scan_history(scanner, refs=[tree], cwd=root)
            rules = [f['rule'] for f in scanner.findings]
            self.assertIn('private-file-name', rules)
            self.assertIn('private-local-identifier', rules)

    def test_tar_global_member_pax_and_owner_metadata_are_scanned(self):
        marker = '10.' + '77.66.55'
        for field in ('global-pax', 'member-pax', 'pax-key', 'uname', 'gname'):
            for mode in ('w:gz', 'w'):
                with self.subTest(field=field, mode=mode):
                    stream = io.BytesIO()
                    headers = {'comment':marker} if field == 'global-pax' else {}
                    with tarfile.open(fileobj=stream, mode=mode, format=tarfile.PAX_FORMAT, pax_headers=headers) as archive:
                        info = tarfile.TarInfo('fixture.txt'); info.size = 7
                        if field == 'member-pax': info.pax_headers = {'comment':marker}
                        if field == 'pax-key': info.pax_headers = {marker:'public synthetic value'}
                        if field == 'uname': info.uname = marker
                        if field == 'gname': info.gname = marker
                        archive.addfile(info, io.BytesIO(b'fixture'))
                    scanner = p.Scanner(); scanner.scan('fixture.tar.gz' if mode == 'w:gz' else 'fixture.tar', stream.getvalue())
                    self.assertIn('private-network-address', [f['rule'] for f in scanner.findings])

    def test_overridden_raw_pax_records_are_not_hidden_by_normalization(self):
        def record(key, value):
            body = (key+'='+value+'\n').encode()
            length = len(body)+2
            while len(str(length))+1+len(body) != length:
                length = len(str(length))+1+len(body)
            return str(length).encode()+b' '+body
        records = record('comment', '10.'+'77.66.55') + record('comment', 'Public synthetic fixture')
        header = tarfile.TarInfo('pax-header'); header.type = tarfile.XGLTYPE; header.size = len(records)
        member = tarfile.TarInfo('fixture.txt'); member.size = 7
        raw = (header.tobuf(format=tarfile.USTAR_FORMAT) + records + b'\0'*(-len(records)%512) +
               member.tobuf(format=tarfile.USTAR_FORMAT) + b'fixture' + b'\0'*(512-7) + b'\0'*1024)
        data = gzip.compress(raw, mtime=0)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            self.assertEqual(archive.pax_headers['comment'], 'Public synthetic fixture')
        scanner = p.Scanner(); scanner.scan('fixture.tar.gz', data)
        self.assertIn('private-network-address', [f['rule'] for f in scanner.findings])

    def test_tar_public_metadata_and_expansion_limits(self):
        def fixture(comment):
            stream = io.BytesIO()
            with tarfile.open(fileobj=stream, mode='w:gz', format=tarfile.PAX_FORMAT, pax_headers={'comment':comment}) as archive:
                info = tarfile.TarInfo('fixture.txt'); info.size = 7
                info.uname = info.gname = 'fixture'
                archive.addfile(info, io.BytesIO(b'fixture'))
            return stream.getvalue()
        scanner = p.Scanner(); scanner.scan('fixture.tar.gz', fixture('Public synthetic fixture'))
        self.assertEqual(scanner.findings, [])
        data = fixture('x'*8192)
        with patch.object(p, 'MAX_MEMBER', 1024), self.assertRaisesRegex(ValueError, 'metadata inspection limit'):
            p.Scanner().scan('fixture.tar.gz', data)
        with patch.object(p, 'MAX_EXPANDED', 1000), self.assertRaisesRegex(ValueError, 'metadata inspection limit'):
            p.Scanner().scan('fixture.tar.gz', fixture('Public synthetic fixture'))

    def test_history_includes_deleted_files_and_annotated_tag_messages(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.PIPE)
            git('init', '-q')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            (root/'old.txt').write_text('10.'+'77.66.55')
            git('add', '.'); git('commit', '-qm', 'Fixture initial')
            git('rm', '-q', 'old.txt'); git('commit', '-qm', 'Fixture removed')
            git('tag', '-a', 'fixture', '-m', 'Private marker: media'+'-staging')
            scanner = p.Scanner()
            p.scan_history(scanner, cwd=root)
            rules = [f['rule'] for f in scanner.findings]
            self.assertIn('private-network-address', rules)
            self.assertIn('deployment-alias', rules)


if __name__ == '__main__':
    unittest.main()
