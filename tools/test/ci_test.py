"""CI trust boundaries, release-label drift and unchanged API contracts."""
import ast
import importlib.util
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('version_sync', ROOT/'tools/sync_version.py')
versions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(versions)


class CiTests(unittest.TestCase):
    def test_scheduling_retention_and_caption_regressions_are_in_ci(self):
        workflow = (ROOT/'.github/workflows/linux-checks.yml').read_text()
        suites = re.search(r'for suite in (.*?); do', workflow)[1].split()
        for suite in ('shared_dvr', 'caption_services', 'nextgen_caption'):
            self.assertIn(suite, suites)
        for script in ('series_test.py', 'issues_retention_test.py', 'run_caption_tests.py'):
            self.assertIn('python3 -B tools/test/' + script, workflow)

    def test_private_gate_is_canonical_main_only(self):
        workflow = (ROOT/'.github/workflows/linux-checks.yml').read_text()
        block = workflow.split('- name: Private denylist on trusted main runs', 1)[1].split('  browser-checks:', 1)[0]
        expression = re.search(r'if: (.+)', block)[1]
        expression = expression.replace('&&', ' and ').replace('||', ' or ')
        for variable in ('repository', 'ref', 'event_name'):
            expression = expression.replace('github.'+variable, variable)
        tree = ast.parse(expression.strip(), mode='eval')
        allowed = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.Compare, ast.Eq, ast.Name, ast.Load, ast.Constant)
        self.assertTrue(all(isinstance(n, allowed) for n in ast.walk(tree)))
        for repository in ('netscooby/rooftoptv', 'fixture/rooftoptv'):
            for event in ('push', 'workflow_dispatch', 'pull_request'):
                for ref in ('refs/heads/main', 'refs/heads/feature'):
                    expected = repository == 'netscooby/rooftoptv' and ref == 'refs/heads/main' and event in ('push','workflow_dispatch')
                    actual = eval(compile(tree, '<CI gate>', 'eval'), {'__builtins__':{}}, {'repository':repository,'ref':ref,'event_name':event})
                    self.assertEqual(actual, expected, (repository,event,ref))
        self.assertNotIn('pull_request_target', workflow)
        self.assertIn('test -n "$ROOFTOPTV_PRIVACY_DENYLIST_JSON"', block)
        self.assertEqual(workflow.count('secrets.PRIVACY_DENYLIST_JSON'), 1)

    def test_browser_and_android_jobs_are_present_without_signing_secrets(self):
        workflow = (ROOT/'.github/workflows/linux-checks.yml').read_text()
        browser = workflow.split('  browser-checks:',1)[1].split('  android-checks:',1)[0]
        android = workflow.split('  android-checks:',1)[1]
        self.assertIn('tools/ci/run-browser-tests.py', browser)
        config = json.loads((ROOT/'tools/ci/browser-suites.json').read_text())
        self.assertGreaterEqual(len(config['suites']), 7)
        for suite in config['suites']:
            self.assertTrue((ROOT/'tools/test'/suite).is_file())
        for task in (':app:assembleDebug', ':app:lintDebug', ':app:lintRelease'):
            self.assertIn(task, android)
        self.assertNotIn('secrets.', android)
        self.assertNotIn('secrets.', browser)
        self.assertNotIn('android_release.ps1', android)
        self.assertIn('unset ROOFTOPTV_KEYSTORE ROOFTOPTV_STORE_PASSWORD ROOFTOPTV_KEY_ALIAS ROOFTOPTV_KEY_PASSWORD', android)

    def test_generated_release_labels_match_authority(self):
        self.assertEqual(versions.synchronize(ROOT), [])

    def test_release_drift_is_detected_and_repaired_without_changing_api(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ('android/app/build.gradle.kts','server/server.py','web/index.html','web/config.html','NOTICE'):
                path = root/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((ROOT/name).read_bytes())
            gradle = root/'android/app/build.gradle.kts'
            gradle.write_text(gradle.read_text(encoding='utf-8').replace('versionName = "0.2.1-beta"','versionName = "9.8.7-fixture"'), encoding='utf-8')
            self.assertEqual(set(versions.synchronize(root)), {'server/server.py','web/index.html','web/config.html','NOTICE'})
            versions.synchronize(root, write=True)
            self.assertEqual(versions.synchronize(root), [])
            tree = ast.parse((root/'server/server.py').read_text(encoding='utf-8'))
            self.assertTrue(any(isinstance(n, ast.Dict) and any(isinstance(k,ast.Constant) and k.value=='version' and isinstance(v,ast.Constant) and v.value==13 for k,v in zip(n.keys,n.values)) for n in ast.walk(tree)))
