"""Mount checkbox contract, config persistence and actual writable folder setup."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[2]

class MountPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work',prefix='mount-policy-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.config=self.root/'config.json'
        spec=importlib.util.spec_from_file_location('mount_policy_server',ROOT/'server/server.py')
        self.s=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,ROOFTOPTV_CONFIG=str(self.config)):
            spec.loader.exec_module(self.s)
        def linuxpath(p):
            value=p.as_posix()
            return value[2:] if os.name=='nt' else value
        self.values=dict(recordings_dir=linuxpath(self.root/'recordings'),recordings_mount='',
                         recordings_require_mount=False,hls_dir=linuxpath(self.root/'hls'),
                         state_file=linuxpath(self.root/'dvr.json'))
        self.config.write_text(json.dumps(self.values))
        self.s.cfg.update(self.values)

    def test_blank_mount_off_saves_creates_and_survives_reload(self):
        target=self.values['recordings_dir']+'/custom/nested'
        result,code=self.s.config_save(dict(recordings_dir=target,recordings_mount='',recordings_require_mount=False))
        self.assertEqual(code,200,result)
        saved=json.loads(self.config.read_text())
        self.assertEqual(saved['recordings_mount'],'')
        self.assertFalse(saved['recordings_require_mount'])
        self.assertTrue(Path(target).is_dir())
        self.assertEqual(list(Path(target).iterdir()),[])
        # All three storage fields wait for restart; no mixed running policy.
        self.assertEqual(self.s.cfg['recordings_dir'],self.values['recordings_dir'])
        spec=importlib.util.spec_from_file_location('mount_policy_reloaded',ROOT/'server/server.py')
        loaded=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,ROOFTOPTV_CONFIG=str(self.config)):spec.loader.exec_module(loaded)
        self.assertEqual(loaded.cfg['recordings_dir'],target)
        self.assertEqual(loaded.cfg['recordings_mount'],'')
        with patch.object(loaded.os.path,'ismount',side_effect=AssertionError('must not enforce mount')):
            self.assertIsNone(loaded.recording_storage_problem())

    def test_checked_blank_rejected_without_writes(self):
        before=self.config.read_bytes()
        result,code=self.s.config_save({'recordings_require_mount':True,'recordings_mount':''})
        self.assertEqual(code,400)
        self.assertIn('recordings_mount',result['fields'])
        self.assertEqual(self.config.read_bytes(),before)
        self.assertFalse(Path(self.values['recordings_dir']).exists())

    def test_checked_missing_mount_does_not_create_underlying_directory(self):
        settings=dict(self.values,recordings_require_mount=True,recordings_mount=str(self.root))
        with patch.object(self.s.os.path,'ismount',return_value=False):
            self.assertIn('not mounted',self.s.prepare_recording_directory(settings))
        self.assertFalse(Path(settings['recordings_dir']).exists())

    def test_checked_wrong_filesystem_is_rejected(self):
        settings=dict(self.values,recordings_require_mount=True,recordings_mount=str(self.root))
        Path(settings['recordings_dir']).mkdir()
        original=self.s.os.stat
        def stat(p,*args,**kwargs):
            obj=original(p,*args,**kwargs)
            if os.path.realpath(p)==os.path.realpath(settings['recordings_mount']):
                return SimpleNamespace(st_dev=obj.st_dev+123)
            return obj
        with patch.object(self.s.os.path,'ismount',return_value=True),patch.object(self.s.os,'stat',side_effect=stat):
            self.assertIn('different filesystem',self.s.recording_mount_problem(settings,settings['recordings_dir']))

    def test_unwritable_existing_folder_returns_field_error_and_preserves_file(self):
        Path(self.values['recordings_dir']).mkdir()
        before=self.config.read_bytes()
        with patch.object(self.s.os,'access',return_value=False):
            result,code=self.s.config_save({'recordings_mount':''})
        self.assertEqual(code,400)
        self.assertIn('rooftoptv cannot create or use',result['fields']['recordings_dir'])
        self.assertEqual(self.config.read_bytes(),before)

    def test_creation_failure_is_not_saved(self):
        before=self.config.read_bytes()
        with patch.object(self.s.os,'makedirs',side_effect=PermissionError('parent not writable')):
            result,code=self.s.config_save({'recordings_mount':''})
        self.assertEqual(code,400)
        self.assertIn('parent not writable',result['fields']['recordings_dir'])
        self.assertEqual(self.config.read_bytes(),before)

    def test_existing_explicit_protection_is_not_reset(self):
        saved=dict(self.values,recordings_require_mount=True,recordings_mount='/media/existing')
        self.config.write_text(json.dumps(saved))
        result,code=self.s.config_save({'video_bitrate':'5M'})
        self.assertEqual(code,200,result)
        self.assertTrue(json.loads(self.config.read_text())['recordings_require_mount'])
        self.assertEqual(json.loads(self.config.read_text())['recordings_mount'],'/media/existing')

if __name__=='__main__':unittest.main()
