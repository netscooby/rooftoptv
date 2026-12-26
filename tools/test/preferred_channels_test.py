"""Preferred-channel and shared-retention fixtures; no tuner or service access."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]


import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import shared_dvr_test as shared_fixture


class PreferredChannelsTests(unittest.TestCase):
    setUp = shared_fixture.WorkOrderTests.setUp
    book = shared_fixture.WorkOrderTests.book
    source = shared_fixture.WorkOrderTests.source

    def test_empty_and_unlisted_preserve_choice(self):
        self.assertEqual(self.book()['guide'], '2.1')
        self.s.dvr['items'].clear(); self.s.dvr['series'].clear()
        self.assertEqual(self.book(['9.1'])['guide'], '2.1')


    def test_single_preference_and_cancel_suppression(self):
        it = self.book(['17.1'])
        self.assertEqual(it['guide'], '17.1')
        self.s.dvr_cancel(it['id']); self.s.series_scan()
        self.assertEqual(self.s.dvr['items'], [])


    def test_channel_rule_and_manual_honor_station(self):
        self.assertEqual(self.book(['17.1'], '2.1')['guide'], '2.1')
        self.s.dvr['items'].clear(); self.s.dvr['series'].clear()
        self.s.cfg['series_preferred_channels'] = ['17.1']
        it, _ = self.s.dvr_record(dict(guide='2.1', ps=self.future, pe=self.future+1800, t='Game', st='A at B'))
        self.assertEqual(it['guide'], '2.1')


    def test_preference_save_reverse_reload(self):
        for order in (['2.1', '17.1'], ['17.1', '2.1']):
            result, code = self.s.config_save({'series_preferred_channels': order})
            self.assertEqual(code, 200)
            self.assertEqual(self.s.config_read_file()['series_preferred_channels'], order)
            self.s.cfg.update(self.s.config_read_file())
            self.s.dvr['items'].clear(); self.s.dvr['series'].clear()
            self.assertEqual(self.book(order)['guide'], order[0])
        for bad in ('17.1', ['17.1', '17.1'], ['../bad']):
            self.assertEqual(self.s.config_save({'series_preferred_channels': bad})[1], 400)


    def test_viewer_has_no_rank_influence_and_only_candidate_eligible(self):
        self.source()
        self.assertEqual(self.book(['2.1'])['guide'], '2.1')
        self.s.dvr['items'].clear(); self.s.dvr['series'].clear()
        del self.s.guide['channels']['17.1']
        self.assertEqual(self.book(['17.1'])['guide'], '2.1')



if __name__ == '__main__':
    unittest.main()
