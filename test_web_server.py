import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import web_server


class WebServerTests(unittest.TestCase):
    def test_validates_only_external_http_urls(self):
        self.assertEqual(
            web_server.validate_media_url("https://youtu.be/dQw4w9WgXcQ"),
            "https://youtu.be/dQw4w9WgXcQ",
        )
        for invalid in (
            "",
            "file:///tmp/audio",
            "http://localhost/video",
            "https://example.com/audio",
            "https://www.youtube.com/watch",
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    web_server.validate_media_url(invalid)

    def test_library_lists_only_supported_audio_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "track.mp3").write_bytes(b"audio")
            (root / "notes.txt").write_text("not audio", encoding="utf-8")
            with patch.object(web_server, "DOWNLOAD_DIR", root):
                items = web_server.library_items()

            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["filename"], "track.mp3")
            self.assertEqual(items[0]["url"], "/media/track.mp3")

    def test_media_cache_lists_downloads_but_not_internal_samples(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "base_sounds").mkdir()
            (root / "base_sounds" / "kick.wav").write_bytes(b"internal")
            (root / "song.wav").write_bytes(b"library")
            with patch.object(web_server, "DOWNLOAD_DIR", root):
                items = web_server.library_items()

            self.assertEqual([item["filename"] for item in items], ["song.wav"])

    def test_existing_download_is_reused_after_ytdlp_returns_none(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            track = root / "Example.mp3"
            track.write_bytes(b"audio")
            with (
                patch.object(web_server, "DOWNLOAD_DIR", root),
                patch.object(
                    web_server,
                    "media_info",
                    return_value={"title": "Example"},
                ),
            ):
                result = web_server.resolve_download_result(
                    None,
                    "https://example.com/video",
                    "1",
                )
            self.assertEqual(result, track)


if __name__ == "__main__":
    unittest.main()
