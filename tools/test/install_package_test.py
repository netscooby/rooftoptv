"""Full install archive completeness, reproducibility and corruption checks; no installation."""
import contextlib
import importlib.util
import hashlib
import io
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('install_package', ROOT / 'tools/build_install_package.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class PackageTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'tools/test/.work').mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'tools/test/.work', prefix='install-package-')
        self.addCleanup(self.temp.cleanup)
        self.archive = Path(self.temp.name) / 'install.tar.gz'

    def build(self):
        subprocess.run([sys.executable, '-B', str(ROOT / 'tools/build_install_package.py'),
                        '--output', str(self.archive)], check=True, capture_output=True)

    def test_installer_source_files_are_all_allowlisted(self):
        spec = importlib.util.spec_from_file_location('package_preflight', ROOT/'server/preflight.py')
        preflight = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(preflight)
        references = set(preflight.installer_inputs((ROOT/'install.sh').read_text()))
        self.assertTrue(references)
        self.assertFalse(references - set(builder.PAYLOAD), references - set(builder.PAYLOAD))

    def test_full_build_verifies_and_has_linux_modes_and_no_credentials(self):
        self.build()
        with contextlib.redirect_stdout(io.StringIO()):
            builder.verify(self.archive)
        with tarfile.open(self.archive) as tar:
            names = {m.name for m in tar.getmembers()}
            self.assertEqual(names, {builder.PREFIX + '/' + n for n in builder.PAYLOAD + ['MANIFEST.json', 'SHA256SUMS']})
            self.assertEqual(tar.getmember(builder.PREFIX + '/install.sh').mode, 0o755)
            self.assertNotIn(b'\r\n', tar.extractfile(builder.PREFIX + '/install.sh').read())

    def test_rebuilding_identical_tree_is_reproducible(self):
        self.build()
        first = self.archive.read_bytes()
        self.build()
        self.assertEqual(first, self.archive.read_bytes())

    def test_clean_release_uses_git_bytes_across_checkout_line_endings(self):
        repo = Path(self.temp.name) / 'repo'
        repo.mkdir()
        def git(*args):
            return subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True)
        git('init')
        git('config', 'core.autocrlf', 'false')
        (repo / '.gitattributes').write_bytes(b'*.md text\n')
        document = repo / 'README.md'
        document.write_bytes(b'# Release\n\nSame committed text.\n')
        git('add', '.')
        git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
            'commit', '-m', 'Fixture')
        # Outputs stay outside the temporary repository's clean-tree boundary.
        with patch.object(builder, 'ROOT', repo), patch.object(builder, 'PAYLOAD', ['README.md']), \
                patch.object(sys, 'argv', ['builder', '--require-clean', '--output', str(self.archive)]), \
                contextlib.redirect_stdout(io.StringIO()):
            builder.main()
            first = self.archive.read_bytes()
            git('config', 'core.autocrlf', 'true')
            document.unlink()
            git('checkout', '--', 'README.md')
            self.assertIn(b'\r\n', document.read_bytes())
            builder.main()
            self.assertEqual(first, self.archive.read_bytes())
            (repo / 'unreviewed.txt').write_text('Untracked source')
            with self.assertRaisesRegex(ValueError, 'clean repository'):
                builder.main()

    def test_fresh_extraction_contains_standalone_docs_without_internal_history(self):
        self.build()
        extracted=Path(self.temp.name)/'fresh'
        extracted.mkdir()
        with tarfile.open(self.archive) as tar:
            for member in tar.getmembers():
                target=extracted/member.name
                target.parent.mkdir(parents=True,exist_ok=True)
                target.write_bytes(tar.extractfile(member).read())
        root=extracted/builder.PREFIX
        files={p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}
        self.assertGreater(builder.documentation_links(files),20)
        for internal in ('ROOFTOPTV_RUNBOOK', 'BETA_TESTING', 'FRESH_INSTALL_TEST',
                         'SECURITY_REVIEW', 'HDHOMERUN_TOOLS_REVIEW'):
            self.assertNotIn('docs/'+internal+'.md',files)
        self.assertFalse(any(name.startswith('docs/private/') for name in files))
        self.assertNotIn('docker/ROOTLESS.md', files)
        self.assertNotIn('tools/HDHOMERUN_POC.md', files)
        images = set()
        for guide, count in (('FEATURES', 10), ('WEB_TOOLS', 4)):
            name = 'docs/'+guide+'.md'
            self.assertIn(name, files)
            references = re.findall(r'!\[[^\]]*\]\((images/[^)]+\.png)\)', files[name].decode())
            self.assertEqual(len(references), count)
            images.update('docs/'+reference for reference in references)
        self.assertEqual(images, {name for name in builder.PAYLOAD if name.endswith('.png')})
        for name in sorted(images):
            with self.subTest(image=name):
                self.assertIn(name, files)
                self.assertTrue(files[name].startswith(b'\x89PNG\r\n\x1a\n'),
                                'packaged screenshot has no valid PNG signature')
                self.assertEqual(hashlib.sha256(files[name]).digest(),
                                 hashlib.sha256((ROOT/name).read_bytes()).digest())
        self.assertNotIn('rooftoptv.apk',files)
        self.assertFalse(any(name.startswith('server/epg/') for name in files))
        self.assertFalse(any(n.startswith('docs/upstream/') for n in files))
        for name in ('INSTALL','USAGE','MAINTENANCE','SETTINGS'):
            self.assertIn('docs/'+name+'.md',files)
        for name in ('docs/VERIFICATION.md', 'docs/RELEASE_NOTES.md', 'android/README.md', 'server/fetch-apk.sh'):
            self.assertNotIn(name, files)
        for name in ('docs/EPG.md', 'tools/epg/setup-epg-host.sh',
                     'tools/epg/setup_epg.py', 'tools/epg/epg.py', 'tools/epg/configure.py'):
            self.assertIn(name, files)
        # Resolve the setup helper's sibling import from a fresh distribution,
        # with no checkout-relative imports or installation side effects.
        help_result = subprocess.run([sys.executable, '-B', str(root/'tools/epg/setup_epg.py'), '--help'],
                                     cwd=self.temp.name, check=True, capture_output=True, text=True)
        self.assertIn('--mode {local,host,pull}', help_result.stdout)
        for tool in ('hdhr_signal_scan.py', 'hdhr_tuner_monitor.py'):
            result = subprocess.run([sys.executable, '-B', str(root/'tools/hdhr'/tool), '--help'],
                                    cwd=self.temp.name, check=True, capture_output=True, text=True)
            self.assertIn('host', result.stdout)
        for name in ('tools/hdhr/README.md', 'tools/hdhr/hdhr_common.py'):
            self.assertIn(name, files)

    def test_missing_documentation_file_and_heading_are_rejected(self):
        for link in ('missing.md','other.md#missing','../../outside.md'):
            with self.subTest(link=link),self.assertRaisesRegex(ValueError,'broken documentation'):
                builder.documentation_links({'README.md':('[bad]('+link+')').encode(),'other.md':b'# Exists\n'})

    def test_package_verification_rejects_missing_image_with_valid_checksums(self):
        root = Path(self.temp.name)/'broken-docs'
        root.mkdir()
        (root/'README.md').write_bytes(b'# Guide\n\n![Missing image](images/missing.png)\n')
        with patch.object(builder, 'ROOT', root), patch.object(builder, 'PAYLOAD', ['README.md']), \
                patch.object(sys, 'argv', ['builder', '--output', str(self.archive)]):
            with self.assertRaisesRegex(ValueError, 'broken documentation link'):
                builder.main()
            with self.assertRaisesRegex(ValueError, 'broken documentation link'):
                builder.verify(self.archive)

    def test_only_known_text_is_normalized_and_unknown_binary_is_preserved(self):
        root = Path(self.temp.name)/'binary-payload'
        root.mkdir()
        text = b'# Package\r\n\r\nText content.\r\n'
        binary = b'\x00\xff\r\nOpaque payload\r\n\x1a\x00'
        (root/'README.md').write_bytes(text)
        (root/'opaque.asset').write_bytes(binary)
        with patch.object(builder, 'ROOT', root), \
                patch.object(builder, 'PAYLOAD', ['README.md', 'opaque.asset']), \
                patch.object(sys, 'argv', ['builder', '--output', str(self.archive)]), \
                contextlib.redirect_stdout(io.StringIO()):
            builder.main()
            builder.verify(self.archive)
        with tarfile.open(self.archive) as tar:
            self.assertEqual(tar.extractfile(builder.PREFIX+'/README.md').read(), text.replace(b'\r\n', b'\n'))
            actual = tar.extractfile(builder.PREFIX+'/opaque.asset').read()
            self.assertEqual(actual, binary)
            manifest = json.load(tar.extractfile(builder.PREFIX+'/MANIFEST.json'))
            self.assertEqual(manifest['files']['opaque.asset']['source_sha256'], hashlib.sha256(binary).hexdigest())
            self.assertEqual(manifest['files']['opaque.asset']['bundled_sha256'], hashlib.sha256(binary).hexdigest())

    def test_package_can_include_exact_explicit_apk(self):
        apk=Path(self.temp.name)/'expected.apk'
        apk.write_bytes(b'APK fixture bytes\r\n\x00\xff')
        subprocess.run([sys.executable,'-B',str(ROOT/'tools/build_install_package.py'),'--output',str(self.archive),'--apk',str(apk)],check=True,capture_output=True)
        with tarfile.open(self.archive) as tar:
            self.assertEqual(tar.extractfile(builder.PREFIX+'/rooftoptv.apk').read(),apk.read_bytes())

    def test_matching_source_archive_is_embedded_without_changing_bytes(self):
        root=Path(self.temp.name)/'with-source'
        (root/'web').mkdir(parents=True)
        name='rooftoptv-source-example.tar.gz'
        (root/'web/config.html').write_text('<a href="/'+name+'">Source</a>')
        source=Path(self.temp.name)/name
        with tarfile.open(source,'w:gz') as archive:
            data=b'# Example source\r\n'
            member=tarfile.TarInfo('source/README.md');member.size=len(data)
            archive.addfile(member,io.BytesIO(data))
        with patch.object(builder,'ROOT',root), patch.object(builder,'PAYLOAD',['web/config.html']), \
                patch.object(sys,'argv',['builder','--source',str(source),'--output',str(self.archive)]), \
                contextlib.redirect_stdout(io.StringIO()):
            builder.main()
            builder.verify(self.archive)
        with tarfile.open(self.archive) as archive:
            self.assertEqual(archive.extractfile(builder.PREFIX+'/web/'+name).read(),source.read_bytes())

    def test_source_archive_must_match_the_advertised_local_filename(self):
        root=Path(self.temp.name)/'wrong-source'
        (root/'web').mkdir(parents=True)
        (root/'web/config.html').write_text('<a href="/rooftoptv-source-example.tar.gz">Source</a>')
        with patch.object(builder,'ROOT',root), patch.object(builder,'PAYLOAD',['web/config.html']), \
                patch.object(sys,'argv',['builder','--source',str(root/'wrong.tar.gz'),'--output',str(self.archive)]):
            with self.assertRaisesRegex(ValueError,'must match the local Settings source link'):
                builder.main()

    def test_changed_payload_is_rejected(self):
        self.build()
        with tarfile.open(self.archive) as tar:
            entries = [(m, tar.extractfile(m).read()) for m in tar.getmembers()]
        with tarfile.open(self.archive, 'w:gz') as tar:
            for member, data in entries:
                if member.name.endswith('/web/index.html'):
                    data += b'changed'
                    member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
        with self.assertRaisesRegex(ValueError, 'manifest mismatch'):
            builder.verify(self.archive)

    def test_missing_gpu_reports_software_configuration_without_failure(self):
        spec = importlib.util.spec_from_file_location('install_support', ROOT / 'server/install-support.py')
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        config = Path(self.temp.name) / 'config.json'
        config.write_text(json.dumps({'use_vaapi': False, 'hls_dir': self.temp.name}))
        output = io.StringIO()
        def ffmpeg(args, **kwargs):
            return SimpleNamespace(returncode=0 if 'libx264' in args else 1)
        with patch.object(helper.subprocess, 'run', side_effect=ffmpeg), contextlib.redirect_stdout(output):
            helper.probe(config)
        self.assertIn('software=True VAAPI=False', output.getvalue())
        self.assertIn('software selected; encode probe passed', output.getvalue())

    def test_missing_gpu_does_not_claim_software_is_configured_when_vaapi_selected(self):
        spec = importlib.util.spec_from_file_location('install_support', ROOT / 'server/install-support.py')
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        config = Path(self.temp.name) / 'config.json'
        config.write_text(json.dumps({'use_vaapi': True, 'hls_dir': self.temp.name}))
        output = io.StringIO()
        with patch.object(helper.subprocess, 'run', return_value=SimpleNamespace(returncode=1)), contextlib.redirect_stdout(output):
            helper.probe(config)
        self.assertIn('NOT usable until GPU access works or use_vaapi=false', output.getvalue())

    def streaming_check(self, hosts, resolver):
        spec = importlib.util.spec_from_file_location('names_support', ROOT / 'server/install-support.py')
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        response = io.BytesIO(json.dumps([{'URL': 'http://' + h + ':5004/auto/v5.1'} for h in hosts]).encode())
        output = io.StringIO()
        runtime = SimpleNamespace(tuner_url=lambda p: 'http://192.0.2.1' + p)
        with patch.object(helper, 'server', return_value=runtime), \
                patch.object(helper.urllib.request, 'urlopen', return_value=response) as fetch, \
                patch.object(helper.socket, 'getaddrinfo', side_effect=resolver) as lookup, \
                contextlib.redirect_stdout(output):
            status = helper.streaming_names(Path('unused'))
        fetch.assert_called_once_with('http://192.0.2.1/lineup.json', timeout=8)
        self.assertEqual(lookup.call_count, len(set(hosts)))
        return status, output.getvalue()

    def test_streaming_check_uses_every_advertised_host_not_tuner_host(self):
        seen = []
        def resolver(host, *args, **kwargs):
            seen.append(host)
            if host == 'hdhr-a1b2c3d4.local':
                raise socket.gaierror('unresolved')
            return [('address',)]
        status, output = self.streaming_check(['hdhr-a1b2c3d4.local', '192.0.2.2', 'hdhr-a1b2c3d4.local'], resolver)
        self.assertEqual(status, 2)
        self.assertEqual(set(seen), {'hdhr-a1b2c3d4.local', '192.0.2.2'})
        self.assertIn('sudo -u rooftoptv getent ahosts', output)
        self.assertIn('mDNS reflection', output)

    def test_working_streaming_dns_passes_without_mdns_request(self):
        status, output = self.streaming_check(['hdhr-a1b2c3d4.local'], lambda *a, **k: [('address',)])
        self.assertEqual(status, 0)
        self.assertNotIn('avahi', output)

    def test_nonlocal_failure_requests_dns_diagnosis(self):
        def resolver(*args, **kwargs):
            raise socket.gaierror('unresolved')
        status, output = self.streaming_check(['tuner.example'], resolver)
        self.assertEqual(status, 1)
        self.assertIn('DNS or /etc/hosts mapping', output)

    def test_unresolved_local_tuner_host_can_bootstrap_mdns_before_lineup_fetch(self):
        spec = importlib.util.spec_from_file_location('names_bootstrap', ROOT / 'server/install-support.py')
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        runtime = SimpleNamespace(tuner_url=lambda p: 'http://hdhomerun.local' + p,
                                  cfg={'tuner_host': 'hdhomerun.local'})
        output = io.StringIO()
        with patch.object(helper, 'server', return_value=runtime), \
                patch.object(helper.urllib.request, 'urlopen', side_effect=OSError('unreachable')), \
                patch.object(helper.socket, 'getaddrinfo', side_effect=socket.gaierror('unresolved')), \
                contextlib.redirect_stdout(output):
            self.assertEqual(helper.streaming_names(Path('unused')), 2)
        self.assertIn('recheck the actual advertised lineup hostnames', output.getvalue())


if __name__ == '__main__':
    unittest.main()
