import json
import unittest

import numpy as np

from sequencer import (
    MAX_PATTERNS,
    SEQUENCER_SOUNDS,
    TrackArrangement,
    sequencer_keys,
)


class TrackArrangementTests(unittest.TestCase):
    def test_sequencer_keys_follow_keyboard_layout(self):
        self.assertEqual(
            sequencer_keys("azerty"),
            ("A", "Z", "E", "R", "T", "Q", "S", "D", "F"),
        )
        self.assertEqual(
            sequencer_keys("qwerty"),
            ("Q", "W", "E", "R", "T", "A", "S", "D", "F"),
        )

    def test_patterns_are_reusable_in_the_arrangement(self):
        project = TrackArrangement()
        first_id = project.patterns[0].pattern_id
        second_id = project.create_pattern("Variation", bars=2).pattern_id

        project.patterns[0].toggle(0, 0, 0)
        project.patterns[1].toggle(0, 1, 4)
        project.clip_ids.clear()
        project.add_clip(first_id)
        project.add_clip(second_id)
        project.add_clip(first_id)

        samples = {
            filename: np.ones(10, dtype=np.float32)
            for _, _, filename in SEQUENCER_SOUNDS
        }
        rendered = project.render(samples, 120)

        step_frames = 44100 * 60 / 120 / 4
        second_start = round((4 * 16 + 4) * step_frames)
        third_start = round((4 + 2) * 16 * step_frames)
        self.assertGreater(len(rendered), third_start)
        self.assertGreater(rendered[0], 0)
        self.assertGreater(rendered[second_start], 0)
        self.assertGreater(rendered[third_start], 0)

    def test_project_round_trips_and_keeps_legacy_pattern_data(self):
        project = TrackArrangement()
        project.patterns[0].name = "Intro"
        project.patterns[0].toggle(0, 2, 8)
        project.add_clip(project.patterns[0].pattern_id)

        restored = TrackArrangement.from_dict(json.loads(json.dumps(project.to_dict())))

        self.assertEqual(restored.patterns[0].name, "Intro")
        self.assertTrue(restored.patterns[0].is_active(0, 2, 8))
        self.assertEqual(restored.clip_ids, project.clip_ids)

    def test_pattern_limit_and_last_pattern_protection(self):
        project = TrackArrangement()
        for index in range(MAX_PATTERNS - 1):
            project.create_pattern(f"Pattern {index + 2}")

        with self.assertRaises(ValueError):
            project.create_pattern("Too many")

        for item in list(project.patterns[1:]):
            project.remove_pattern(item.pattern_id)
        with self.assertRaises(ValueError):
            project.remove_pattern(project.patterns[0].pattern_id)


if __name__ == "__main__":
    unittest.main()
