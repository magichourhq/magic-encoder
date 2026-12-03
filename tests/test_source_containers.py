"""Renamed script/playlist files must not escape single-file source hashing."""
from pathlib import Path
import shutil
import tempfile
import unittest

from magic_encoder.core import EncoderError, EncoderSession, Preset, inspect_media

ROOT = Path(__file__).resolve().parents[1]


class SourceContainerTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-container-test-")
        self.base = Path(self.workspace.name)
        self.source = self.base / "sources"
        self.source.mkdir()
        external = self.base / "outside-source.mp4"
        shutil.copyfile(ROOT / "fixtures" / "campaign" / "06_unchanged.mp4", external)
        try:
            (self.source / "asset.mp4").symlink_to(external)
        except OSError as exc:
            self.workspace.cleanup()
            self.skipTest(f"This host cannot create symbolic links: {exc}")
        self.playlist = self.source / "renamed_playlist.mp4"
        self.playlist.write_text("ffconcat version 1.0\nfile asset.mp4\nduration 4.000\n")
        shutil.copyfile(ROOT / "fixtures" / "campaign" / "06_unchanged.srt", self.playlist.with_suffix(".srt"))

    def tearDown(self):
        self.workspace.cleanup()

    def test_ffconcat_renamed_as_mp4_is_rejected_by_real_inspection(self):
        with self.assertRaises(EncoderError):
            inspect_media(self.playlist)

    def test_playlist_becomes_blocked_row_and_does_not_prevent_regular_source_export(self):
        for suffix in (".mp4", ".srt"):
            shutil.copyfile(ROOT / "fixtures" / "campaign" / ("06_unchanged" + suffix),
                            self.source / ("good" + suffix))
        with EncoderSession(self.base / "project") as session:
            rows = session.import_folder(self.source, [Preset()])
            by_name = {row["source_name"]: row for row in rows}
            self.assertEqual(set(by_name), {"good.mp4", "renamed_playlist.mp4"})
            self.assertEqual(by_name["renamed_playlist.mp4"]["status"], "blocked")
            self.assertTrue(any(issue["severity"] == "blocker"
                                for issue in by_name["renamed_playlist.mp4"]["plan"]["issues"]))
            self.assertEqual(by_name["good.mp4"]["status"], "pending")
            session.approve()
            session.run()
            completed = {row["source_name"]: row for row in session.jobs()}
            self.assertEqual(completed["good.mp4"]["status"], "complete")
            self.assertEqual(completed["renamed_playlist.mp4"]["status"], "blocked")
            self.assertFalse(Path(completed["renamed_playlist.mp4"]["output"]).exists())
            self.assertFalse(session.manifest()["all_complete"])


if __name__ == "__main__":
    unittest.main()
