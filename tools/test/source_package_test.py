"""Portable repository/source-offer contracts and complete source archives."""
import contextlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'tools'))
import release_metadata as metadata
import build_source_package as builder


class ReleaseNamesTests(unittest.TestCase):
    def test_tag_version_and_repository_are_independent(self):
        for tag in ('v1.0.0', 'v1.0.0-beta.1', 'v1.0.0-beta.1-dev.4'):
            self.assertEqual(metadata.version_from_tag(tag), tag[1:])
        self.assertEqual(metadata.repository_url('example/project'), 'https://github.com/example/project')
        self.assertEqual(metadata.repository_url('https://github.com/example/project.git'), 'https://github.com/example/project')

    def test_invalid_repository_and_tag_inputs_are_rejected(self):
        for value in ('../other/repo', '../project', 'example/..', 'example/.', 'https://user:token@github.com/example/project', 'example/project?token=fixture'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                metadata.repository_url(value)
        for value in ('1.0.0', 'v1.0.0/extra', 'v1.0.0..bad'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                metadata.version_from_tag(value)


@unittest.skipUnless(shutil.which('git'), 'Git required')
class SourcePackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        files = {
            '.gitignore': b'.work/\n',
            'NOTICE': b'Corresponding source: rooftoptv-source-1.0.0.tar.gz\n',
            'web/config.html': b'<a href="/rooftoptv-source-1.0.0.tar.gz">Source</a>',
            'android/app/src/main/java/com/netscooby/rooftoptv/ThirdPartyNoticesView.kt': b'rooftoptv-source-${context.packageManager.getPackageInfo(context.packageName, 0).versionName}.tar.gz',
            'image.png': b'\x89PNG\r\n\x1a\n\x00opaque\r\n',
            'build.sh': b'#!/bin/sh\nexit 0\n',
        }
        for name, data in files.items():
            target = self.repo/name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            if name == 'build.sh':
                target.chmod(0o755)
        self.git('init')
        self.git('config', 'core.autocrlf', 'false')
        self.git('add', '.')
        self.git('update-index', '--chmod=+x', 'build.sh')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-m', 'Synthetic source')
        self.context = patch.object(builder, 'ROOT', self.repo)
        self.context.start()
        self.addCleanup(self.context.stop)
        self.output = self.repo/'.work/rooftoptv-source-1.0.0.tar.gz'

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, stderr=subprocess.DEVNULL)

    def build(self):
        with patch.object(builder, 'privacy_check') as privacy, contextlib.redirect_stdout(io.StringIO()):
            builder.build(self.output)
            privacy.assert_called_once()
        return self.output.read_bytes()

    def test_complete_source_preserves_binary_and_executable_modes_and_repeats(self):
        first = self.build()
        self.assertEqual(first, self.build())
        with tarfile.open(self.output) as archive:
            members = {m.name.removeprefix('rooftoptv-source-1.0.0/'): m for m in archive}
            self.assertEqual(set(members), set(self.git('ls-files').decode().splitlines()))
            self.assertEqual(archive.extractfile(members['image.png']).read(), (self.repo/'image.png').read_bytes())
            self.assertEqual(members['build.sh'].mode, 0o755)

    def test_dirty_source_is_rejected(self):
        (self.repo/'NOTICE').write_text('Synthetic changed notice')
        with self.assertRaisesRegex(ValueError, 'clean committed'):
            self.build()
        self.assertFalse(self.output.exists())

    def test_source_output_must_match_settings(self):
        self.output = self.repo/'.work/wrong.tar.gz'
        with self.assertRaisesRegex(ValueError, 'filename must match'):
            self.build()

    def test_notice_mismatch_is_rejected(self):
        (self.repo/'NOTICE').write_text('Synthetic mismatched source offer')
        with self.assertRaisesRegex(ValueError, 'Settings and NOTICE'):
            metadata.validate_source_offer(self.repo, '1.0.0')

    def test_failed_privacy_gate_does_not_create_output(self):
        with patch.object(builder, 'privacy_check', side_effect=subprocess.CalledProcessError(1, 'privacy')):
            with self.assertRaises(subprocess.CalledProcessError):
                builder.build(self.output)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
