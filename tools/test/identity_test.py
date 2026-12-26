"""Local fork identity and write-path isolation; no services or network."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('install_identity',ROOT/'server/install-support.py')
helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)

class IdentityTests(unittest.TestCase):
    def test_independent_defaults(self):
        cfg=json.loads((ROOT/'server/config.json').read_text())
        self.assertEqual(cfg['port'],8109)
        for key in ('state_file','hls_dir','recordings_dir','xmltv_file'):
            self.assertTrue(cfg[key].startswith('/var/lib/rooftoptv/'),key)
        self.assertFalse(cfg['recordings_require_mount'])
        gradle=(ROOT/'android/app/build.gradle.kts').read_text()
        self.assertIn('applicationId = "com.netscooby.rooftoptv"',gradle)
        self.assertIn('listen 8108;', (ROOT/'server/rooftoptv.nginx.conf').read_text())

    def test_other_app_roots_rejected(self):
        for app in ('foreignapp','anotherapp'):
            for base in ('/etc','/opt','/var/lib','/var/www','/srv/recordings'):
                for candidate in (base+'/'+app,base+'/'+app+'/child',base):
                    with self.subTest(path=candidate),self.assertRaises(ValueError):
                        helper.protect_other_apps(candidate)

    def test_separate_roots_allowed(self):
        for candidate in ('/var/lib/rooftoptv/recordings','/var/lib/rooftoptv/dvr.json','/var/www/rooftoptv','/srv/recordings/rooftoptv'):
            helper.protect_other_apps(candidate)

    def test_recording_exclusion_is_enforced_by_installer_plan(self):
        excluded='/var/lib/rooftoptv/recordings'
        with patch.object(helper.storage_rules,'load_policy',return_value={'forbidden':[excluded]}):
            with self.assertRaisesRegex(ValueError,'excluded'):
                helper.protect_other_apps(excluded,recording=True)

    def test_symlink_resolution_is_checked(self):
        original=os.path.realpath
        with patch.object(helper.os.path,'realpath',side_effect=lambda p: original('/var/lib/foreignapp' if p=='/alias' else p)):
            with self.assertRaises(ValueError):helper.protect_other_apps('/alias')

    def test_control_headers_are_valid(self):
        for name in ('server/server.py','server/rooftoptv.nginx.conf','web/status.html','android/app/src/main/java/com/netscooby/rooftoptv/Api.kt'):
            source=(ROOT/name).read_text(encoding='utf-8')
            self.assertNotIn('X-Rooftop TV-',source)
            self.assertIn('X-RooftopTV-',source)

if __name__=='__main__': unittest.main()
