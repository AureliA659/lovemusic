import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from dj_engine import Deck, DJEngine, equal_power_gains, limit_master, mix_stereo


class DeckTests(unittest.TestCase):
    def test_load_resamples_and_duplicates_mono_audio(self):
        deck = Deck(sample_rate=20)
        deck.load(np.ones(10, dtype=np.float32), sample_rate=10)

        self.assertEqual(deck.samples.shape, (20, 2))
        np.testing.assert_array_equal(deck.samples[:, 0], deck.samples[:, 1])

    def test_play_pause_pitch_and_position_are_independent(self):
        first = Deck(10)
        second = Deck(10)
        first.load(np.arange(20, dtype=np.float32), 10)
        second.load(np.arange(20, dtype=np.float32), 10)
        first.set_pitch(2.0)
        first.play()
        first.render_frames(3)

        self.assertEqual(first.position, 6.0)
        self.assertFalse(second.playing)
        first.pause()
        paused = first.render_frames(2)
        np.testing.assert_array_equal(paused, np.zeros((2, 2)))

    def test_cues_and_scheduled_hot_cues(self):
        deck = Deck(10)
        deck.load(np.arange(20, dtype=np.float32), 10)
        deck.set_position(7, in_seconds=False)
        deck.set_cue(1)
        deck.set_position(0)
        deck.schedule_hot_cue(1, delay_frames=2)

        deck.render_frames(4)

        self.assertTrue(deck.playing)
        self.assertEqual(deck.position, 9.0)

    def test_bpm_sync_clamps_pitch_range(self):
        deck = Deck()
        deck.set_bpm(128)

        self.assertEqual(deck.sync_to_bpm(64), 0.5)
        self.assertEqual(deck.pitch, 0.5)

    def test_hot_cue_delay_survives_multiple_render_blocks(self):
        deck = Deck(10)
        deck.load(np.arange(20, dtype=np.float32), 10)
        deck.set_position(7)
        deck.set_cue(2)
        deck.set_position(0)
        deck.schedule_hot_cue(2, delay_frames=10)

        deck.render_frames(4)
        self.assertEqual(deck.position, 0.0)
        deck.render_frames(4)
        self.assertEqual(deck.position, 0.0)
        deck.render_frames(4)

        self.assertEqual(deck.position, 9.0)

    def test_eq_filters_and_echo_keep_stereo_shape(self):
        deck = Deck(1000)
        deck.load(np.tile(np.arange(100, dtype=np.float32)[:, None], (1, 2)), 1000)
        deck.set_eq(3, -2, 1)
        deck.set_filters(30, 400)
        deck.set_echo(True, delay_seconds=0.01, feedback=0.2, mix=0.4)
        deck.play()

        result = deck.render_frames(64)

        self.assertEqual(result.shape, (64, 2))
        self.assertTrue(np.all(np.isfinite(result)))


class MixerTests(unittest.TestCase):
    def test_equal_power_crossfader_and_pure_mix(self):
        self.assertEqual(equal_power_gains(-1), (1.0, 0.0))
        left, right = equal_power_gains(0)
        self.assertAlmostEqual(left, right)
        self.assertAlmostEqual(left * left + right * right, 1.0)

        a = np.ones((4, 2))
        b = np.ones((3, 2)) * 2
        result = mix_stereo(a, b, 0)

        np.testing.assert_allclose(result[0], [1.5 * 2**0.5, 1.5 * 2**0.5])
        np.testing.assert_allclose(result[-1], [2**-0.5, 2**-0.5])

    def test_master_limiter_never_exceeds_ceiling(self):
        np.testing.assert_array_equal(
            limit_master(np.array([[0.1, -0.2]])),
            np.array([[0.1, -0.2]]),
        )
        limited = limit_master(np.array([[-4, 0, 4]]).reshape(3, 1))

        self.assertLessEqual(np.max(np.abs(limited)), 1.0)

    def test_render_and_record_master_without_audio_hardware(self):
        with tempfile.TemporaryDirectory(dir=".") as temporary:
            path = Path(temporary) / "mix.wav"
            engine = DJEngine(sample_rate=100)
            engine.deck_a.load(np.ones(20, dtype=np.float32), 100)
            engine.deck_b.load(np.ones(20, dtype=np.float32) * 0.5, 100)
            engine.deck_a.play()
            engine.deck_b.play()
            engine.start_recording(path)

            first = engine.render_frames(10)
            second = engine.render_frames(10)
            engine.stop_recording()
            recorded, sample_rate = sf.read(path, always_2d=True)

            self.assertEqual(first.shape, (10, 2))
            self.assertEqual(second.shape, (10, 2))
            self.assertEqual(sample_rate, 100)
            self.assertEqual(recorded.shape, (20, 2))
            self.assertGreater(np.max(recorded), 0.5)

    def test_monitor_mix_can_follow_selected_deck_independently(self):
        engine = DJEngine(sample_rate=100)
        engine.deck_a.load(np.ones(20, dtype=np.float32), 100)
        engine.deck_b.load(np.ones(20, dtype=np.float32) * 0.5, 100)
        engine.deck_a.play()
        engine.deck_b.play()
        engine.monitor_stream = object()
        engine.monitor_b = True

        engine.render_frames(4)

        self.assertEqual(len(engine._monitor_blocks), 1)
        np.testing.assert_allclose(engine._monitor_blocks[0], 0.5)


if __name__ == "__main__":
    unittest.main()
