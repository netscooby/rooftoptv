"""Regression cases for commercial boundary recovery and program-card safety."""
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('boundary_detector_tests', ROOT/'server/commercial_detector.py')
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.features = {'rows': [dict(second=i, logo=0 if 100 <= i < 200 else 1)
                                  for i in range(500)]}
        # Three stable program anchors, with a second long logo-free interval.
        for row in self.features['rows'][300:350]:
            row['logo'] = 0
        self.native = dict(native_blocks=[], raw_ranges=[])
        self.transitions = dict(dark_frames=[dict(t=t, brightness=15, uniform=0, frame_seconds=1/30)
                                             for t in (100., 200.)])

    def detect(self, **changes):
        parameters = dict(d.BOUNDARY_PARAMETERS, **changes)
        return d.detect(self.features, self.transitions, self.native, 500, parameters)['ranges']

    def test_single_frame_black_cuts_recover_a_bounded_logo_gap(self):
        baseline = d.detect(self.features, self.transitions, self.native, 500, d.CONSERVATIVE_V1_PARAMETERS)
        self.assertEqual(baseline['ranges'], [])
        self.assertEqual([(r['start'], r['end']) for r in self.detect()], [(102., 198.)])

    def test_scene_and_audio_can_corroborate_one_missing_black_cut(self):
        self.transitions['dark_frames'].pop(0)
        self.transitions.update(sound_reference=100, scene_events=[dict(t=106, similarity=190, sound=20)])
        recovered = self.detect()
        self.assertEqual([(r['start'], r['end']) for r in recovered], [(108., 198.)])
        self.assertIn('scene_audio_boundary', recovered[0]['evidence'])

    def test_soft_boundary_does_not_replace_both_black_cuts(self):
        self.transitions.update(dark_frames=[], sound_reference=100,
                                scene_events=[dict(t=t, similarity=10, sound=0) for t in (106, 198)])
        self.assertEqual(self.detect(), [])

    def test_audio_and_scene_must_both_corroborate(self):
        self.transitions['dark_frames'].pop(0)
        for similarity, sound in ((190, 90), (490, 0), (190, -1)):
            with self.subTest(similarity=similarity, sound=sound):
                self.transitions.update(sound_reference=100,
                                        scene_events=[dict(t=106, similarity=similarity, sound=sound)])
                self.assertEqual(self.detect(), [])

    def test_unknown_audio_does_not_authorize_a_soft_boundary(self):
        self.transitions['dark_frames'].pop(0)
        self.transitions.update(sound_reference=0, scene_events=[dict(t=106, similarity=10, sound=0)])
        self.assertEqual(self.detect(), [])

    def test_local_logo_evidence_does_not_protect_an_ad_prefix_in_a_merged_block(self):
        self.native['native_blocks'] = [dict(start=150, end=450, duration=300, logo_fraction=.8, caption_type='NONE')]
        self.assertEqual([(r['start'], r['end']) for r in self.detect()], [(102., 198.)])

    def test_actual_program_prefix_remains_protected(self):
        self.native['native_blocks'] = [dict(start=150, end=450, duration=300, logo_fraction=.8, caption_type='NONE')]
        for row in self.features['rows'][150:165]:
            row['logo'] = 1
        self.assertEqual([(r['start'], r['end']) for r in self.detect()], [(102., 148.)])

    def test_verified_program_card_splits_the_ad_marker(self):
        self.features['program_logo_spans'] = [dict(start=150, end=160)]
        self.assertEqual([(r['start'], r['end']) for r in self.detect()], [(102., 142.), (168., 198.)])

    def test_frame_duration_avoids_the_33_millisecond_rounding_edge(self):
        self.transitions['dark_frames'] = [dict(t=t, brightness=15, uniform=0, frame_seconds=1/30)
                                           for t in (100.039, 100.072, 200.)]
        self.assertEqual([(r['start'], r['end']) for r in self.detect()], [(102.072, 198.)])

    def test_reading_boundary_features_keeps_frame_duration_and_scene_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'features.csv'
            header = 'frame,brightness,scene_change,logo,uniform,sound,minY,MaxY,ar_ratio,goodEdge,isblack,cutscene,MinX,MaxX,hasBright,Dimcount,PTS,29.970030\n'
            rows = ['1,15,5,0,0,10,0,0,1,1,0,100,0,0,0,0,0\n',
                    '2,100,490,1,10000,200,0,0,1,1,0,100,0,0,0,0,1\n']
            path.write_text('sep=,\n'+header+''.join(rows))
            _, transitions = d.read_features(path, 2, boundary=True)
            self.assertAlmostEqual(transitions['dark_frames'][0]['frame_seconds'], 1/29.970030)
            self.assertEqual(len(transitions['scene_events']), 1)
            self.assertGreater(transitions['sound_reference'], 0)
            path.write_text(('sep=,\n'+header+''.join(rows)).replace(',5,0,', ',nan,0,'))
            with self.assertRaises(ValueError):
                d.read_features(path, 2, boundary=True)


class LogoCardTests(unittest.TestCase):
    def features(self):
        programs = [(0, 180), (300, 480), (540, 720), (780, 960), (1020, 1200)]
        return {'rows': [dict(second=i, logo=int(any(a <= i < z for a, z in programs)
                                                or 230 <= i < 245 or 500 <= i < 520))
                         for i in range(1200)]}

    def sampler(self, bad=(60,), moving_card=False):
        def sample(t):
            image = bytearray(320*180)
            for y in range(140, 156):
                for x in range(10, 26):
                    value = 220 if (x+y) % 2 else 35
                    if t in bad:
                        value = 0
                    elif 500 <= t < 520:
                        value = 255-value
                    image[y*320+x] = value
            phase = round(t*17) if moving_card and 230 <= t < 245 else 0
            for y in range(30, 150):
                for x in range(80, 240):
                    image[y*320+x] = (x*7+y*11+phase*(x%13)) % 256
            return image
        return sample

    def test_consensus_ignores_one_bad_training_sample_and_preserves_a_static_card(self):
        legacy_features = self.features()
        legacy = d.verify_logo(legacy_features, self.sampler())
        self.assertFalse(legacy['model']['reliable_for_rejection'])
        features = self.features()
        result = d.verify_logo(features, self.sampler(), protect_short=True)
        self.assertTrue(result['model']['reliable_for_rejection'])
        self.assertEqual(features['program_logo_spans'], [dict(start=230, end=245)])
        self.assertTrue(next(i for i in result['islands'] if i['start']==500)['automatic_reject'])
        self.assertTrue(all(row['logo']==0 for row in features['rows'][500:520]))

    def test_moving_station_promos_are_not_classified_as_static_program_cards(self):
        features = self.features()
        d.verify_logo(features, self.sampler(moving_card=True), protect_short=True)
        self.assertEqual(features.get('program_logo_spans', []), [])

    def test_insufficient_training_consensus_abstains(self):
        features = self.features()
        result = d.verify_logo(features, self.sampler(bad=(60,120,360)), protect_short=True)
        self.assertFalse(result['model']['reliable_for_rejection'])
        self.assertEqual(features.get('program_logo_spans', []), [])


if __name__ == '__main__':
    unittest.main()
