import tempfile
import unittest
from pathlib import Path

import soundfile as sf
import numpy as np

from dj_library import DJLibrary


class DJLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.audio = self.root / "demo.wav"
        sf.write(self.audio, np.zeros(22050, dtype=np.float32), 22050)
        self.library = DJLibrary(self.root / "library.sqlite")

    def tearDown(self):
        self.library.close()
        self.temp.cleanup()

    def test_tracks_are_analyzed_cached_and_searchable(self):
        track = self.library.analyze(self.audio)
        cached = self.library.analyze(self.audio)

        self.assertEqual(track.path, cached.path)
        self.assertEqual(len(self.library.search("demo")), 1)
        self.assertGreater(len(cached.waveform), 0)

    def test_playlists_favorites_and_history_are_persisted(self):
        self.library.analyze(self.audio)
        playlist_id = self.library.create_playlist("Set")
        self.library.add_to_playlist(playlist_id, self.audio)
        self.library.set_favorite(self.audio, True)
        self.library.record_play(self.audio)

        self.assertEqual(len(self.library.playlist_tracks(playlist_id)), 1)
        self.assertTrue(self.library.search(favorites_only=True)[0].favorite)
        self.assertEqual(self.library.history()[0].play_count, 1)


if __name__ == "__main__":
    unittest.main()
