import unittest
from nextgen_caption_probe import (packet_bytes, relative_time, document_cues,
                                   PTS_WRAP_SECONDS, vtt_time)


class CaptionProbeTests(unittest.TestCase):
    def test_packet_hex_excludes_ascii(self):
        self.assertEqual(packet_bytes('\n00000000: 3c74 743e 7465 7374 3c2f 7474 3e         <tt>test</tt>\n'), b'<tt>test</tt>')

    def test_observed_long_clock_uses_ts_wrap(self):
        self.assertAlmostEqual(relative_time('19860:40:47.016', 11102.468011, 11102.468011), -.000989, places=3)
        self.assertAlmostEqual(relative_time('498843:30:29.069', 63080.269556, 63072.261556), 8.491, places=3)

    def test_cue_crossing_pts_wrap_keeps_small_delta(self):
        source = PTS_WRAP_SECONDS - .5
        # A timestamp half a second after wrap is one second after source start.
        self.assertAlmostEqual(relative_time('26:30:44.218', .5, -.5), 1.000311, places=3)

    def test_text_breaks_dedup_bounds_and_xml(self):
        data = b'<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="00:00:09.000" end="00:00:12.000"><span>Hello &amp; you</span><br/><span>Next line</span></p></body></tt>'
        self.assertEqual(document_cues(data, 10, 10, 1), [(0, 1, 'Hello & you\nNext line')])
        self.assertEqual(vtt_time(3600.123), '01:00:00.123')

    def test_entities_and_unsupported_timing_rejected(self):
        with self.assertRaises(ValueError):document_cues(b'<!DOCTYPE tt><tt/>', 0, 0, 1)
        with self.assertRaises(ValueError):relative_time('20f', 0, 0)

    def test_formatted_xml_does_not_create_blank_vtt_cue_lines(self):
        data = b'''<tt xmlns="http://www.w3.org/ns/ttml"><body><p begin="00:00:00.000" end="00:00:01.000">
            <span>Don't</span><span> stop.</span><br/>
            <span>Next</span>
        </p></body></tt>'''
        self.assertEqual(document_cues(data, 0, 0, 1), [(0, 1, "Don't stop.\nNext")])


if __name__ == '__main__':unittest.main()
