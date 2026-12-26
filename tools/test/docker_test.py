"""Docker startup validation and compatibility checks without Docker or a tuner."""
import importlib.util
import json
import os
import re
import sys
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('docker_runtime_fixture', ROOT/'docker/runtime.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)
spec = importlib.util.spec_from_file_location('rootless_fixture', ROOT/'docker/rootless_check.py')
rootless = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rootless)


class RootlessTests(unittest.TestCase):
    def test_host_or_sufficient_guest_mapping_accepts_standard_subordinate_range(self):
        full = rootless.parse_map('0 0 4294967295\n')
        guest = rootless.parse_map('0 200000 262144\n')
        self.assertTrue(rootless.usable_subids('deployment:131072:65536\n', 'deployment', 1000, 1000, full))
        self.assertTrue(rootless.usable_subids('1000:131072:65536\n', 'deployment', 1000, 1000, guest))

    def test_nested_guest_rejects_allocated_but_unmapped_subordinate_ids(self):
        guest = rootless.parse_map('0 200000 65536\n')
        self.assertFalse(rootless.usable_subids('deployment:131072:65536\n', 'deployment', 1000, 1000, guest))
        self.assertFalse(rootless.usable_subids('deployment:10000:50000\n', 'deployment', 1000, 1000, guest))

    def test_ranges_must_belong_to_account_and_exclude_its_own_id(self):
        full = rootless.parse_map('0 0 4294967295\n')
        for text in ('different:131072:65536\n', 'deployment:0:65536\n', 'deployment:bad:65536\n', 'deployment:-1:65536\n'):
            with self.subTest(text=text):
                self.assertFalse(rootless.usable_subids(text, 'deployment', 1000, 1000, full))

    def test_rootless_requires_actual_engine_security_flag(self):
        for info in ({}, {'SecurityOptions':['name=seccomp']}, {'SecurityOptions':['name=not-rootless']}, {'SecurityOptions':'name=rootless'}):
            self.assertFalse(rootless.engine_is_rootless(info))
        self.assertTrue(rootless.engine_is_rootless({'SecurityOptions':['name=seccomp','name=rootless']}))

    def test_require_rootless_rejects_wrong_engine_before_writing_setup(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(sys.modules, runtime=runtime, rootless_check=rootless):
            spec = importlib.util.spec_from_file_location('setup_fixture', ROOT/'docker/setup.py')
            setup = importlib.util.module_from_spec(spec);spec.loader.exec_module(setup)
            with patch.object(setup, '__file__', str(Path(directory)/'setup.py')), \
                    patch.object(setup.os, 'chdir'), \
                    patch.object(sys, 'argv', ['setup.py','--unattended','--require-rootless']), \
                    patch.object(setup.subprocess, 'run', return_value=SimpleNamespace(stdout='{"SecurityOptions":["name=seccomp"]}')):
                self.assertEqual(setup.main(), 1)
            self.assertFalse((Path(directory)/'.env').exists())
            self.assertFalse((Path(directory)/'secrets').exists())


class DockerTests(unittest.TestCase):
    def document(self):
        return {'tuner_host':'192.0.2.100','allowed_hosts':['tv.example.test','192.0.2.20'], 'admin_auth':None}

    def test_host_boundaries_reject_urls_ports_and_injection(self):
        for value in ['https://example.test', 'example.test:8108', 'x; return 200;', '*', 'x\ny', '', None, '-x.test', 'x..test']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                runtime.host(value)
        self.assertEqual(runtime.host('TV.Example.Test.'),'tv.example.test')
        self.assertEqual(runtime.host('2001:db8::1'),'2001:db8::1')
        pattern=runtime.host_pattern({'tv-server.example.test','2001:db8::1'})
        self.assertIsNotNone(re.fullmatch(pattern,'[2001:db8::1]'))
        self.assertIsNotNone(re.fullmatch(pattern,'tv-server.example.test'))
        self.assertIsNone(re.fullmatch(pattern,'tv-serverXexampleXtest'))

    def test_new_configuration_is_cpu_loopback_and_dedicated_storage(self):
        settings = runtime.seed_config(self.document())
        self.assertFalse(settings['use_vaapi'])
        self.assertEqual(settings['listen'],'127.0.0.1')
        self.assertNotEqual(settings['recordings_dir'],settings['hls_dir'])
        for document in [{}, {**self.document(),'allowed_hosts':[]}, {**self.document(),'extra':True}]:
            with self.assertRaises(ValueError):
                runtime.seed_config(document)

    def initialize(self, directory):
        root = Path(directory)
        data = root/'data';data.mkdir()
        app = root/'app';app.mkdir()
        (app/'rooftoptv.nginx.conf').write_bytes((ROOT/'server/rooftoptv.nginx.conf').read_bytes())
        seed = root/'seed.json';seed.write_text(json.dumps(self.document()))
        settings = root/'settings/config.json'
        return patch.multiple(runtime, APP=app, DATA=data, CONFIG=settings, SEED=seed, NGINX=root/'nginx.conf')

    def test_start_preserves_saved_configuration_and_rotated_password(self):
        with tempfile.TemporaryDirectory() as directory, self.initialize(directory), patch.object(runtime.subprocess,'run'):
            runtime.initialize()
            stored=json.loads(runtime.CONFIG.read_text());stored['video_bitrate']='3500k'
            runtime.atomic_json(runtime.CONFIG,stored)
            auth=runtime.CONFIG.parent/'admin-auth.json';auth.write_text('rotated password fixture')
            before=(runtime.CONFIG.read_bytes(),auth.read_bytes())
            runtime.initialize()
            self.assertEqual((runtime.CONFIG.read_bytes(),auth.read_bytes()),before)
            proxy=runtime.NGINX.read_text()
            self.assertIn('location = /api/recording-folder/prepare { return 403; }',proxy)
            self.assertIn('tv\\.example\\.test',proxy)

    def test_docker_restart_supported_and_folder_privilege_unavailable(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ,ROOFTOPTV_CONFIG=str(Path(directory)/'config.json'),ROOFTOPTV_RUNTIME='docker'):
            spec=importlib.util.spec_from_file_location('docker_server_fixture',ROOT/'server/server.py')
            server=importlib.util.module_from_spec(spec);spec.loader.exec_module(server)
            self.assertTrue(server.config_view()['can_restart'])
            response,code=server.recording_folder_action({},prepare=True)
            self.assertEqual(code,200);self.assertFalse(response['can_prepare'])
            config=Path(directory)/'config.json';config.write_text('{}')
            response,code=server.config_save({'recordings_dir':str(Path(directory)/'outside')})
            self.assertEqual(code,400);self.assertIn('recordings_dir',response['fields'])
            self.assertEqual(config.read_text(),'{}')
            self.assertFalse((Path(directory)/'outside').exists())

    def test_reinitialization_never_replaces_an_existing_password(self):
        with tempfile.TemporaryDirectory() as directory, self.initialize(directory), patch.object(runtime.subprocess,'run'):
            runtime.CONFIG.parent.mkdir()
            password=runtime.CONFIG.parent/'admin-auth.json'
            password.write_text('retained credential fixture')
            document=self.document();document['admin_auth']={'fixture':'initial password hash'}
            runtime.SEED.write_text(json.dumps(document))
            runtime.initialize()
            self.assertEqual(password.read_text(),'retained credential fixture')

    def test_saved_paths_cannot_escape_the_persistent_data_volume(self):
        with tempfile.TemporaryDirectory() as directory, self.initialize(directory), patch.object(runtime.subprocess,'run'):
            runtime.initialize()
            for key in ['recordings_dir','hls_dir','state_file']:
                settings=runtime.seed_config(self.document());settings[key]=str(Path(directory)/'outside')
                runtime.atomic_json(runtime.CONFIG,settings)
                with self.subTest(key=key), self.assertRaises(ValueError):runtime.initialize()


if __name__=='__main__':
    unittest.main()
