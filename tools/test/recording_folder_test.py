"""Folder protocol, privilege boundaries, policy, and real recording HTTP ranges."""
import http.client
import importlib.util
import json
import os
import posixpath
from pathlib import Path
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FolderTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'tools/test/.work').mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'tools/test/.work')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / 'config.json'
        self.values = dict(recordings_dir=str(self.root / 'recordings'), recordings_mount='',
                           recordings_require_mount=False, hls_dir=str(self.root / 'hls'), state_file=str(self.root / 'dvr.json'))
        self.config.write_text(json.dumps(self.values))
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.config)):
            self.s = load('folder_server', 'server/server.py')
        self.body = {key: self.values[key] for key in ('recordings_dir', 'recordings_mount', 'recordings_require_mount')}

    def test_check_does_not_create_missing_folder_or_save_config(self):
        # config_validate uses Linux paths. The path exists only in a mocked
        # check on Windows; POSIX performs the actual missing-folder check.
        with patch.object(self.s, 'config_validate', side_effect=lambda kind, limit, value: value):
            result, code = self.s.recording_folder_action(self.body)
        self.assertEqual(code, 200)
        self.assertFalse(result['ready'])
        self.assertTrue(result['can_prepare'])
        self.assertFalse(Path(self.body['recordings_dir']).exists())
        self.assertEqual(json.loads(self.config.read_text()), self.values)

    def test_check_existing_writable_folder(self):
        Path(self.body['recordings_dir']).mkdir()
        with patch.object(self.s, 'config_validate', side_effect=lambda kind, limit, value: value):
            result, code = self.s.recording_folder_action(self.body)
        self.assertEqual(result['message'], 'Ready for recordings')
        self.assertTrue(result['ready'])
        self.assertEqual(list(Path(self.body['recordings_dir']).iterdir()), [])

    def test_missing_mount_never_invokes_helper(self):
        body = dict(recordings_dir='/srv/recordings/test', recordings_mount='/srv/recordings', recordings_require_mount=True)
        if os.name == 'nt':
            linux_paths = patch.object(self.s.os.path, 'isabs', side_effect=posixpath.isabs)
            linux_paths.start()
            self.addCleanup(linux_paths.stop)
        with patch.object(self.s, 'config_validate', side_effect=lambda kind, limit, value: value), patch.object(self.s, 'recording_mount_present', return_value=False), patch.object(self.s.subprocess, 'run') as run:
            result, code = self.s.recording_folder_action(body, True)
        self.assertFalse(result['ready'])
        self.assertEqual(result['message'], 'Recording drive is not mounted')
        run.assert_not_called()

    def test_helper_failure_is_plain_and_does_not_save(self):
        body = dict(recordings_dir='/srv/recordings/test', recordings_mount='', recordings_require_mount=False)
        with patch.object(self.s.subprocess, 'run', side_effect=OSError('sudo missing')):
            result, code = self.s.recording_folder_action(body, True)
        self.assertEqual(result['message'], 'This location requires administrator setup')
        self.assertEqual(json.loads(self.config.read_text()), self.values)

    def test_helper_success_still_requires_service_probe(self):
        body = dict(recordings_dir='/srv/recordings/test', recordings_mount='', recordings_require_mount=False)
        with patch.object(self.s.subprocess, 'run', return_value=types.SimpleNamespace(returncode=0, stdout='{"ready":true}')) as run, \
                patch.object(self.s, 'prepare_recording_directory', return_value='denied'):
            result, code = self.s.recording_folder_action(body, True)
        self.assertFalse(result['ready'])
        self.assertEqual(run.call_args.args[0], ['/usr/bin/sudo', '-n', '/usr/bin/python3', '-I', '/opt/rooftoptv/prepare-recording-folder.py'])

    def test_admin_gate_ignores_release_tuner_relaxation(self):
        handler = object.__new__(self.s.Handler)
        handler.client_address = ('127.0.0.1', 123)
        handler.headers = {'Host': 'localhost:8108', 'X-RooftopTV-Admin-Peer': '127.0.0.1', 'X-RooftopTV-Action': 'prepare-folder'}
        self.s.cfg['admin_ssh_only'] = False
        self.assertTrue(handler._storage_admin())
        for key, value in [('Host', 'attacker.example'), ('X-RooftopTV-Admin-Peer', '10.0.0.3'), ('X-RooftopTV-Action', '')]:
            with patch.dict(handler.headers, {key: value}):
                self.assertFalse(handler._storage_admin())
        handler.client_address = ('10.0.0.3', 123)
        self.assertFalse(handler._storage_admin())

    @unittest.skipIf(os.name == 'nt', 'POSIX directory descriptors required')
    def test_http_ranges_head_traversal_symlinks_and_root_change(self):
        folder = Path(self.body['recordings_dir']) / 'recording1'
        folder.mkdir(parents=True)
        (folder / 'export.mp4').write_bytes(b'0123456789')
        (folder / 'leak.mp4').symlink_to(self.config)
        server = self.s.ThreadingHTTPServer(('127.0.0.1', 0), self.s.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def get(path, headers=None, method='GET'):
            conn = http.client.HTTPConnection(*server.server_address)
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            result = response.status, dict(response.getheaders()), data
            conn.close()
            return result
        self.assertEqual(get('/rec/recording1/export.mp4')[2], b'0123456789')
        for value, expected in [('bytes=2-5', b'2345'), ('bytes=-3', b'789'), ('bytes=7-', b'789')]:
            code, headers, data = get('/rec/recording1/export.mp4', {'Range': value})
            self.assertEqual((code, data), (206, expected))
        self.assertEqual(get('/rec/recording1/export.mp4', {'Range': 'bytes=20-'})[0], 416)
        code, headers, data = get('/rec/recording1/export.mp4', method='HEAD')
        self.assertEqual((code, headers['Content-Length'], data), (200, '10', b''))
        for path in ('/rec/recording1/leak.mp4', '/rec/recording1/%2e%2e/config.json', '/rec/recording1/.secret.mp4'):
            self.assertEqual(get(path)[0], 404)
        other = self.root / 'other' / 'recording1'
        other.mkdir(parents=True)
        (other / 'export.mp4').write_bytes(b'new root')
        self.s.cfg['recordings_dir'] = str(other.parent)
        self.assertEqual(get('/rec/recording1/export.mp4')[2], b'new root')


class PolicyTests(unittest.TestCase):
    def setUp(self):
        with patch.dict(sys.modules, {'pwd': types.ModuleType('pwd')} if os.name == 'nt' else {}):
            self.h = load('folder_helper', 'server/prepare-recording-folder.py')
        self.policy = {'locations': [{'path': '/srv/recordings/rooftoptv', 'mount': '/srv/recordings', 'require_mount': True}], 'forbidden': []}
        self.body = dict(recordings_dir='/srv/recordings/rooftoptv/new', recordings_mount='/srv/recordings', recordings_require_mount=True)

    def test_allowlist_and_mount_cannot_be_bypassed(self):
        self.assertEqual(self.h.select_policy(self.body, self.policy), self.body['recordings_dir'])
        for changes in ({'recordings_dir': '/srv/recordings/elsewhere'}, {'recordings_dir': '/srv/recordings/rooftoptv/../foreignapp'},
                        {'recordings_dir': '/srv/recordings/rooftoptv2'}, {'recordings_require_mount': False}, {'recordings_mount': '/'}):
            with self.assertRaises(ValueError):
                self.h.select_policy(dict(self.body, **changes), self.policy)

    def test_system_and_other_app_roots_rejected_even_if_allowlisted(self):
        for path in ('/etc/rooftoptv', '/srv/recordings/foreignapp', '/var/lib/anotherapp', '/var/lib/rooftoptv/hls', '/srv/recordings'):
            with self.assertRaises(ValueError):
                self.h.select_policy(dict(self.body, recordings_dir=path), {'locations': [{'path': path, 'require_mount': False, 'mount': ''}], 'forbidden': ['/srv/recordings/foreignapp', '/var/lib/anotherapp']})

    @unittest.skipIf(os.name == 'nt', 'POSIX directory descriptors required')
    def test_symlink_component_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'real'
            target.mkdir()
            (Path(directory) / 'link').symlink_to(target, target_is_directory=True)
            with self.assertRaises(OSError):
                self.h.open_directory(str(Path(directory) / 'link'))


if __name__ == '__main__':
    unittest.main()
