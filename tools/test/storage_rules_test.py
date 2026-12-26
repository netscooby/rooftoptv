"""Generic storage namespace, trusted policy and static upgrade migration tests."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('rules', ROOT/'server/storage_rules.py')
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)


class StorageRulesTests(unittest.TestCase):
    def setUp(self):
        (ROOT/'tools/test/.work').mkdir(parents=True,exist_ok=True)

    def test_installed_planner_exclusion_is_migrated_without_execution(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work') as folder:
            source = Path(folder)/'installed-planner.py'
            excluded = '/srv/recordings/foreignapp'
            source.write_text("raise RuntimeError('MUST NOT EXECUTE')\ndef plan():\n"
                              " original = os.path.realpath("+repr(excluded)+")\n"
                              " if os.path.commonpath((rr, original)) == original:\n"
                              "  raise ValueError('excluded data')\n")
            inherited = rules.inherited_installer_exclusions(source)
            self.assertEqual(inherited, [excluded])
            policy = {'locations':[{'path':excluded}], 'application_exclusions':inherited}
            self.assertIn('excluded', rules.path_problem(excluded+'/child', policy))
            self.assertIn('excluded', rules.path_problem('/srv/recordings', policy))

    def test_unrelated_literals_are_not_migrated_as_exclusions(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work') as folder:
            source = Path(folder)/'installed-planner.py'
            source.write_text("def plan():\n original = os.path.realpath('/var/lib/foreignapp')\n return original\n")
            self.assertEqual(rules.inherited_installer_exclusions(source), [])

    def test_foreign_namespaces_and_shared_roots_are_rejected(self):
        for base in rules.APPLICATION_BASES:
            for value in (base, base+'/foreignapp', base+'/foreignapp/child'):
                with self.subTest(path=value):
                    self.assertIsNotNone(rules.path_problem(value, {}))

    def test_own_namespaces_and_dedicated_custom_storage(self):
        for value in ('/var/lib/rooftoptv/recordings', '/srv/recordings/rooftoptv', '/mnt/media/custom'):
            self.assertIsNone(rules.path_problem(value, {}), value)

    def test_custom_approval_and_exclusion_precedence(self):
        approved='/srv/recordings/custom-library'
        policy={'locations':[{'path':approved}], 'forbidden':[]}
        self.assertIsNone(rules.path_problem(approved+'/child', policy))
        policy['application_exclusions']=[approved]
        self.assertIn('excluded', rules.path_problem(approved+'/child',policy))
        self.assertIn('excluded', rules.path_problem('/srv/recordings',policy))

    def test_recording_exclusions_do_not_reject_legitimate_hls_state_plan(self):
        path='/var/lib/rooftoptv/hls'
        policy={'forbidden':[path]}
        self.assertIn('excluded',rules.path_problem(path,policy))
        self.assertIsNone(rules.path_problem(path,policy,recording=False))

    def test_symlink_destination_is_checked(self):
        real=rules.os.path.realpath
        with patch.object(rules.os.path,'realpath',side_effect=lambda p:real('/var/lib/foreignapp' if p=='/alias' else p)):
            self.assertIsNotNone(rules.path_problem('/alias',{}))

    def test_approved_path_cannot_be_retargeted_by_a_symlink(self):
        real=rules.os.path.realpath
        approved='/srv/recordings/rooftoptv'
        with patch.object(rules.os.path,'realpath',side_effect=lambda p:real('/mnt/foreign' if p==approved else p)):
            self.assertIn('symbolic links',rules.path_problem(approved,{'locations':[{'path':approved}]}))

    def test_upgrade_reads_guards_without_executing_installed_code(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work') as folder:
            source=Path(folder)/'server.py'
            source.write_text("raise RuntimeError('MUST NOT EXECUTE')\ndef recording_storage_problem():\n for app in ('foreignapp',):\n  for base in ('/var/lib','/srv/recordings'):\n   pass\n")
            self.assertEqual(rules.inherited_exclusions(source),['/srv/recordings/foreignapp','/var/lib/foreignapp'])
            source.write_text('def recording_storage_problem():\n return None\n')
            self.assertEqual(rules.inherited_exclusions(source),[])

    def test_missing_policy_is_safe_and_foreign_paths_remain_blocked(self):
        with patch.object(rules,'POLICY',str(ROOT/'no-such-policy.json')):
            self.assertIsNotNone(rules.path_problem('/var/lib/foreignapp'))
            self.assertIsNone(rules.path_problem('/var/lib/rooftoptv/recordings'))

    def test_invalid_policy_fails_closed(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work') as folder:
            policy=Path(folder)/'policy.json';policy.write_text('{bad')
            with patch.object(rules,'POLICY',str(policy)):
                self.assertIn('could not verify',rules.path_problem('/var/lib/rooftoptv/recordings'))
            policy.write_text(json.dumps({'locations': [], 'forbidden': ['relative']}))
            with self.assertRaises(ValueError):rules.load_policy(policy)


if __name__ == '__main__': unittest.main()
