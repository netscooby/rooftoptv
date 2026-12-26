"""Optional admin credential storage, rotation, throttling and installer prompt."""
import base64
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('admin_auth_fixture', ROOT / 'server/admin_auth.py')
auth = importlib.util.module_from_spec(spec)
spec.loader.exec_module(auth)
PASSWORD = 'fixture-only password \u00e9'


def header(password=PASSWORD, username='admin'):
    return 'Basic ' + base64.b64encode((username + ':' + password).encode()).decode()


class AdminAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = auth.password_record(PASSWORD)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'admin-auth.json'
        self.manager = auth.AdminAuth(self.path)

    def install_record(self):
        self.path.write_text(json.dumps(self.record))
        self.path.chmod(0o600)

    def test_absent_record_preserves_password_free_access(self):
        self.assertFalse(self.manager.enabled())
        self.assertEqual(self.manager.check(None, 'fixture'), 200)
        self.assertFalse(self.path.exists())

    def test_salted_hash_and_unicode_password(self):
        self.install_record()
        self.assertNotIn(PASSWORD, self.path.read_text())
        self.assertNotEqual(auth.password_record(PASSWORD)['salt'], self.record['salt'])
        self.assertEqual(self.manager.check(None, 'fixture'), 401)
        self.assertEqual(self.manager.check(header(), 'fixture'), 200)
        self.assertEqual(self.manager.check(header('wrong'), 'fixture'), 401)
        self.assertEqual(self.manager.check(header(username='viewer'), 'fixture'), 401)
        self.assertNotIn(PASSWORD, repr(self.manager.successes))
        self.assertNotIn(header(), repr(self.manager.successes))

    def test_corrupt_record_cannot_bypass_a_cached_login(self):
        self.install_record()
        self.assertEqual(self.manager.check(header(), 'fixture'), 200)
        for raw in ('{', '{}', json.dumps({**self.record, 'iterations': 1}), json.dumps({**self.record, 'hash': 'bad'})):
            self.path.write_text(raw)
            self.assertEqual(self.manager.check(header(), 'fixture'), 503)

    def test_rotation_rejects_old_credentials_immediately(self):
        self.install_record()
        self.assertEqual(self.manager.check(header(), 'fixture'), 200)
        self.manager.set_password('replacement fixture password')
        self.assertEqual(self.manager.check(header(), 'fixture'), 401)
        self.assertEqual(self.manager.check(header('replacement fixture password'), 'fixture'), 200)
        self.assertNotIn('replacement fixture password', self.path.read_text())
        self.assertEqual(list(self.root.glob('.admin-auth-*')), [])
        if os.name == 'posix':
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_first_password_can_be_set_after_password_free_install(self):
        self.manager.set_password(PASSWORD)
        self.assertTrue(self.manager.enabled())
        self.assertEqual(self.manager.check(None, 'fixture'), 401)
        self.assertEqual(self.manager.check(header(), 'fixture'), 200)

    def test_atomic_write_failure_preserves_previous_password(self):
        self.install_record()
        before = self.path.read_bytes()
        with patch.object(auth.os, 'replace', side_effect=OSError('injected')):
            with self.assertRaises(OSError):
                self.manager.set_password('replacement fixture password')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.root.glob('.admin-auth-*')), [])

    def test_bad_headers_and_bounded_expensive_verification(self):
        self.install_record()
        for value in ('Bearer token', 'Basic !', 'Basic ' + base64.b64encode(b'admin').decode(), 'Basic ' + 'x' * 4096):
            self.assertEqual(self.manager.check(value, 'fixture'), 401)
        self.manager.workers.acquire(); self.manager.workers.acquire()
        try:
            self.assertEqual(self.manager.check(header(), 'fixture'), 503)
        finally:
            self.manager.workers.release(); self.manager.workers.release()

    def test_failed_passwords_are_rate_limited(self):
        self.install_record()
        with patch.object(auth.hashlib, 'pbkdf2_hmac', return_value=b'x' * 32) as derive:
            for _ in range(10):
                self.assertEqual(self.manager.check(header('wrong'), 'fixture'), 401)
            self.assertEqual(self.manager.check(header('wrong'), 'fixture'), 429)
            self.assertEqual(derive.call_count, 10)
        self.assertEqual(self.manager.check(header(), 'another fixture'), 200)

    @unittest.skipUnless(os.name == 'posix', 'POSIX credential permission checks')
    def test_world_readable_wrong_owner_and_symlinks_fail_closed(self):
        self.install_record()
        self.path.chmod(0o644)
        self.assertEqual(self.manager.check(header(), 'fixture'), 503)
        self.path.chmod(0o600)
        self.assertEqual(auth.AdminAuth(self.path, owner_uid=os.getuid() + 1).check(header(), 'fixture'), 503)
        self.path.unlink(); self.path.symlink_to(self.root / 'missing')
        self.assertEqual(self.manager.check(header(), 'fixture'), 503)

    @unittest.skipUnless(os.name == 'posix', 'POSIX directory permission checks')
    def test_writable_parent_cannot_silently_disable_authentication(self):
        self.root.chmod(0o777)
        try:
            self.assertEqual(self.manager.check(None, 'fixture'), 503)
        finally:
            self.root.chmod(0o700)

    def test_prompt_blank_keeps_existing_or_stays_off(self):
        output = self.root / 'staged.json'
        with patch.object(auth.getpass, 'getpass', return_value=''), contextlib.redirect_stdout(io.StringIO()):
            auth.prompt_password(output, self.path)
            self.assertFalse(output.exists())
            self.install_record(); before = self.path.read_bytes()
            auth.prompt_password(output, self.path)
            self.assertFalse(output.exists())
            self.assertEqual(self.path.read_bytes(), before)

    def test_prompt_confirms_without_printing_password_and_does_not_overwrite(self):
        output = self.root / 'staged.json'
        messages = io.StringIO()
        with patch.object(auth.getpass, 'getpass', side_effect=[PASSWORD, PASSWORD]), contextlib.redirect_stdout(messages):
            auth.prompt_password(output, self.path)
        self.assertNotIn(PASSWORD, messages.getvalue())
        self.assertNotIn(PASSWORD, output.read_text())
        self.assertIsNotNone(auth.load_record(output))
        before = output.read_bytes()
        with patch.object(auth.getpass, 'getpass', side_effect=['new', 'mismatch']):
            with self.assertRaises(ValueError):
                auth.prompt_password(output, self.path)
        self.assertEqual(output.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
