"""Offline profile separation, evidence and program-protection regressions."""
import copy
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('moderate_detector_tests', ROOT/'server/commercial_detector.py')
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


class ModerateTests(unittest.TestCase):
    def setUp(self):
        self.features = {'rows': [dict(second=i, logo=int(not 100 <= i < 220)) for i in range(500)]}
        self.transitions = dict(dark_frames=[dict(t=t, brightness=15, uniform=0, frame_seconds=1/30) for t in (100., 220.)])
        self.native = dict(native_blocks=[], raw_ranges=[])

    def run_profile(self, mode):
        return d.detect(copy.deepcopy(self.features), self.transitions, self.native, 500, d.profile(mode)[1])

    def test_two_independent_logo_anchors_are_a_moderate_candidate(self):
        self.assertEqual(self.run_profile('conservative')['ranges'], [])
        result = self.run_profile('moderate')
        self.assertTrue(result['automatic_logo_reliable'])
        self.assertEqual([(r['start'], r['end']) for r in result['ranges']], [(102., 218.)])

    def test_two_scene_audio_cuts_need_both_measurements(self):
        self.transitions.update(dark_frames=[], sound_reference=100,
                                scene_events=[dict(t=t, similarity=100, sound=60) for t in (100, 220)])
        self.assertEqual(self.run_profile('conservative')['ranges'], [])
        self.assertEqual(len(self.run_profile('moderate')['ranges']), 1)
        for event in self.transitions['scene_events']:
            event['sound'] = 90
        self.assertEqual(self.run_profile('moderate')['ranges'], [])

    def test_missing_or_unknown_audio_does_not_authorize_soft_cuts(self):
        self.transitions.update(dark_frames=[], sound_reference=0,
                                scene_events=[dict(t=t, similarity=100, sound=-1) for t in (100, 220)])
        self.assertEqual(self.run_profile('moderate')['ranges'], [])

    def test_positively_scored_native_block_can_be_used_without_final_edl(self):
        for r in self.features['rows']:
            r['logo'] = 0
        self.native['native_blocks'] = [dict(start=100., end=220., duration=120., score=.9, logo_fraction=0., caption_type='NONE')]
        self.assertEqual(self.run_profile('conservative')['ranges'], [])
        self.assertEqual(len(self.run_profile('moderate')['ranges']), 1)
        self.native['native_blocks'][0]['score'] = .02
        self.assertEqual(self.run_profile('moderate')['ranges'], [])

    def test_native_caption_and_logo_program_evidence_still_protects(self):
        for r in self.features['rows']:
            r['logo'] = 0
        for caption, logo in [('PAINTON', 0), ('NONE', .7)]:
            self.native['native_blocks'] = [dict(start=100., end=220., duration=120., score=10., logo_fraction=logo, caption_type=caption)]
            self.assertEqual(self.run_profile('moderate')['ranges'], [])

    def test_program_return_prevents_a_late_native_endpoint(self):
        self.features = {'rows': [dict(second=i, logo=int(not 100 <= i < 200)) for i in range(500)]}
        self.transitions['dark_frames'][-1]['t'] = 215.
        self.native = dict(raw_ranges=[dict(start=100., end=215.)], native_blocks=[dict(start=100., end=215., duration=115., score=2., logo_fraction=.1, caption_type='NONE')])
        self.assertEqual(self.run_profile('conservative')['ranges'][0]['end'], 213.)
        self.assertTrue(all(r['end'] <= 198. for r in self.run_profile('moderate')['ranges']))

    def test_a_short_program_block_is_not_bridged_by_native_grouping(self):
        self.features = {'rows': [dict(second=i, logo=0) for i in range(500)]}
        self.native['native_blocks'] = [dict(start=a, end=z, duration=z-a, score=2., logo_fraction=0., caption_type=caption)
                                        for a, z, caption in [(100., 160., 'NONE'), (160., 160.1, 'PAINTON'), (160.1, 220., 'NONE')]]
        result = self.run_profile('moderate')
        candidates = [r for r in result['decisions'] if r['origin'] == 'moderate_native_score']
        self.assertEqual(len(candidates), 2)
        self.assertFalse(any(r['start'] < 160 < r['end'] for r in result['ranges']))

    def test_static_program_cards_remain_protected(self):
        self.features['program_logo_spans'] = [dict(start=130, end=150)]
        result = self.run_profile('moderate')['ranges']
        self.assertTrue(result)
        self.assertFalse(any(r['start'] < 150 and r['end'] > 130 for r in result))

    def test_early_logo_loss_cannot_override_native_program_at_start(self):
        self.features = {'rows': [dict(second=i, logo=int(not 80 <= i < 220)) for i in range(500)]}
        self.transitions['dark_frames'][0]['t'] = 80.
        self.native['native_blocks'] = [dict(start=0., end=100., duration=100., score=0., logo_fraction=.8, caption_type='POPON'),
                                        dict(start=100., end=220., duration=120., score=2., logo_fraction=0., caption_type='NONE')]
        self.assertEqual(self.run_profile('moderate')['ranges'][0]['start'], 102.)

    def test_brief_caption_switch_inside_supported_logo_gap_is_not_program(self):
        self.features = {'rows': [dict(second=i, logo=int(not (100 <= i < 240 or 350 <= i < 400))) for i in range(500)]}
        self.transitions['dark_frames'][-1]['t'] = 240.
        self.native['native_blocks'] = [dict(start=a, end=z, duration=z-a, score=score, logo_fraction=0., caption_type=caption)
                                        for a, z, score, caption in [(100., 160., 3., 'NONE'), (160., 165., .5, 'PAINTON'), (165., 240., .01, 'POPON')]]
        self.assertEqual(self.run_profile('conservative')['ranges'][0]['end'], 158.)
        self.assertEqual(self.run_profile('moderate')['ranges'][0]['end'], 238.)
        self.native['native_blocks'][0]['score'] = .02
        self.assertEqual(self.run_profile('moderate')['ranges'][0]['end'], 158.)

    def test_soft_cut_search_can_reach_a_corroborated_earlier_return(self):
        self.transitions['dark_frames'].pop()
        self.transitions.update(sound_reference=100, scene_events=[dict(t=200., similarity=100, sound=10)])
        result = self.run_profile('moderate')['ranges']
        self.assertEqual([(r['start'], r['end']) for r in result], [(102., 198.)])

    def test_profile_parameters_are_copied_and_unknown_modes_fail(self):
        _, parameters = d.profile('moderate')
        parameters['anchor'] = 0
        self.assertEqual(d.profile('moderate')[1]['anchor'], 30)
        for mode in ('aggressive', 'balanced', '', None):
            with self.assertRaises(ValueError):
                d.profile(mode)


if __name__ == '__main__':
    unittest.main()
