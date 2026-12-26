"""Caption service publication using encoded TS fixtures, without tuners or FFmpeg."""
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


def parity(value):
    return value | (128 if bin(value).count('1') % 2 == 0 else 0)


def caption_ts(triplets):
    block = bytes([0x40 | len(triplets), 255]) + b''.join(
        bytes([flag, parity(a), parity(b)]) for flag, a, b in triplets)
    # Deliberately split registered data across TS packet boundaries.
    payload = b'\0' * 179 + b'\xb5\x00\x31GA94\x03' + block + b'\xff'
    return b''.join(b'\x47\x01\x00\x10' + payload[i:i+184].ljust(184, b'\xff')
                    for i in range(0, len(payload), 184))


class CaptionServicesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT/'tools/test/.work')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        spec = importlib.util.spec_from_file_location('caption_server', ROOT/'server/server.py')
        self.s = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, ROOFTOPTV_CONFIG=str(self.root/'config.json')):
            spec.loader.exec_module(self.s)

    def media(self, data):
        (self.root/'seg_0.ts').write_bytes(data)
        (self.root/'index.m3u8').write_text('#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:4,\nseg_0.ts\n')
        return self.s.closed_segments(str(self.root))

    def test_detects_all_four_services_across_packet_boundaries_without_language_guesses(self):
        entries = self.media(caption_ts([(4, 0x14, 0x29), (4, 0x1c, 0x29), (5, 0x14, 0x29), (5, 0x1c, 0x29)]))
        self.assertEqual(self.s.observed_caption_services(str(self.root/'seg_0.ts')), {'CC1', 'CC2', 'CC3', 'CC4'})
        lines = self.s.caption_service_declarations(str(self.root), entries)
        self.assertEqual(len(lines), 4)
        self.assertNotIn('LANGUAGE=', '\n'.join(lines))

    def test_padding_invalid_triplets_and_xds_do_not_create_services(self):
        self.media(caption_ts([(4, 65, 66), (5, 65, 66), (4, 0, 0), (0, 0x14, 0x29), (7, 0x14, 0x29), (5, 1, 2), (5, 65, 66), (5, 15, 0)]))
        self.assertEqual(self.s.observed_caption_services(str(self.root/'seg_0.ts')), set())
        data = caption_ts([(4, 0x14, 0x29)]).replace(bytes([parity(0x14), parity(0x29)]), b'\x14\x29')
        self.media(data)
        self.assertEqual(self.s.observed_caption_services(str(self.root/'seg_0.ts')), set())

    def test_services_survive_silent_segments_and_reopen_without_repeated_scan(self):
        entries = self.media(caption_ts([(5, 0x14, 0x29)]))
        observations = {}
        with patch.object(self.s, 'observed_caption_services', wraps=self.s.observed_caption_services) as scan:
            self.s.caption_service_declarations(str(self.root), entries, observations)
            self.s.caption_service_declarations(str(self.root), entries, observations)
            self.assertEqual(scan.call_count, 1)
        self.media(caption_ts([]))
        lines = self.s.caption_service_declarations(str(self.root), entries)
        self.assertEqual(len(lines), 1)
        self.assertIn('INSTREAM-ID="CC3"', lines[0])
        self.assertEqual(json.loads((self.root/'caption-services.json').read_text()), ['CC3'])

    def test_single_quality_and_recording_master_exposes_actual_service(self):
        self.media(caption_ts([(5, 0x14, 0x29)]))
        reply = self.s.quality_reply({'playlist': '/rec/test/index.m3u8'}, str(self.root), '/rec/test')
        self.assertEqual(reply['playlist'], '/rec/test/captions-master.m3u8')
        master = (self.root/'captions-master.m3u8').read_text()
        self.assertIn('INSTREAM-ID="CC3"', master)
        self.assertNotIn('INSTREAM-ID="CC1"', master)
        self.assertIn('CLOSED-CAPTIONS="cc"', master)

    def test_additional_service_reaches_normal_and_compatibility_masters(self):
        self.media(caption_ts([(5, 0x14, 0x29)]))
        (self.root/'enc-master.m3u8').write_text('#EXTM3U\n'
            '#EXT-X-MEDIA:TYPE=CLOSED-CAPTIONS,GROUP-ID="cc",NAME="CC1",INSTREAM-ID="CC1"\n'
            '#EXT-X-STREAM-INF:BANDWIDTH=1000000,RESOLUTION=1280x720,CLOSED-CAPTIONS="cc"\nindex.m3u8\n')
        with patch.object(self.s, 'quality_frame_rate', return_value=30):
            self.assertTrue(self.s.publish_quality_manifest(str(self.root)))
        for filename in ('master.m3u8', 'master-mv.m3u8', 'single.m3u8', 'single-mv.m3u8'):
            text = (self.root/filename).read_text()
            self.assertIn('INSTREAM-ID="CC3"', text)
            self.assertIn('CLOSED-CAPTIONS="cc"', text)
            self.assertNotIn('LANGUAGE=', text)


if __name__ == '__main__':
    unittest.main()
