"""Production guide parser/worker with simulated HDHomeRun responses and accelerated time."""
import builtins
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


class StopWorker(BaseException):
    pass


class Response(io.BytesIO):
    headers = {}


class GuideTests(unittest.TestCase):
    def setUp(self):
        (ROOT / 'tools/test/.work').mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / 'tools/test/.work', prefix='guide-fallback-')
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        spec = importlib.util.spec_from_file_location('guide_test_server', ROOT / 'server/server.py')
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.work / 'absent.json')):
            spec.loader.exec_module(self.s)
        self.clock = [time.time()]
        self.xml = self.work / 'custom.xml'
        self.s.cfg.update(hls_dir=str(self.work), xmltv_file=str(self.xml), xmltv_max_age_h=1)
        self.downloads = []
        self.fail_downloads = 0
        self.addCleanup(patch.stopall)
        patch.object(self.s.urllib.request, 'urlopen', side_effect=self.respond).start()
        patch.object(self.s.time, 'time', side_effect=lambda: self.clock[0]).start()

    def xml_data(self, title):
        def stamp(value):
            return time.strftime('%Y%m%d%H%M%S +0000', time.gmtime(value))
        return ('<tv><channel id="5.1"><display-name>5.1</display-name></channel>'
                '<programme channel="5.1" start="%s" stop="%s"><title>%s</title></programme></tv>' %
                (stamp(self.clock[0] - 600), stamp(self.clock[0] + 172800), title)).encode()

    def restore(self):
        self.xml.write_bytes(self.xml_data('Custom XMLTV'))
        os.utime(self.xml, (self.clock[0], self.clock[0]))

    def test_channel_icons_follow_station_and_nextgen_mapping(self):
        raw = b'''<tv>
          <channel id="station5"><display-name>5.1</display-name><icon src="https://logos.test/first.png"/><icon src="https://logos.test/large.png"/></channel>
          <channel id="station7"><display-name>Second</display-name><icon src="data:ignored"/><icon src="http://logos.test/second.png"/></channel>
          <channel id="station9"><display-name>9.1</display-name><icon src="http://[invalid"/></channel>
          <channel id="unmatched"><display-name>999.1</display-name><icon src="https://logos.test/unused.png"/></channel>
        </tv>'''
        lineup = [{'guide':'5.1','name':'First'}, {'guide':'105.1','name':'First NG','nextgen':True},
                  {'guide':'107.1','name':'Ordinary high channel','nextgen':False},
                  {'guide':'7.1','name':'Second'}, {'guide':'9.1','name':'Missing'}]
        data = self.s.parse_guide(raw, lineup)
        self.assertEqual(data['stations'], {
            '5.1':{'icon':'https://logos.test/first.png'}, '105.1':{'icon':'https://logos.test/first.png'},
            '7.1':{'icon':'http://logos.test/second.png'}})
        self.assertEqual(data['channels'], {})
        self.s.guide = data
        wire = io.BytesIO()
        handler = SimpleNamespace(qs={}, headers={}, wfile=wire, send_response=lambda *args:None,
                                  send_header=lambda *args:None, end_headers=lambda:None)
        self.s.Handler._guide(handler)
        self.assertEqual(json.loads(wire.getvalue())['stations'], data['stations'])

    def respond(self, request, **kwargs):
        url = request.full_url if hasattr(request, 'full_url') else request
        if '/discover.json' in url:
            return Response(json.dumps({'DeviceAuth': 'synthetic-fixture'}).encode())
        if '/lineup.json' in url:
            return Response(json.dumps([{'GuideNumber': '5.1', 'GuideName': 'TEST', 'URL': 'http://fixture/auto/v5.1'}]).encode())
        if url.startswith('https://api.hdhomerun.com/api/xmltv?'):
            self.downloads.append(self.clock[0])
            if self.fail_downloads:
                self.fail_downloads -= 1
                raise OSError('simulated guide outage')
            return Response(self.xml_data('Default HDHomeRun'))
        raise AssertionError('Unexpected network URL (not opened)')

    def test_legacy_cache_restores_icons_without_feed_download_or_listing_change(self):
        raw = self.xml_data('Old source').replace(b'</channel>', b'<icon src="https://logos.test/5.png"/></channel>')
        (self.work / 'guide.xml').write_bytes(raw)
        saved = {'updated':int(self.clock[0]), 'channels':{'5.1':[{'t':'Keep cached listing'}]},
                 'info':{'source':'siliconDust'}}
        original = json.loads(json.dumps(saved))
        self.assertTrue(self.s.restore_guide_icons(saved))
        self.assertEqual(saved['stations'], {'5.1':{'icon':'https://logos.test/5.png'}})
        self.assertEqual({k:v for k,v in saved.items() if k not in ('stations','icons_updated')}, original)
        self.assertGreater(saved['icons_updated'], saved['updated'])
        self.assertEqual(self.downloads, [])
        self.assertFalse(self.s.restore_guide_icons(saved))

    def test_legacy_override_cache_uses_its_own_xml_and_missing_xml_keeps_listings(self):
        saved = {'updated':int(self.clock[0]), 'channels':{'5.1':[{'t':'Keep'}]},'info':{'source':'xmltv_file'}}
        original = json.loads(json.dumps(saved))
        self.assertFalse(self.s.restore_guide_icons(saved))
        self.assertEqual(saved, original)
        self.xml.write_bytes(self.xml_data('Override').replace(b'</channel>', b'<icon src="https://logos.test/sd.png"/></channel>'))
        self.assertTrue(self.s.restore_guide_icons(saved))
        self.assertEqual(saved['stations']['5.1']['icon'], 'https://logos.test/sd.png')
        self.assertEqual(self.downloads, [])

    def test_worker_upgrades_legacy_cache_without_moving_scheduled_fetch(self):
        (self.work / 'guide.xml').write_bytes(self.xml_data('Raw').replace(b'</channel>', b'<icon src="https://logos.test/5.png"/></channel>'))
        saved = {'updated':int(self.clock[0]), 'channels':{'5.1':[{'t':'Cached'}]},'info':{'source':'siliconDust'}}
        (self.work / 'guide.json').write_text(json.dumps(saved))
        observed, sleeps = self.worker(1)
        self.assertEqual(observed, ['siliconDust'])
        self.assertEqual(self.downloads, [])
        self.assertEqual(sleeps, [600])
        upgraded = json.loads((self.work / 'guide.json').read_text())
        self.assertEqual(upgraded['stations'], {'5.1':{'icon':'https://logos.test/5.png'}})
        self.assertEqual(upgraded['updated'], saved['updated'])
        self.assertEqual(self.s.guide['channels'], saved['channels'])
        wire = io.BytesIO()
        handler = SimpleNamespace(qs={'since':str(saved['updated'])}, headers={}, wfile=wire,
                                  send_response=lambda *args:None, send_header=lambda *args:None, end_headers=lambda:None)
        self.s.Handler._guide(handler)
        response = json.loads(wire.getvalue())
        self.assertEqual(response['stations'], upgraded['stations'])
        self.assertGreater(response['updated'], saved['updated'])

    def worker(self, cycles, transition=None, jump=None):
        observed, sleeps = [], []
        def sleep(seconds):
            observed.append(self.s.guide.get('info', {}).get('source'))
            sleeps.append(seconds)
            if len(observed) == cycles:
                raise StopWorker()
            self.clock[0] += seconds if jump is None else jump
            if transition:
                transition(len(observed))
        with patch.object(self.s.time, 'sleep', side_effect=sleep):
            with self.assertRaises(StopWorker):
                self.s.guide_worker()
        return observed, sleeps

    def test_fresh_install_fetches_default_without_xmltv(self):
        observed, _ = self.worker(1)
        self.assertEqual(observed, ['siliconDust'])
        self.assertEqual(len(self.downloads), 1)
        self.assertTrue(self.s.guide['channels']['5.1'])
        self.assertTrue((self.work / 'guide.json').is_file())

    def test_valid_xmltv_preferred_without_default_request(self):
        self.restore()
        observed, _ = self.worker(2)
        self.assertEqual(observed, ['xmltv_file'] * 2)
        self.assertEqual(self.downloads, [])

    def test_stale_override_falls_back_then_restores_automatically(self):
        self.restore()
        def transition(tick):
            if tick == 1:
                os.utime(self.xml, (self.clock[0] - 7200,) * 2)
            else:
                self.restore()
        observed, _ = self.worker(3, transition)
        self.assertEqual(observed, ['xmltv_file', 'siliconDust', 'xmltv_file'])

    def test_missing_override_falls_back_then_restores_automatically(self):
        self.restore()
        def transition(tick):
            self.xml.unlink() if tick == 1 else self.restore()
        observed, _ = self.worker(3, transition)
        self.assertEqual(observed, ['xmltv_file', 'siliconDust', 'xmltv_file'])

    def test_unreadable_unchanged_mtime_falls_back_and_restores(self):
        self.restore()
        denied = [False]
        original_open = builtins.open
        def opened(file, *args, **kwargs):
            if denied[0] and os.fspath(file) == str(self.xml):
                raise PermissionError('simulated ACL change')
            return original_open(file, *args, **kwargs)
        with patch('builtins.open', side_effect=opened):
            observed, _ = self.worker(3, lambda tick: denied.__setitem__(0, tick == 1))
        self.assertEqual(observed, ['xmltv_file', 'siliconDust', 'xmltv_file'])

    def test_unusable_xmltv_falls_back_and_its_replacement_is_used(self):
        self.xml.write_text('<broken')
        os.utime(self.xml, (self.clock[0],) * 2)
        observed, _ = self.worker(5, lambda tick: self.restore() if tick == 3 else None)
        self.assertEqual(observed[0], 'siliconDust')
        self.assertEqual(observed[-1], 'xmltv_file')

    def test_default_fallback_continues_scheduled_refresh(self):
        observed, _ = self.worker(3, jump=29 * 3600)
        self.assertEqual(observed, ['siliconDust'] * 3)
        self.assertEqual(len(self.downloads), 3)

    def test_initial_default_failure_retries_without_reinstall(self):
        self.fail_downloads = 1
        observed, sleeps = self.worker(4)
        self.assertIsNone(observed[0])
        self.assertEqual(observed[-1], 'siliconDust')
        self.assertEqual(len(self.downloads), 2)
        self.assertEqual(sleeps[0], 600)


if __name__ == '__main__':
    unittest.main()
