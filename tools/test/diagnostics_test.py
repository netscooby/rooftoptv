"""Synthetic HDHomeRun telemetry; no device access or private fixture values."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'tools/test/.work').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / 'tools/test/.work')
        self.addCleanup(self.temp.cleanup)
        spec = importlib.util.spec_from_file_location('diagnostics_server', ROOT / 'server/server.py')
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(Path(self.temp.name) / 'config.json')):
            spec.loader.exec_module(self.s)
        self.row = dict(VctNumber='11.1', NetworkRate=6500000, Modulation='8vsb',
                        SignalStrengthPercent=91, SignalQualityPercent=78,
                        SymbolQualityPercent=100, Frequency=557000000)

    def test_units_and_allowlist(self):
        self.row.update(TargetIP='synthetic-target', DeviceID='synthetic-device')
        result = self.s.normalize_tuner_diagnostics([self.row])['channels']['11.1']
        self.assertEqual(result, dict(streaming_rate=6500000, modulation='8vsb',
                                     signal_strength=91, signal_quality=78,
                                     symbol_quality=100, frequency=557000000))

    def test_missing_invalid_and_zero(self):
        self.row.update(NetworkRate=0, SignalQualityPercent=False, Frequency=float('nan'),
                        SignalStrengthPercent=101, Modulation='<invalid>')
        del self.row['SymbolQualityPercent']
        result = self.s.normalize_tuner_diagnostics([self.row])['channels']['11.1']
        self.assertEqual(result['streaming_rate'], 0)
        for key in ('signal_quality', 'frequency', 'signal_strength', 'modulation', 'symbol_quality'):
            self.assertIsNone(result[key])

    def test_duplicate_channel_is_ambiguous(self):
        for count in (2, 3):
            self.assertIsNone(self.s.normalize_tuner_diagnostics([self.row] * count)['channels']['11.1'])

    def test_bad_shape_and_idle_tuner(self):
        for rows in ({}, None, [None, {}, {'VctNumber': '<invalid>'}]):
            self.assertEqual(self.s.normalize_tuner_diagnostics(rows), {'channels': {}})

    def test_demand_cache_and_host_change(self):
        with patch.object(self.s.urllib.request, 'urlopen', side_effect=lambda *a, **k: io.BytesIO(json.dumps([self.row]).encode())) as get:
            self.assertEqual(self.s.tuner_diagnostics(), self.s.tuner_diagnostics())
            self.assertEqual(get.call_count, 1)
            self.assertTrue(get.call_args.args[0].endswith('/status.json'))
            self.s.cfg['tuner_host'] = 'replacement.invalid'
            self.s.tuner_diagnostics()
            self.assertEqual(get.call_count, 2)

    def test_failures_clear_cached_data_and_do_not_expose_errors(self):
        with patch.object(self.s.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps([self.row]).encode())):
            self.assertTrue(self.s.tuner_diagnostics()['channels'])
        self.s.diagnostics_cache['until'] = 0
        with patch.object(self.s.urllib.request, 'urlopen', side_effect=OSError('synthetic-private-error')):
            self.assertEqual(self.s.tuner_diagnostics(), {'channels': {}})

    def test_malformed_and_oversize_response(self):
        for data in (b'bad json', b' ' * 65537):
            self.s.diagnostics_cache['until'] = 0
            with patch.object(self.s.urllib.request, 'urlopen', return_value=io.BytesIO(data)):
                self.assertEqual(self.s.tuner_diagnostics(), {'channels': {}})

    def test_status_page_modulation_fallback(self):
        row = dict(self.row, Resource='tuner0')
        del row['Modulation']
        page = b'<table><tr><td>Virtual Channel</td><td>11.1 Fixture</td></tr><tr><td>Modulation Lock</td><td><b>8vsb</b></td></tr></table>'
        with patch.object(self.s.urllib.request, 'urlopen', side_effect=[io.BytesIO(json.dumps([row]).encode()), io.BytesIO(page)]) as get:
            self.assertEqual(self.s.tuner_diagnostics()['channels']['11.1']['modulation'], '8vsb')
            self.assertTrue(get.call_args.args[0].endswith('/tuners.html?page=tuner0'))
            self.assertLessEqual(get.call_args.kwargs['timeout'], .5)

    def test_status_page_retune_invalid_and_unavailable(self):
        for page in (b'<tr><td>Virtual Channel</td><td>12.1</td></tr><tr><td>Modulation Lock</td><td>8vsb</td></tr>',
                     b'<tr><td>Virtual Channel</td><td>11.1</td></tr><tr><td>Modulation Lock</td><td>not a modulation</td></tr>',
                     b' ' * 65537):
            with patch.object(self.s.urllib.request, 'urlopen', return_value=io.BytesIO(page)):
                self.assertIsNone(self.s.tuner_modulation('tuner0', '11.1', .5))
        with patch.object(self.s.urllib.request, 'urlopen', side_effect=OSError('synthetic-error')):
            self.assertIsNone(self.s.tuner_modulation('tuner0', '11.1', .5))

    def test_untrusted_resource_never_requested(self):
        row = dict(self.row, Resource='tuner0&action=change')
        del row['Modulation']
        with patch.object(self.s.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps([row]).encode())) as get:
            self.assertIsNone(self.s.tuner_diagnostics()['channels']['11.1']['modulation'])
            self.assertEqual(get.call_count, 1)


if __name__ == '__main__':
    unittest.main()
