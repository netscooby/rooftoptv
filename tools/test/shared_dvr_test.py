"""Preferred-channel and shared-retention fixtures; no tuner or service access."""
import importlib.util
import hashlib
import json
import os
import stat
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]


class DvrStateAndCapacityTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'tools/test/.work').mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / 'tools/test/.work')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        spec = importlib.util.spec_from_file_location('state_capacity_server', ROOT / 'server/server.py')
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root / 'missing.json')):
            spec.loader.exec_module(self.s)
        self.state = self.root / 'dvr.json'
        self.recordings = self.root / 'recordings'
        self.recordings.mkdir()
        self.s.cfg.update(state_file=str(self.state), recordings_dir=str(self.recordings),
                          tuners=2, dvr_pad_start=0, dvr_pad_end=0)
        self.s.get_lineup = lambda favorites=False: [dict(guide='2.1', name='Fixture channel', nextgen=False, hd=True)]
        self.now = time.time()

    def item(self, rid, start, end, status='scheduled'):
        return dict(id=rid, start=self.now+start, end=self.now+end, status=status,
                    guide='2.1', name='Fixture channel', title='Fixture program',
                    ps=self.now+start, pe=self.now+end, post=0)

    def test_recovery_keeps_valid_bookings_and_warning_across_restarts(self):
        good = self.item('good', 3600, 4200)
        bad = dict(self.item('bad', 5000, 5600), desc=None)
        state = {'items': [good, bad], 'series': [{'id': 'good-rule', 'tkey': 'fixture'}]}
        original = json.dumps(state).encode()
        self.state.write_bytes(original)
        # A sidecar must not undo quarantine of an invalid saved entry.
        (self.recordings/'bad').mkdir()
        (self.recordings/'bad/meta.json').write_text(json.dumps(self.item('bad', 5000, 5600, 'done')))
        self.s.dvr_load()
        backup = next(self.root.glob('*.rejected-*.bak'))
        warning = self.s.dvr_state_problem
        self.assertIn(str(backup), warning)
        self.assertIn('items bad', warning)
        for _ in range(2):
            self.s.dvr_load()
            self.assertEqual(self.s.dvr['items'], [good])
            self.assertEqual(self.s.dvr['series'], state['series'])
            with patch.object(self.s, 'drive_problem', return_value=None):
                self.assertEqual(self.s.dvr_view()['problem'], warning)
                self.assertEqual(self.s.status_view()['problem'], warning)
        self.assertEqual(backup.read_bytes(), original)

    def test_unreadable_state_warning_survives_two_restarts_and_verified_restore(self):
        self.state.write_text('{broken')
        self.s.dvr_load()
        warning = self.s.dvr_state_problem
        for _ in range(2):
            self.s.dvr_load()
            self.assertEqual(self.s.dvr_state_problem, warning)
        restored = {'items': [self.item('restored', 3600, 4200)], 'series': []}
        self.state.write_text(json.dumps(restored))
        self.s.dvr_load()
        self.assertIsNone(self.s.dvr_state_problem)
        self.assertEqual(self.s.dvr, restored)
        self.assertTrue(list(self.root.glob('*.unreadable-*.bak')))

    def test_failed_booking_save_returns_error_and_retry_is_durable(self):
        self.s.dvr_save()
        before = self.state.read_bytes()
        body = dict(guide='2.1', ps=self.now+3600, pe=self.now+4200, t='Fixture')
        with patch.object(self.s.os, 'replace', side_effect=OSError('fixture disk full')):
            with self.assertRaisesRegex(OSError, 'could not be saved'):
                self.s.dvr_record(body)
            # Retrying the in-memory duplicate must not report success either.
            with self.assertRaises(OSError):
                self.s.dvr_record(body)
        self.assertEqual(self.state.read_bytes(), before)
        with patch.object(self.s, 'drive_problem', return_value='Fixture storage warning'):
            problem = self.s.dvr_view()['problem']
            self.assertIn('could not be saved', problem)
            self.assertIn('Fixture storage warning', problem)
        item, duplicate = self.s.dvr_record(body)
        self.assertTrue(duplicate)
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'], [item])
        self.assertIsNone(self.s.dvr_state_problem)
        self.assertNotIn('recovery_problem', json.loads(self.state.read_text()))

    def test_extension_retry_applies_once_and_clears_only_save_warning(self):
        item = self.item('fixture', 3600, 4200)
        item.pop('post')
        self.s.dvr['items'] = [item]
        self.s.dvr_state_problem = 'Inspect retained backup'
        self.s.dvr_save()
        before = dict(item)
        with patch.object(self.s.os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.s.dvr_extend('fixture', 30)
        self.assertEqual(item, before)
        with patch.object(self.s, 'drive_problem', return_value=None):
            for view in (self.s.status_view, self.s.dvr_view):
                self.assertIn('could not be saved', view()['problem'])
            self.s.dvr_extend('fixture', 30)
            for view in (self.s.status_view, self.s.dvr_view):
                self.assertEqual(view()['problem'], 'Inspect retained backup')
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'][0], dict(before, end=before['end']+1800, post=30))
        self.assertEqual(self.s.dvr_state_problem, 'Inspect retained backup')

    def test_toggle_retry_preserves_pending_jobs_until_saved(self):
        rule = {'id': 'rule', 'tkey': 'fixture'}
        item = dict(self.item('pending', 3600, 4200), rule='rule')
        owner = dict(job=item, launched=False, resume=False, stop=False, cancelled=False)
        self.s.dvr_jobs['pending'] = owner
        self.s.dvr.update(items=[item], series=[rule])
        for enabled in (False, True):
            with patch.object(self.s.os, 'replace', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    self.s.series_toggle('rule')
            self.assertEqual(rule.get('enabled', True), not enabled)
            if not enabled:
                self.assertEqual(self.s.dvr['items'], [item])
                self.assertFalse(owner['stop'])
                self.assertNotIn('cancel_requested', item)
            self.assertEqual(self.s.series_toggle('rule')['enabled'], enabled)
            self.assertTrue(owner['stop'])
            self.assertEqual(self.s.dvr['items'], [])
            self.assertEqual(json.loads(self.state.read_text())['series'][0]['enabled'], enabled)

    @staticmethod
    def fail_directory_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError('directory sync')

    @unittest.skipIf(os.name == 'nt', 'Directory sync is POSIX only')
    def test_retryable_saves_without_hard_links_survive_directory_close_error(self):
        item = self.item('fixture', 3600, 4200)
        end = item['end']
        rule = dict(id='rule', tkey='fixture', enabled=True)
        self.s.dvr.update(items=[item], series=[rule])
        self.s.dvr_save()
        close = os.close

        def fail_close(fd):
            directory = stat.S_ISDIR(os.fstat(fd).st_mode)
            close(fd)
            if directory:
                raise OSError('directory close')

        with patch.object(self.s.os, 'link', side_effect=OSError('hard links unsupported')), \
                patch.object(self.s.os, 'close', side_effect=fail_close):
            self.s.dvr_extend('fixture', 30)
            self.assertEqual(item['end'], end + 1800)
            self.assertFalse(self.s.series_toggle('rule')['enabled'])
            self.assertIsNone(self.s.dvr_save_problem)
        self.assertFalse(list(self.root.glob('*.rollback-*')))
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'][0]['end'], end + 1800)
        self.assertFalse(self.s.dvr['series'][0]['enabled'])

    @unittest.skipIf(os.name == 'nt', 'Directory sync is POSIX only')
    def test_incomplete_rollback_copy_aborts_before_replacement(self):
        item = self.item('fixture', 3600, 4200)
        self.s.dvr['items'] = [item]
        self.s.dvr_save()
        before = self.state.read_bytes()
        with patch.object(self.s.shutil, 'copyfileobj', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.s.dvr_extend('fixture', 30)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(item, json.loads(before)['items'][0])
        self.assertFalse(list(self.root.glob('*.rollback-*')))

    @unittest.skipIf(os.name == 'nt', 'Directory sync is POSIX only')
    def test_directory_sync_failure_restores_extension_before_restart(self):
        item = self.item('fixture', 3600, 4200)
        self.s.dvr['items'] = [item]
        self.s.dvr_save()
        original = self.state.read_bytes()
        with patch.object(self.s.os, 'fsync', side_effect=self.fail_directory_sync):
            with self.assertRaisesRegex(OSError, 'could not be saved'):
                self.s.dvr_extend('fixture', 30)
        self.assertEqual(self.state.read_bytes(), original)
        self.assertFalse(list(self.root.glob('*.rollback-*')))
        self.s.dvr_load()
        self.s.dvr_extend('fixture', 30)
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'], [dict(item, end=item['end']+1800, post=30)])

    @unittest.skipIf(os.name == 'nt', 'Directory sync is POSIX only')
    def test_directory_sync_failure_restores_series_and_bookings_before_restart(self):
        rule = dict(id='rule', tkey='fixture', enabled=True)
        booking = dict(self.item('pending', 3600, 4200), rule='rule')
        self.s.dvr.update(items=[booking], series=[rule])
        for enabled in (False, True):
            self.s.dvr_save()
            original = self.state.read_bytes()
            with patch.object(self.s.os, 'fsync', side_effect=self.fail_directory_sync):
                with self.assertRaises(OSError):
                    self.s.series_toggle('rule')
            self.assertEqual(self.state.read_bytes(), original)
            self.s.dvr_load()
            self.assertEqual(self.s.dvr['series'][0]['enabled'], not enabled)
            self.assertEqual(self.s.dvr['items'], [booking] if not enabled else [])
            self.s.series_toggle('rule')
            self.s.dvr_load()
            self.assertEqual(self.s.dvr['series'][0]['enabled'], enabled)
            self.assertEqual(self.s.dvr['items'], [])
            self.assertFalse(list(self.root.glob('*.rollback-*')))

    @unittest.skipIf(os.name == 'nt', 'Directory sync is POSIX only')
    def test_failed_restore_preserves_applied_state_and_warns_against_retry(self):
        item = self.item('fixture', 3600, 4200)
        self.s.dvr['items'] = [item]
        self.s.dvr_save()
        original = self.state.read_bytes()
        replace = os.replace
        def fail_restore(src, dst):
            if '.rollback-' in src:
                raise OSError('restore failed')
            replace(src, dst)
        with patch.object(self.s.os, 'replace', side_effect=fail_restore), \
                patch.object(self.s.os, 'fsync', side_effect=self.fail_directory_sync):
            self.s.dvr_extend('fixture', 30)
        self.assertIn('durability is unconfirmed', self.s.dvr_view()['problem'])
        self.assertEqual(next(self.root.glob('*.rollback-*')).read_bytes(), original)
        self.assertEqual(json.loads(self.state.read_text())['items'], [item])
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'][0]['post'], 30)

    @unittest.skipIf(os.name == 'nt', 'Directory sync is POSIX only')
    def test_applied_warning_survives_failed_followup_saves(self):
        for action in ('toggle', 'extend'):
            with self.subTest(action=action):
                item = self.item('fixture', 3600, 4200)
                rule = dict(id='rule', tkey='fixture', enabled=True)
                self.s.dvr.update(items=[item], series=[rule])
                self.s.guide['channels'] = {'2.1': [dict(s=self.now+3600, e=self.now+4200, t='Other')]}
                self.s.dvr_save()
                replace = os.replace
                def fail_after_replace(src, dst):
                    if '.rollback-' in src or fail_after_replace.applied:
                        raise OSError('fixture failure')
                    replace(src, dst)
                    fail_after_replace.applied = True
                fail_after_replace.applied = False
                with patch.object(self.s.os, 'replace', side_effect=fail_after_replace), \
                        patch.object(self.s.os, 'fsync', side_effect=self.fail_directory_sync), \
                        patch('builtins.print') as log:
                    if action == 'toggle':
                        self.assertFalse(self.s.series_toggle('rule')['enabled'])
                    else:
                        self.s.dvr_extend('fixture', 30)
                    self.s.rping('fixture', 'viewer', '192.0.2.1', 20)
                    with self.assertRaisesRegex(OSError, 'latest DVR change could not be saved'):
                        self.s.dvr_cancel('fixture')
                    for view in (self.s.dvr_view, self.s.status_view):
                        warning = view()['problem']
                        self.assertIn('durability is unconfirmed', warning)
                        self.assertIn('Do not repeat', warning)
                        self.assertNotIn('check storage and retry', warning)
                    backup = next(self.root.glob('*.rollback-*'))
                    self.assertIn(str(backup), str(log.call_args_list))
                self.assertTrue(self.s.dvr_save())
                self.assertIsNone(self.s.dvr_applied_problem)
                self.assertTrue(backup.exists())
                backup.unlink()

    def test_failed_cancel_or_series_delete_restores_booking_and_worker(self):
        for action in ('cancel', 'delete'):
            with self.subTest(action=action):
                rule = dict(id='rule', tkey='fixture', enabled=True)
                item = dict(self.item('pending', 3600, 4200), rule='rule')
                owner = dict(job=item, launched=False, resume=False, stop=False, cancelled=False)
                self.s.dvr_jobs['pending'] = owner
                self.s.dvr.update(items=[item], series=[rule])
                self.s.dvr_save()
                operation = (lambda: self.s.dvr_cancel('pending')) if action == 'cancel' else (
                    lambda: self.s.series_delete('rule'))
                with patch.object(self.s.os, 'replace', side_effect=OSError('disk full')):
                    with self.assertRaises(OSError):
                        operation()
                self.assertEqual(self.s.dvr['items'], [item])
                self.assertEqual(self.s.dvr['series'], [rule])
                self.assertNotIn('skip', rule)
                self.assertNotIn('cancel_requested', item)
                self.assertFalse(owner['stop'])
                operation()
                self.assertTrue(owner['stop'])
                self.s.dvr_load()
                self.assertFalse(self.s.dvr['items'])
                if action == 'cancel':
                    self.assertEqual(len(self.s.dvr['series'][0]['skip']), 1)
                else:
                    self.assertFalse(self.s.dvr['series'])

    def test_active_cancellation_waits_for_successful_save(self):
        item = self.item('active', -10, 4200, 'recording')
        owner = dict(job=item, launched=True, resume=False, stop=False, cancelled=False)
        self.s.dvr_jobs['active'] = owner
        self.s.dvr['items'] = [item]
        self.s.dvr_save()
        with patch.object(self.s.os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.s.dvr_cancel('active')
        self.assertFalse(owner['stop'])
        self.assertFalse(owner['cancelled'])
        self.assertNotIn('cancel_requested', item)
        self.s.dvr_cancel('active')
        self.assertTrue(owner['stop'])
        self.assertTrue(json.loads(self.state.read_text())['items'][0]['cancel_requested'])

    def test_failed_delete_can_retry_after_media_removal_and_restart(self):
        item = self.item('finished', -200, -100, 'done')
        self.s.dvr['items'] = [item]
        directory = self.recordings/'finished'
        directory.mkdir()
        (directory/'meta.json').write_text(json.dumps(item))
        self.s.dvr_save()
        with patch.object(self.s.os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.s.dvr_delete('finished')
        self.assertFalse(directory.exists())
        self.assertEqual(self.s.dvr['items'], [item])
        self.s.dvr_load()
        self.s.dvr_delete('finished')
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'], [])

    def test_series_scan_processes_all_matches_and_cleanup_with_one_failed_save(self):
        self.s.dvr['series'] = [dict(id='rule', tkey='fixture')]
        self.s.dvr['items'] = [dict(self.item('obsolete', 1500, 1800), rule='rule', title='Old')]
        self.s.guide['channels'] = {'2.1': [
            dict(s=self.now+3600*i, e=self.now+3600*i+600, t='Fixture', st=str(i))
            for i in range(1, 7)]}
        with patch.object(self.s.os, 'replace', side_effect=OSError('disk full')) as replace:
            result = self.s.series_scan()
            replace.assert_called_once()
        self.assertEqual(result, {'added': 6, 'removed': 1})
        self.assertEqual(len(self.s.dvr['items']), 6)
        self.assertIn('could not be saved', self.s.dvr_view()['problem'])
        self.s.series_scan()
        self.s.dvr_load()
        self.assertEqual(len(self.s.dvr['items']), 6)
        self.assertIsNone(self.s.dvr_save_problem)

    def test_metadata_warning_clears_after_repair_without_clearing_recovery(self):
        directory = self.recordings/'repaired'
        directory.mkdir()
        path = directory/'meta.json'
        path.write_text('broken')
        self.state.write_text(json.dumps({'items': [], 'series': [],
            'recovery_problem': 'Inspect backup ' + self.s.DVR_METADATA_WARNING}))
        self.s.dvr_load()
        self.assertIn('recording metadata', self.s.dvr_view()['problem'])
        self.assertEqual(json.loads(self.state.read_text())['recovery_problem'], 'Inspect backup')
        item = self.item('repaired', -200, -100, 'done')
        path.write_text(json.dumps(item))
        with patch.object(self.s, 'drive_problem', return_value=None):
            for _ in range(3):
                self.s.dvr_load()
                self.assertEqual(self.s.dvr['items'], [item])
                self.assertEqual(self.s.dvr_view()['problem'], 'Inspect backup')

    def test_pausing_series_persists_starting_job_cancellation_without_guide(self):
        item = dict(self.item('starting', -10, 4200, 'recording'), rule='rule')
        owner = dict(job=item, launched=False, resume=False, stop=False, cancelled=False)
        self.s.dvr_jobs['starting'] = owner
        self.s.dvr.update(items=[item], series=[dict(id='rule', tkey='fixture')])
        self.s.series_toggle('rule')
        self.assertTrue(owner['stop'])
        self.assertTrue(json.loads(self.state.read_text())['items'][0]['cancel_requested'])
        with patch.object(self.s, 'finish_recording') as finish, patch.object(self.s, 'start_recording') as start:
            self.s.dvr_load()
            start.assert_not_called()
            finish.assert_called_once_with(self.s.dvr['items'][0], cancelled=True)

    def test_old_save_warning_clears_on_successful_load(self):
        self.state.write_text(json.dumps({'items': [], 'series': [],
                                         'recovery_problem': self.s.DVR_SAVE_WARNING}))
        self.s.dvr_load()
        self.assertIsNone(self.s.dvr_state_problem)
        self.assertNotIn('recovery_problem', json.loads(self.state.read_text()))

    def test_failed_series_save_does_not_report_success_on_duplicate_retry(self):
        with patch.object(self.s.os, 'replace', side_effect=OSError('fixture disk full')):
            for _ in range(2):
                with self.assertRaises(OSError):
                    self.s.series_add({'title': 'Fixture'})
        self.assertEqual(len(self.s.dvr['series']), 1)

    def test_delete_with_missing_root_or_unmounted_drive_preserves_entry_and_files(self):
        item = self.item('fixture-delete', -200, -100, 'done')
        self.s.dvr['items'] = [item]
        self.recordings.rmdir()
        with patch.object(self.s, 'export_remove') as export:
            with self.assertRaisesRegex(OSError, 'storage is unavailable'):
                self.s.dvr_delete(item['id'])
            export.assert_not_called()
        self.recordings.mkdir()
        self.s.cfg['recordings_require_mount'] = True
        with patch.object(self.s, 'recordings_on_mounted_drive', return_value=False), \
                patch.object(self.s.shutil, 'rmtree') as remove:
            with self.assertRaisesRegex(OSError, 'not mounted'):
                self.s.dvr_delete(item['id'])
            remove.assert_not_called()
        self.assertEqual(self.s.dvr['items'], [item])

    def test_delete_can_free_space_on_full_accessible_drive(self):
        item = self.item('fixture-delete', -200, -100, 'done')
        self.s.dvr['items'] = [item]
        with patch.object(self.s, 'drive_problem', return_value='nearly full'):
            self.s.dvr_delete(item['id'])
        self.assertEqual(self.s.dvr['items'], [])

    def test_bad_series_fields_are_quarantined_without_losing_other_rules_or_bookings(self):
        malformed = [('tkey', ''), ('kw', None), ('kw', ['word']), ('skip', None), ('skip', [{}]),
                     ('post', '10'), ('post', float('inf')), ('post', 10**400),
                     ('skip', [{'k': 'fixture', 's': 10**400}]), ('enabled', 'yes'), ('guide', [])]
        for key, value in malformed:
            with self.subTest(key=key, value=value):
                bad = {'id': 'bad-rule', 'tkey': 'fixture', key: value}
                good = {'id': 'good-rule', 'tkey': 'fixture'}
                booking = dict(self.item('kept', 3600, 4200), rule='bad-rule')
                self.state.write_text(json.dumps({'items': [booking], 'series': [bad, good]}))
                self.s.dvr_load()
                self.assertEqual(self.s.dvr['series'], [good])
                self.s.guide['channels'] = {'2.1': [dict(s=self.now+3600, e=self.now+4200, t='Other')]}
                self.assertIsNotNone(self.s.series_scan())
                self.s.dvr_load()
                self.assertIsNotNone(self.s.series_scan())
                self.assertEqual(self.s.dvr['items'], [booking])
                self.assertIn('series bad-rule', self.s.dvr_state_problem)

    def test_runtime_bad_rule_does_not_stop_healthy_rule_scheduling(self):
        bad = {'id': 'bad-rule', 'kw': ['invalid']}
        good = {'id': 'good-rule', 'tkey': 'fixture'}
        self.s.dvr['series'] = [bad, good]
        booking = dict(self.item('kept', 3600, 4200), rule='bad-rule', title='Other')
        self.s.dvr['items'] = [booking]
        self.s.guide['channels'] = {'2.1': [dict(s=self.now+5000, e=self.now+5600, t='Fixture')]}
        result = self.s.series_scan()
        self.assertEqual(result['added'], 1)
        self.assertIn(booking, self.s.dvr['items'])
        self.assertEqual(len(self.s.dvr['items']), 2)
        self.assertIn('bad-rule', self.s.dvr_state_problem)
        self.assertEqual([r['id'] for r in self.s.dvr_view()['series']], ['good-rule'])

    def test_empty_description_is_valid(self):
        item = dict(self.item('valid', 3600, 4200), desc='')
        self.state.write_text(json.dumps({'items': [item], 'series': []}))
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'], [item])
        self.assertIsNone(self.s.dvr_state_problem)

    def test_recovery_backup_sync_failure_preserves_source_and_blocks_mutations(self):
        good = self.item('good', 3600, 4200)
        original = json.dumps({'items': [good, {'id': 'bad'}], 'series': []}).encode()
        self.state.write_bytes(original)
        with patch.object(self.s.os, 'fsync', side_effect=OSError('fixture backup sync failure')):
            self.s.dvr_load()
        self.assertEqual(self.state.read_bytes(), original)
        self.assertEqual(self.s.dvr['items'], [good])
        self.assertTrue(self.s.dvr_save_blocked)
        with self.assertRaises(OSError):
            self.s.dvr_record(dict(guide='2.1', ps=self.now+5000, pe=self.now+5600))

    def test_mixed_invalid_entries_and_nonfinite_times_preserve_both_warnings(self):
        item = dict(self.item('nonfinite', -100, 100, 'recording'), end=float('nan'))
        original = json.dumps({'items': [item, {'id': 'bad'}], 'series': []}).encode()
        self.state.write_bytes(original)
        with patch.object(self.s, 'start_recording') as start:
            self.s.dvr_load()
        start.assert_not_called()
        self.assertEqual(self.s.dvr['items'][0]['status'], 'failed')
        warning = self.s.dvr_state_problem
        self.assertIn('items bad', warning)
        self.assertIn('numbers were repaired', warning)
        self.assertEqual(len(list(self.root.glob('*.bak'))), 2)
        for backup in self.root.glob('*.bak'):
            self.assertEqual(backup.read_bytes(), original)
        self.s.dvr_load()
        self.assertEqual(self.s.dvr_state_problem, warning)

    def test_delete_failure_retains_entry_and_reports_error(self):
        item = self.item('fixture-delete', 1000, 1600, 'done')
        self.s.dvr['items'] = [item]
        directory = self.recordings / item['id']
        directory.mkdir()
        (directory / 'meta.json').write_text(json.dumps(item))
        with patch.object(self.s.shutil, 'rmtree', side_effect=PermissionError('fixture denied')), \
                patch.object(self.s, 'dvr_save') as save:
            with self.assertRaisesRegex(OSError, 'library entry was retained'):
                self.s.dvr_delete(item['id'])
        save.assert_not_called()
        self.assertEqual(self.s.dvr['items'], [item])
        self.assertTrue((directory / 'meta.json').exists())
        self.s.dvr_delete(item['id'])
        self.assertEqual(self.s.dvr['items'], [])
        self.assertFalse(directory.exists())

    def test_delete_absent_media_removes_stale_entry(self):
        item = self.item('fixture-delete', 1000, 1600, 'done')
        self.s.dvr['items'] = [item]
        self.s.dvr_delete(item['id'])
        self.assertEqual(self.s.dvr['items'], [])

    def test_delete_nested_missing_file_keeps_entry(self):
        item = self.item('fixture-delete', 1000, 1600, 'done')
        self.s.dvr['items'] = [item]
        (self.recordings / item['id']).mkdir()
        with patch.object(self.s.shutil, 'rmtree', side_effect=FileNotFoundError('fixture nested race')):
            with self.assertRaisesRegex(OSError, 'library entry was retained'):
                self.s.dvr_delete(item['id'])
        self.assertEqual(self.s.dvr['items'], [item])

    def test_unknown_host_refreshes_addresses_at_bounded_rate(self):
        self.s.cfg['allowed_hosts'] = ['fixture.example']
        with patch.object(self.s, 'local_hosts', side_effect=[{'192.0.2.1'}, {'192.0.2.2'}]) as discover, \
                patch.object(self.s.time, 'monotonic', return_value=100) as clock:
            self.assertTrue(self.s.valid_host('192.0.2.1:8108'))
            self.assertFalse(self.s.valid_host('192.0.2.2:8108'))
            self.assertFalse(self.s.valid_host('attacker.invalid'))
            self.assertEqual(discover.call_count, 1)
            clock.return_value = 105
            self.assertTrue(self.s.valid_host('192.0.2.2:8108'))
            self.assertFalse(self.s.valid_host('192.0.2.1:8108'))
            self.assertTrue(self.s.valid_host('FIXTURE.EXAMPLE:8108'))
            self.assertEqual(discover.call_count, 2)

    def test_host_refresh_failure_is_closed_and_rate_limited(self):
        self.s._local_hosts = {'localhost'}
        self.s._local_hosts_checked = 100
        with patch.object(self.s, 'local_hosts', side_effect=OSError('fixture denied')) as discover, \
                patch.object(self.s.time, 'monotonic', return_value=105):
            self.assertFalse(self.s.valid_host('attacker.invalid'))
            self.assertFalse(self.s.valid_host('attacker.invalid'))
            self.assertTrue(self.s.valid_host('localhost:8108'))
            self.assertFalse(self.s.valid_host('bad.invalid/path'))
            self.assertEqual(discover.call_count, 1)

    def test_truncated_state_is_preserved_before_replacement_and_warns(self):
        original = b'{"items": [], "series": ['
        self.state.write_bytes(original)
        self.s.dvr_load()
        backups = list(self.root.glob('dvr.json.unreadable-*.bak'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)
        saved = json.loads(self.state.read_text())
        self.assertEqual(saved['items'], [])
        self.assertEqual(saved['series'], [])
        self.assertEqual(saved['recovery_problem'], self.s.dvr_state_problem)
        with patch.object(self.s, 'drive_problem', return_value=None):
            self.assertIn('DVR state could not be loaded', self.s.status_view()['problem'])
        self.s.dvr_save()
        self.assertEqual(backups[0].read_bytes(), original)

    def test_failed_recovery_copy_blocks_later_saves(self):
        original = b'{"items": ['
        self.state.write_bytes(original)
        with patch.object(self.s.shutil, 'copyfile', side_effect=OSError('fixture backup failure')):
            self.s.dvr_load()
        self.s.dvr['series'].append({'id': 'fixture-rule', 'tkey': 'fixture'})
        self.s.dvr_save()
        self.assertEqual(self.state.read_bytes(), original)
        self.assertTrue(self.s.dvr_save_blocked)
        self.assertIn('state saving is disabled', self.s.dvr_state_problem)
        self.state.write_text('{"items": [], "series": [{"id": "restored-rule", "tkey": "fixture"}]}')
        self.s.dvr_load()
        self.assertFalse(self.s.dvr_save_blocked)
        self.assertIsNone(self.s.dvr_state_problem)
        self.assertEqual(self.s.dvr['series'], [{'id': 'restored-rule', 'tkey': 'fixture'}])

    def test_unreadable_state_blocks_saves_if_copy_also_fails(self):
        self.state.write_text('{"items": [], "series": []}')
        original = self.state.read_bytes()
        with patch('builtins.open', side_effect=PermissionError('fixture read failure')), \
                patch.object(self.s.shutil, 'copyfile', side_effect=PermissionError('fixture copy failure')):
            self.s.dvr_load()
        self.s.dvr_save()
        self.assertEqual(self.state.read_bytes(), original)
        self.assertTrue(self.s.dvr_save_blocked)

    def test_invalid_structure_is_preserved(self):
        for original in ('[]', '{"items": null}', '{"items": [null]}', '{"series": [null]}'):
            with self.subTest(original=original):
                self.state.write_text(original)
                self.s.dvr_load()
                self.assertTrue(any(p.read_text() == original for p in self.root.glob('*.bak')))
                self.assertIsNotNone(self.s.dvr_state_problem)

    def test_missing_and_valid_state_load_without_warning(self):
        self.s.dvr_load()
        self.assertIsNone(self.s.dvr_state_problem)
        expected = {'items': [self.item('fixture', 3600, 4200)], 'series': [{'id': 'fixture-rule', 'tkey': 'fixture'}]}
        self.state.write_text(json.dumps(expected))
        self.s.dvr_load()
        self.assertEqual(self.s.dvr, expected)
        self.assertIsNone(self.s.dvr_state_problem)

    def test_malformed_recording_fields_preserve_state_and_warn_without_resuming(self):
        valid = self.item('fixture', 100, 200, 'recording')
        malformed = [{'id': 'fixture', 'status': 'recording'}]
        for key in ('id', 'status', 'start', 'end', 'ps', 'pe', 'guide', 'name', 'title'):
            malformed.append({k: v for k, v in valid.items() if k != key})
        for key, value in (('id', []), ('id', '../outside'), ('status', []), ('status', 'unknown'),
                           ('end', None), ('end', '200'), ('start', True), ('ps', {}), ('pe', []),
                           ('guide', 2.1), ('guide', 'invalid'), ('title', None), ('name', []),
                           ('post', '10'), ('pos', {}), ('rule', []), ('note', []),
                           ('cancel_requested', 'false')):
            malformed.append(dict(valid, **{key: value}))
        for item in malformed:
            with self.subTest(item=item), patch.object(self.s, 'start_recording') as start, \
                    patch.object(self.s, 'finish_recording') as finish:
                self.s.dvr.update(items=[], series=[])
                original = json.dumps({'items': [item], 'series': []}).encode()
                self.state.write_bytes(original)
                self.s.dvr_load()
                self.assertEqual(self.s.dvr['items'], [])
                self.assertTrue(any(p.read_bytes() == original for p in self.root.glob('*.bak')))
                self.assertIsNotNone(self.s.dvr_state_problem)
                start.assert_not_called()
                finish.assert_not_called()
                with patch.object(self.s, 'drive_problem', return_value=None):
                    self.assertIn('DVR state could not be loaded', self.s.status_view()['problem'])

    def test_invalid_entry_preserves_independent_saved_entries(self):
        original = {'items': [self.item('valid', 100, 200), {'id': 'broken', 'status': 'recording'}],
                    'series': [{'id': 'fixture-rule', 'tkey': 'fixture'}]}
        self.state.write_text(json.dumps(original))
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'], original['items'][:1])
        self.assertEqual(self.s.dvr['series'], original['series'])
        self.assertIn('items broken', self.s.dvr_state_problem)
        self.assertEqual(json.loads(next(self.root.glob('*.bak')).read_text()), original)

    def test_malformed_entry_and_failed_backup_block_all_state_saves(self):
        original = b'{"items":[{"id":"fixture","status":"recording"}],"series":[]}'
        self.state.write_bytes(original)
        with patch.object(self.s.shutil, 'copyfile', side_effect=PermissionError('fixture denied')):
            self.s.dvr_load()
        self.s.dvr['series'].append({'id': 'fixture-rule', 'tkey': 'fixture'})
        self.s.dvr_save()
        self.assertTrue(self.s.dvr_save_blocked)
        self.assertEqual(self.state.read_bytes(), original)
        self.assertIn('state saving is disabled', self.s.dvr_state_problem)

    def test_duplicate_and_invalid_saved_ids_are_rejected_before_publication(self):
        valid = self.item('fixture', 100, 200)
        states = [{'items': [valid, dict(valid)], 'series': []},
                  {'items': [], 'series': [{}]}, {'items': [], 'series': [{'id': []}]},
                  {'items': [], 'series': [{'id': 'fixture', 'tkey': 'fixture'}, {'id': 'fixture', 'tkey': 'fixture'}]}]
        for state in states:
            with self.subTest(state=state):
                self.s.dvr.update(items=[], series=[])
                self.state.write_text(json.dumps(state))
                self.s.dvr_load()
                expected_items = state['items'][:1] if state['items'] else []
                expected_series = state['series'][:1] if state['series'] and state['series'][0].get('id') == 'fixture' else []
                self.assertEqual(self.s.dvr['items'], expected_items)
                self.assertEqual(self.s.dvr['series'], expected_series)
                self.assertIsNotNone(self.s.dvr_state_problem)

    def test_invalid_sidecars_are_retained_and_do_not_hide_valid_recovered_media(self):
        invalid = {'bad-list': [], 'bad-fields': {'status': 'recording'},
                   'bad-time': dict(self.item('ignored', 100, 200), end=None)}
        for name, metadata in invalid.items():
            directory = self.recordings / name
            directory.mkdir()
            (directory/'meta.json').write_text(json.dumps(metadata))
        good = self.item('good', -200, -100, 'done')
        directory = self.recordings/'good'
        directory.mkdir()
        (directory/'meta.json').write_text(json.dumps(good))
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'], [good])
        self.assertIn('recording metadata', self.s.dvr_view()['problem'])
        for name, metadata in invalid.items():
            self.assertEqual(json.loads((self.recordings/name/'meta.json').read_text()), metadata)

    def test_valid_legacy_records_resume_and_optional_fields_are_preserved(self):
        item = self.item('fixture', -100, 100, 'recording')
        item.pop('post')  # Older records can omit fields with runtime defaults.
        item['extra_field'] = {'retained': True}
        state = {'items': [item], 'series': [{'id': 'fixture-rule', 'tkey': 'fixture'}]}
        self.state.write_text(json.dumps(state))
        with patch.object(self.s, 'start_recording') as start:
            self.s.dvr_load()
        start.assert_called_once_with(item, resume=True)
        self.assertEqual(self.s.dvr, state)
        self.assertEqual(json.loads(self.state.read_text()), state)
        self.assertIsNone(self.s.dvr_state_problem)

    def test_nonfinite_legacy_times_are_backed_up_and_failed_without_resuming(self):
        item = dict(self.item('fixture', -100, 100, 'recording'), end=float('nan'))
        original = json.dumps({'items': [item], 'series': []}).encode()
        self.state.write_bytes(original)
        with patch.object(self.s, 'start_recording') as start:
            self.s.dvr_load()
        start.assert_not_called()
        self.assertEqual(self.s.dvr['items'][0]['status'], 'failed')
        self.assertEqual(self.s.dvr['items'][0]['end'], 0)
        self.assertEqual(next(self.root.glob('*.nonfinite-*.bak')).read_bytes(), original)
        self.s.dvr_load()
        self.assertEqual(self.s.dvr['items'][0]['status'], 'failed')

    def test_save_syncs_before_replacing_and_preserves_state_on_sync_failure(self):
        events = []
        replace_file = self.s.os.replace
        with patch.object(self.s.os, 'fsync', side_effect=lambda fd: events.append('sync')), \
                patch.object(self.s.os, 'replace', side_effect=lambda *args: (events.append('replace'), replace_file(*args))):
            self.s.dvr_save()
        self.assertEqual(events, ['sync', 'replace'] + ([] if os.name == 'nt' else ['sync']))
        self.state.write_text('original')
        with patch.object(self.s.os, 'fsync', side_effect=OSError('fixture sync failure')), \
                patch.object(self.s.os, 'replace') as replace:
            self.s.dvr_save()
        replace.assert_not_called()
        self.assertEqual(self.state.read_text(), 'original')

    def test_unrelated_overbooking_does_not_block_new_booking(self):
        self.s.dvr['items'] = [self.item(str(i), 1000, 1600) for i in range(3)]
        item, duplicate = self.s.dvr_record(dict(guide='2.1', ps=self.now+10000, pe=self.now+11000, t='Fixture program'))
        self.assertFalse(duplicate)
        self.assertIn(item, self.s.dvr['items'])
        with self.assertRaises(RuntimeError):
            self.s.dvr_record(dict(guide='2.1', ps=self.now+1200, pe=self.now+1500))

    def test_overlap_beginning_before_request_and_boundary_bookings(self):
        self.s.dvr['items'] = [self.item(str(i), 1000, 1600) for i in range(2)]
        self.assertTrue(self.s.over_capacity(self.now+1100, self.now+1200))
        self.assertFalse(self.s.over_capacity(self.now+1600, self.now+1800))
        self.assertFalse(self.s.over_capacity(self.now+800, self.now+1000))
        for item in self.s.dvr['items']:
            item['status'] = 'done'
        self.assertFalse(self.s.over_capacity(self.now+1100, self.now+1200))

    def test_conflicting_extension_does_not_mutate_or_save(self):
        self.s.dvr['items'] = [self.item('a', 1000, 1600, 'recording'),
                               self.item('b', 1000, 1600), self.item('c', 1700, 2300)]
        self.s.dvr_extend('a', 10)
        before = dict(self.s.dvr['items'][1])
        with patch.object(self.s, 'dvr_save') as save, self.assertRaises(RuntimeError):
            self.s.dvr_extend('b', 10)
        save.assert_not_called()
        self.assertEqual(self.s.dvr['items'][1], before)

    def test_extension_excludes_own_reservation_and_unrelated_conflicts(self):
        self.s.cfg['tuners'] = 1
        self.s.dvr['items'] = [self.item('a', 1000, 1600), self.item('b', 2200, 2800),
                               self.item('c', 10000, 11000), self.item('d', 10000, 11000)]
        self.s.dvr_extend('a', 10)
        self.assertEqual(self.s.dvr['items'][0]['end'], self.now+2200)
        with self.assertRaises(RuntimeError):
            self.s.dvr_extend('a', 1)


class WorkOrderTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'tools/test/.work').mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / 'tools/test/.work')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        spec = importlib.util.spec_from_file_location('workorder_server', ROOT / 'server/server.py')
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root / 'config.json')):
            spec.loader.exec_module(self.s)
        self.s.cfg.update(recordings_dir=str(self.root), state_file=str(self.root / 'dvr.json'), recordings_require_mount=False, dvr_min_free_gb=0)
        self.lineup = [dict(guide=g, name=g, hd=True, nextgen=False, url='http://fixture/' + g) for g in ('2.1', '17.1')]
        self.s.get_lineup = lambda favorites=False: self.lineup
        self.s.drive_problem = lambda: None
        self.now = time.time()
        self.future = self.now + 3600
        self.s.guide['channels'] = {g: [dict(s=self.future, e=self.future+1800, t='Game', st='A at B', d='same event')] for g in ('2.1', '17.1')}

    def book(self, preferences=(), guide=''):
        self.s.cfg['series_preferred_channels'] = list(preferences)
        self.s.series_add(dict(title='Game', guide=guide))
        return self.s.dvr['items'][0]

    def source(self, profile='live'):
        directory = self.root / 'live'
        directory.mkdir()
        (directory / 'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:4,\nseg_0.ts\n')
        (directory / 'seg_0.ts').write_bytes(b'G' + b'\0'*187)
        proc = Mock(); proc.poll.return_value = None
        source = dict(key='17.1', channel=self.s.channel_key('17.1'), generation='capture-one', dir=str(directory), proc=proc,
                      viewers={}, starting=False, ready=True, managed_segments=True, capture_policy=self.s.capture_policy(profile))
        self.s.streams['17.1'] = source
        r = dict(channel=self.s.channel_key('17.1'), job_token=object())
        with patch.object(self.s.shutil, 'which', return_value='ffprobe'):
            attached = self.s.attach_shared_recording({}, r)
        return source, r, attached






    def test_dependency_protects_stop_preemption_and_release(self):
        source, r, attached = self.source()
        self.assertTrue(attached)
        self.assertEqual(r['next_sequence'], 1)
        self.assertFalse(self.s.stop_stream('17.1', only_empty=True))
        self.assertIsNone(self.s.stream_broker.preemption_victim())
        self.assertEqual(self.s.release_live_stream('17.1', 'capture-one')[1], 409)
        self.assertFalse(self.s.stream_broker.idle_eligible(source))
        self.s.detach_shared_recording(r)
        self.assertTrue(self.s.stream_broker.idle_eligible(source))

    def test_multiview_and_changed_policy_rejected(self):
        source, r, attached = self.source('mv')
        self.assertFalse(attached)
        source['capture_policy'] = self.s.capture_policy()
        self.s.cfg['video_bitrate'] = '9M'
        with patch.object(self.s.shutil, 'which', return_value='ffprobe'):
            self.assertFalse(self.s.attach_shared_recording({}, r))

    def test_retention_blocks_eviction_until_acknowledged(self):
        source, r, _ = self.source()
        directory = Path(source['dir'])
        for n in (1, 20):
            (directory / ('seg_%d.ts' % n)).write_bytes(b'x')
        (directory / 'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:20\n#EXTINF:4,\nseg_20.ts\n')
        self.s.evict_live_segments(source)
        self.assertTrue((directory / 'seg_1.ts').exists())
        r['next_sequence'] = 21
        self.s.evict_live_segments(source)
        self.assertFalse((directory / 'seg_1.ts').exists())

    def test_checkpoint_recovery_excludes_uncommitted_and_missing_suffix(self):
        data = b'fixture'
        entry = dict(sequence=9, file='seg_00000.ts', seconds=12, bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        (self.root / entry['file']).write_bytes(data)
        (self.root / 'seg_00001.ts').write_bytes(b'uncommitted')
        cp = dict(generation='one', boundary=9, entries=[entry])
        (self.root / 'retention.json').write_text(json.dumps(cp))
        with patch.object(self.s, 'verify_shared_media', return_value={}):
            self.s.recover_shared_recording(str(self.root), 'one')
            self.assertNotIn('seg_00001.ts', (self.root / 'index.m3u8').read_text())
            (self.root / entry['file']).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                self.s.recover_shared_recording(str(self.root), 'one')
            self.assertNotIn('seg_00000.ts', (self.root / 'index.m3u8').read_text())

    def test_timestamp_reset_fails_verification(self):
        response = dict(streams=[dict(index=0, codec_type='video', codec_name='h264')],
                        packets=[dict(stream_index=0, dts_time='0', flags='K')])
        with patch.object(self.s, 'probe_shared_media', return_value=(json.dumps(response), b'')):
            self.assertEqual(self.s.verify_shared_media('fixture'), {0: 0})
            with self.assertRaises(ValueError):
                self.s.verify_shared_media('fixture', {0: 5})

    def test_caption_checkpoint_recovery_rejects_missing_or_changed_subtitles(self):
        media, caption = b'video fixture', b'WEBVTT\n\n00:00:00.000 --> 00:00:04.000\nHello\n'
        capdir = self.root/'captions';capdir.mkdir()
        (self.root/'seg_00000.ts').write_bytes(media)
        (capdir/'seg_00000.vtt').write_bytes(caption)
        entry = dict(sequence=1,file='seg_00000.ts',seconds=4,bytes=len(media),sha256=hashlib.sha256(media).hexdigest(),
                     caption_file='seg_00000.vtt',caption_bytes=len(caption),caption_sha256=hashlib.sha256(caption).hexdigest())
        (self.root/'retention.json').write_text(json.dumps(dict(generation='caption-source',boundary=1,entries=[entry])))
        with patch.object(self.s,'publish_quality_manifest',return_value=True):
            self.assertEqual(len(self.s.recover_shared_recording(str(self.root),'caption-source')),1)
            self.assertIn('seg_00000.vtt',(capdir/'index.m3u8').read_text())
            (capdir/'seg_00000.vtt').write_bytes(b'changed')
            with self.assertRaises(ValueError):self.s.recover_shared_recording(str(self.root),'caption-source')
            self.assertNotIn('seg_00000.ts',(self.root/'index.m3u8').read_text())
            self.assertNotIn('seg_00000.vtt',(capdir/'index.m3u8').read_text())
            (capdir/'seg_00000.vtt').unlink()
            with self.assertRaises(FileNotFoundError):self.s.recover_shared_recording(str(self.root),'caption-source')

    def worker(self):
        it = self.book(['17.1'])
        it.update(start=self.now-10, end=self.now+1800, status='scheduled')
        r = self.s.claim_recording_job(it)
        source, attached, _ = self.source()
        r.update(shared_source=source, shared_boundary=1, next_sequence=1)
        source['recording_dependencies'] = {r['job_token']: r}
        destination = self.root / it['id']; destination.mkdir()
        directory = Path(source['dir'])
        (directory / 'seg_1.ts').write_bytes(b'G' + b'\0'*187)
        (directory / 'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:4,\nseg_0.ts\n#EXTINF:4,\nseg_1.ts\n')
        return it, r, source, destination

    def test_worker_commit_order_and_cancellation(self):
        it, r, source, destination = self.worker()
        publications = []
        original = self.s.durable_publish
        def publish(directory, name, data):
            publications.append(name)
            original(directory, name, data)
            if name == 'index.m3u8':
                r['stop'] = True
        with patch.object(self.s.os, 'fstat', return_value=destination.stat()), patch.object(self.s, 'verify_shared_media', return_value={}), patch.object(self.s, 'durable_publish', side_effect=publish):
            self.s.retain_shared_recording(it, r, str(destination), 123)
        self.assertEqual(publications, ['retention.json', 'seg_00000.ts', 'retention.json', 'index.m3u8'])
        self.assertEqual(r['next_sequence'], 2)
        self.assertEqual(it['recording_mode'], 'shared_segments')
        self.assertEqual(len(json.loads((destination / 'retention.json').read_text())['entries']), 1)

    def test_nextgen_dependency_waits_for_captions_before_ack_and_checkpoint(self):
        it,r,source,destination = self.worker()
        directory = Path(source['dir']);source['nextgen'] = True
        (directory/'nextgen-source.json').write_text('{"captions_pid":57,"adaptive":true}')
        (directory/'enc-master.m3u8').write_text('#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=6000000,RESOLUTION=1920x1080\nindex.m3u8\n')
        (directory/'captions').mkdir()
        caption = b'WEBVTT\nX-TIMESTAMP-MAP=LOCAL:00:00:00.000,MPEGTS:127920\n\n00:00:04.000 --> 00:00:08.000\nHello\n'
        real_mkdir = self.s.os.mkdir
        def mkdir(path,*args,**kwargs):
            if path=='captions' and kwargs.get('dir_fd')==123:return real_mkdir(destination/'captions')
            return real_mkdir(path,*args,**kwargs)
        def waiting(seconds):
            self.assertEqual(r['next_sequence'],1)
            self.assertFalse((destination/'index.m3u8').exists())
            (directory/'captions/seg_1.vtt').write_bytes(caption)
        original = self.s.durable_publish
        def publish(path,name,data):
            if name=='retention.json' and json.loads(data)['entries']:
                self.assertEqual((destination/'captions/seg_00000.vtt').read_bytes(),caption)
                self.assertTrue((destination/'seg_00000.ts').exists())
            original(path,name,data)
            if path==str(destination) and name=='index.m3u8':r['stop']=True
        with patch.object(self.s.os,'mkdir',side_effect=mkdir),patch.object(self.s.os,'fstat',return_value=destination.stat()), \
             patch.object(self.s,'verify_shared_media',return_value={}),patch.object(self.s.time,'sleep',side_effect=waiting) as sleep, \
             patch.object(self.s,'durable_publish',side_effect=publish),patch.object(self.s,'publish_quality_manifest',return_value=True):
            self.s.retain_shared_recording(it,r,str(destination),123)
        sleep.assert_called_once()
        self.assertEqual(r['next_sequence'],2)
        entry = json.loads((destination/'retention.json').read_text())['entries'][0]
        self.assertEqual(entry['caption_sha256'],hashlib.sha256(caption).hexdigest())
        self.assertIn('seg_00000.vtt',(destination/'captions/index.m3u8').read_text())

    def test_worker_lost_segment_and_capture_death(self):
        it, r, source, destination = self.worker()
        Path(source['dir'], 'seg_1.ts').unlink()
        with patch.object(self.s.os, 'fstat', return_value=destination.stat()):
            with self.assertRaises(FileNotFoundError):
                self.s.retain_shared_recording(it, r, str(destination), 123)
        Path(source['dir'], 'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:4,\nseg_0.ts\n')
        source['proc'].poll.return_value = 1
        with patch.object(self.s.os, 'fstat', return_value=destination.stat()):
            with self.assertRaisesRegex(OSError, 'capture exited'):
                self.s.retain_shared_recording(it, r, str(destination), 123)

    def test_worker_mount_loss_does_not_publish_manifest(self):
        it, r, source, destination = self.worker()
        with patch.object(self.s.os, 'fstat', return_value=destination.stat()), patch.object(self.s, 'verify_shared_media', return_value={}), patch.object(self.s, 'drive_problem', side_effect=[None, 'required mount lost']):
            with self.assertRaisesRegex(OSError, 'required mount lost'):
                self.s.retain_shared_recording(it, r, str(destination), 123)
        self.assertFalse((destination / 'index.m3u8').exists())
        self.assertEqual(json.loads((destination / 'retention.json').read_text())['entries'], [])

    def test_manual_and_scheduler_start_share_without_tuner_claim(self):
        source, _, _ = self.source()
        source['recording_dependencies'].clear()
        for scheduled in (False, True):
            self.s.dvr['items'].clear(); self.s.dvr['series'].clear()
            it = self.book(['17.1'])
            it.update(start=self.now-10, end=self.now+1800)
            with patch.object(self.s.shutil, 'which', return_value='ffprobe'), patch.object(self.s.threading, 'Thread') as thread, patch.object(self.s, 'ensure_tuner') as admission:
                if scheduled:
                    self.s.dvr_scheduler_once()
                else:
                    self.s.start_recording(it)
                admission.assert_not_called()
                thread.return_value.start.assert_called_once()
                self.assertEqual(it['status'], 'recording')
                r = self.s.recs[it['id']]
                self.assertIs(r['shared_source'], source)
                self.s.detach_shared_recording(r)
                self.s.recs.clear(); self.s.dvr_jobs.clear()

    def test_program_time_boundaries_and_managed_eviction_command(self):
        source, r, _ = self.source()
        directory = Path(source['dir'])
        (directory / 'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:7\n#EXT-X-PROGRAM-DATE-TIME:2026-11-27T16:00:00Z\n#EXTINF:4,\nseg_7.ts\n#EXTINF:4,\nseg_8.ts\n')
        entries = self.s.closed_segments(str(directory))
        self.assertEqual(entries[1][3] - entries[0][3], 4)
        self.s._cc_flag = []
        command = self.s.build_ffmpeg('http://fixture', str(directory))
        flags = command[command.index('-hls_flags')+1]
        self.assertNotIn('delete_segments', flags)
        self.assertIn('program_date_time', flags)

    def test_retention_budget_fails_job_without_pinning_old_cache(self):
        source, r, _ = self.source()
        directory = Path(source['dir'])
        text = '#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1\n'
        for n in range(1, 33):
            (directory / ('seg_%d.ts' % n)).write_bytes(b'x')
            text += '#EXTINF:4,\nseg_%d.ts\n' % n
        (directory / 'index.m3u8').write_text(text)
        self.s.evict_live_segments(source)
        self.assertIn('budget exhausted', r['shared_error'])

    def test_unsuitable_capture_uses_independent_admission(self):
        source, _, _ = self.source('mv')
        it = self.book(['17.1'])
        it.update(start=self.now-10, end=self.now+1800)
        with patch.object(self.s.shutil, 'which', return_value='ffprobe'), patch.object(self.s.threading, 'Thread'), patch.object(self.s, 'ensure_tuner', return_value=object()) as admission:
            self.s.start_recording(it)
            admission.assert_called_once_with(it['id'])
            self.assertNotIn('shared_source', self.s.recs[it['id']])

    def test_verifier_inherits_pinned_fd_and_reaps_owned_child(self):
        proc = Mock(returncode=0)
        proc.poll.return_value = 0
        proc.wait.return_value = 0
        proc.communicate.return_value = (b'{}', b'')
        owner = dict(stop=False, halt=False)
        with patch.object(self.s.subprocess, 'Popen', return_value=proc) as spawn:
            self.assertEqual(self.s.probe_shared_media('/proc/self/fd/123/seg.ts', 123, owner), (b'{}', b''))
            self.assertEqual(spawn.call_args.kwargs['pass_fds'], (123,))
        self.assertNotIn('verification_proc', owner)

    def test_verifier_timeout_stops_child_before_releasing_storage(self):
        proc = Mock(returncode=None)
        proc.poll.side_effect = lambda: proc.returncode
        proc.communicate.side_effect = self.s.subprocess.TimeoutExpired('ffprobe', 5)
        owner = dict(stop=False, halt=False)
        def kill(process, **kwargs):
            self.assertIs(owner['verification_proc'], process)
            process.returncode = -9
        with patch.object(self.s.subprocess, 'Popen', return_value=proc), patch.object(self.s, 'kill_group', side_effect=kill):
            with self.assertRaises(self.s.subprocess.TimeoutExpired):
                self.s.probe_shared_media('fixture', owner=owner)
        self.assertNotIn('verification_proc', owner)

    def test_capture_lost_before_worker_handoff_falls_back(self):
        it, r, source, destination = self.worker()
        source['proc'].poll.return_value = 1
        def admit(rid):
            r['stop'] = True
            return object()
        with patch.object(self.s.os, 'O_DIRECTORY', 0, create=True), patch.object(self.s.os, 'O_NOFOLLOW', 0, create=True), patch.object(self.s.os, 'open', side_effect=[10, 11]), patch.object(self.s.os, 'fstat', return_value=self.root.stat()), patch.object(self.s.os, 'stat', return_value=self.root.stat()), patch.object(self.s.os, 'mkdir'), patch.object(self.s, 'ensure_tuner', side_effect=admit) as admission, patch.object(self.s, 'run_shared_recording') as shared, patch.object(self.s, 'cleanup_recording'):
            self.s.run_recording(it, owner=r)
            admission.assert_called_once_with(it['id'])
            shared.assert_not_called()
        self.assertNotIn(r['job_token'], source['recording_dependencies'])
        self.assertNotIn('shared_source', r)

    def test_short_cancellation_removes_directory_through_pinned_parent(self):
        it, r, source, destination = self.worker()
        r['cancelled'] = r['stop'] = True
        self.s.recs[it['id']] = r
        def discard(*args, **kwargs):
            self.assertEqual(kwargs['outdir'], '/proc/self/fd/11')
            self.s.dvr['items'].remove(it)
        identity = destination.stat()
        with patch.object(self.s, 'finish_recording', side_effect=discard), patch.object(self.s.os, 'stat', return_value=identity), patch.object(self.s.os, 'fstat', return_value=identity), patch.object(self.s.os, 'close'), patch.object(self.s.shutil, 'rmtree') as remove:
            self.assertTrue(self.s.cleanup_recording(it, r, root_fd=10, out_fd=11))
            remove.assert_called_once_with(it['id'], dir_fd=10)
        self.assertNotIn(r['job_token'], source['recording_dependencies'])


if __name__ == '__main__':
    unittest.main()
