"""Distribution inputs, repeat builds and failed publication are isolated fixtures."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import shutil
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'tools'))
spec = importlib.util.spec_from_file_location('docker_package_fixture', ROOT/'tools/build_docker_package.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


@unittest.skipUnless(shutil.which('git'), 'Git required for committed-source packaging fixture')
class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)/'source'
        self.repo.mkdir()
        self.git('init')
        self.git('config', 'core.autocrlf', 'false')
        for name in ['docker/Dockerfile', 'server/server.py', 'web/config.html', 'LICENSE', 'NOTICE', 'docs/ATTRIBUTION.md', 'README.md', 'SECURITY.md']:
            p = self.repo/name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('Synthetic committed source\n')
        gradle = self.repo/'android/app/build.gradle.kts'
        gradle.parent.mkdir(parents=True)
        gradle.write_text('versionName = "0.2.1-beta"\n')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'Synthetic fixture')
        self.output = self.repo/'review.tar.gz'
        self.context = patch.multiple(builder, ROOT=self.repo, DOCKER=['Dockerfile'], PAYLOAD=['server/server.py', 'web/config.html'])
        self.context.start()
        self.addCleanup(self.context.stop)

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, stderr=subprocess.DEVNULL)

    def build(self, release_tag=None):
        with contextlib.redirect_stdout(io.StringIO()), patch.object(builder, 'privacy_check') as gate:
            builder.build(self.output, release_tag=release_tag)
            gate.assert_called_once()
        return self.output.read_bytes()

    def test_repeat_build_excludes_untracked_files_and_prior_sidecar(self):
        (self.repo/'untracked.txt').write_text('Synthetic excluded marker')
        first = self.build()
        self.assertEqual(self.build(), first)
        self.assertNotIn(b'\r', self.output.with_name(self.output.name+'.sha256').read_bytes())
        with tarfile.open(self.output) as t:
            nested = t.extractfile(builder.PREFIX+'/payload/web/'+builder.SOURCE_NAME).read()
        with tarfile.open(fileobj=io.BytesIO(nested)) as t:
            names = [m.name for m in t]
        self.assertFalse(any('untracked.txt' in name or 'review.tar.gz' in name for name in names))

    def test_dirty_tracked_file_is_rejected_without_replacing_output(self):
        self.build()
        original = self.output.read_bytes()
        (self.repo/'NOTICE').write_text('Synthetic uncommitted change')
        with self.assertRaisesRegex(ValueError, 'match HEAD'):
            builder.build(self.output)
        self.assertEqual(self.output.read_bytes(), original)

    def test_failed_privacy_gate_leaves_no_new_archive_or_checksum(self):
        with patch.object(builder, 'privacy_check', side_effect=ValueError('Synthetic rejection')), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'Synthetic rejection'):
                builder.build(self.output)
        self.assertFalse(self.output.exists())
        self.assertFalse(self.output.with_name(self.output.name+'.sha256').exists())

    def test_failed_privacy_gate_preserves_existing_output(self):
        self.build()
        original = self.output.read_bytes()
        checksum = self.output.with_name(self.output.name+'.sha256').read_bytes()
        with patch.object(builder, 'privacy_check', side_effect=ValueError('Synthetic rejection')), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'Synthetic rejection'):
                builder.build(self.output)
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(self.output.with_name(self.output.name+'.sha256').read_bytes(), checksum)

    def test_failed_verification_preserves_existing_archive_and_checksum(self):
        self.build()
        before = (self.output.read_bytes(), self.output.with_name(self.output.name+'.sha256').read_bytes())
        with patch.object(builder, 'verify', side_effect=ValueError('Synthetic verification failure')):
            with self.assertRaisesRegex(ValueError, 'Synthetic verification failure'):
                builder.build(self.output)
        self.assertEqual((self.output.read_bytes(), self.output.with_name(self.output.name+'.sha256').read_bytes()), before)

    def tag_release(self, tag='v0.2.1-beta'):
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'tag', '-a', tag, '-m', 'Synthetic release')

    def test_default_build_is_development_even_on_tagged_checkout(self):
        self.tag_release()
        self.build()
        builder.verify(self.output)
        with self.assertRaisesRegex(ValueError, 'release package is required'):
            builder.verify(self.output, require_release=True)
        with tarfile.open(self.output) as archive:
            manifest = json.load(archive.extractfile(builder.PREFIX+'/MANIFEST.json'))
            self.assertIs(manifest['development'], True)
            self.assertIs(manifest['release'], False)

    def test_release_requires_matching_annotated_tag_at_head(self):
        tag = 'v0.2.1-beta'
        with self.assertRaisesRegex(ValueError, 'annotated'):
            self.build(tag)
        self.git('tag', tag)
        with self.assertRaisesRegex(ValueError, 'annotated'):
            self.build(tag)
        self.git('tag', '-d', tag)
        self.tag_release('v9.1.0')
        with self.assertRaisesRegex(ValueError, 'version'):
            self.build('v9.1.0')
        self.tag_release()
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '--allow-empty', '-m', 'Synthetic later revision')
        with self.assertRaisesRegex(ValueError, 'HEAD'):
            self.build(tag)
        self.assertFalse(self.output.exists())

    def test_manifest_and_nested_source_identify_the_commit(self):
        self.tag_release()
        self.build('v0.2.1-beta')
        builder.verify(self.output, require_release=True)
        with tarfile.open(self.output) as t:
            manifest = json.load(t.extractfile(builder.PREFIX+'/MANIFEST.json'))
            source = t.extractfile(builder.PREFIX+'/payload/web/'+builder.SOURCE_NAME).read()
        with tarfile.open(fileobj=io.BytesIO(source)) as t:
            snapshot = json.load(t.extractfile('rooftoptv-source-docker-dev/SOURCE_SNAPSHOT.json'))
        self.assertEqual(manifest['commit'], self.git('rev-parse', 'HEAD').decode().strip())
        self.assertEqual(snapshot['commit'], manifest['commit'])

        for metadata in (manifest, snapshot):
            self.assertIs(metadata['release'], True)
            self.assertIs(metadata['development'], False)

    def test_classification_compatibility_and_rejection(self):
        self.build()
        def unpack(stream, prefix):
            with tarfile.open(fileobj=stream) as archive:
                return {m.name.removeprefix(prefix+'/'): archive.extractfile(m).read()
                        for m in archive}

        package = unpack(io.BytesIO(self.output.read_bytes()), builder.PREFIX)
        path = 'payload/web/' + builder.SOURCE_NAME
        source = unpack(io.BytesIO(package[path]), 'rooftoptv-source-docker-dev')
        def verify(outer, inner):
            for files, name, flags in ((source, 'SOURCE_SNAPSHOT.json', inner),
                                       (package, 'MANIFEST.json', outer)):
                metadata = json.loads(files[name])
                metadata.pop('release', None)
                metadata.pop('development', None)
                metadata.update(flags)
                if files is package:
                    files[path] = builder.archive_bytes(source, 'rooftoptv-source-docker-dev')
                    metadata['files'][path] = builder.sha(files[path])
                files[name] = json.dumps(metadata).encode()
            self.output.write_bytes(builder.archive_bytes(package, builder.PREFIX))
            with contextlib.redirect_stdout(io.StringIO()):
                builder.verify(self.output)

        release = dict(release=True, development=False)
        for legacy in (dict(development=True, release=False), dict(development=True)):
            verify(legacy, legacy)
            for pair in ((release, legacy), (legacy, release)):
                with self.assertRaisesRegex(ValueError, 'classification mismatch'):
                    verify(*pair)
        for invalid in ({}, dict(release=True), dict(development=False),
                        dict(release=True, development=True), dict(release=False, development=False),
                        dict(release=1, development=False), dict(release=False, development='true')):
            for pair in ((invalid, release), (release, invalid)):
                with self.subTest(pair=pair), self.assertRaisesRegex(ValueError, 'Invalid Docker package classification'):
                    verify(*pair)

    def test_release_preserves_compose_storage_and_package_layout(self):
        for name in ('Dockerfile', 'compose.yaml'):
            shutil.copyfile(ROOT/'docker'/name, self.repo/'docker'/name)
        self.git('add', 'docker')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-m', 'Synthetic package inputs')
        self.tag_release()
        with patch.object(builder, 'DOCKER', ['Dockerfile', 'compose.yaml']):
            self.build('v0.2.1-beta')
        with tarfile.open(self.output) as archive:
            root = 'rooftoptv-docker-dev/'
            compose = archive.extractfile(root+'compose.yaml').read().decode()
            self.assertIn('name: rooftoptv-docker-dev', compose)
            self.assertIn('rooftoptv:docker-dev', compose)
            self.assertIn('config:/etc/rooftoptv/settings', compose)
            self.assertIn('data:/var/lib/rooftoptv', compose)
            self.assertIn('volumes:\n  config:\n  data:', compose)
            self.assertNotIn(b'Development-only', archive.extractfile(root+'Dockerfile').read())
            archive.getmember(root+'payload/web/rooftoptv-source-0.2.1-beta.tar.gz')

    def test_docker_verification_rejects_broken_documentation_targets(self):
        (self.repo/'README.md').write_text('[Missing guide](docs/missing.md)\n')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'Synthetic broken guide')
        with self.assertRaisesRegex(ValueError, 'broken documentation link'):
            self.build()
        self.assertFalse(self.output.exists())

    def test_root_guides_relocate_links_and_preserve_original_corresponding_source(self):
        readme = '# Docker\n[Native](../docs/INSTALL.md#install)\n[Security](../SECURITY.md)\n[Maintenance](MAINTENANCE.md)\n[Section](#docker)\n'
        maintenance = '# Maintenance\n[Docker](README.md#docker)\n[Native](../docs/INSTALL.md#install)\n'
        for name, text in [('docker/README.md', readme), ('docker/MAINTENANCE.md', maintenance),
                           ('docs/INSTALL.md', '# Install\n')]:
            file = self.repo/name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(text.encode())
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'Synthetic linked guides')
        with patch.multiple(builder, DOCKER=['Dockerfile','README.md','MAINTENANCE.md'],
                            PAYLOAD=['server/server.py','web/config.html','docs/INSTALL.md','docker/README.md','docker/MAINTENANCE.md']):
            self.build()
        with tarfile.open(self.output) as archive:
            packaged = archive.extractfile(builder.PREFIX+'/README.md').read().decode()
            self.assertIn('[Native](payload/docs/INSTALL.md#install)', packaged)
            self.assertIn('[Security](payload/SECURITY.md)', packaged)
            self.assertIn('[Maintenance](MAINTENANCE.md)', packaged)
            self.assertIn('[Section](#docker)', packaged)
            self.assertEqual(archive.extractfile(builder.PREFIX+'/payload/docker/README.md').read().decode(), readme)
            self.assertIn('[Docker](README.md#docker)', archive.extractfile(builder.PREFIX+'/MAINTENANCE.md').read().decode())
            nested = archive.extractfile(builder.PREFIX+'/payload/web/'+builder.SOURCE_NAME).read()
        with tarfile.open(fileobj=io.BytesIO(nested)) as archive:
            self.assertEqual(archive.extractfile('rooftoptv-source-docker-dev/docker/README.md').read().decode(), readme)


if __name__ == '__main__':
    unittest.main()
