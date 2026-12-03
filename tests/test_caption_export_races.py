"""Real export must retain approved captions through source/output races."""
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest

from magic_encoder.core import EncoderSession, Preset

ROOT = Path(__file__).resolve().parents[1]


class CaptionExportRaceTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-caption-race-")
        self.base = Path(self.workspace.name)
        self.source = self.base / "sources"
        self.source.mkdir()
        for suffix in (".mp4", ".srt"):
            shutil.copyfile(ROOT / "fixtures" / "campaign" / ("06_unchanged" + suffix),
                            self.source / ("clip" + suffix))
        self.media_hash = hashlib.sha256((self.source / "clip.mp4").read_bytes()).hexdigest()
        self.approved_caption = (self.source / "clip.srt").read_text()

    def tearDown(self):
        self.workspace.cleanup()

    def assert_failed_without_committed_media(self, session):
        job = session.jobs()[0]
        self.assertEqual(job["status"], "failed", job)
        self.assertFalse(Path(job["output"]).exists(), "Changed captions reached the successful delivery folder")
        self.assertEqual(hashlib.sha256((self.source / "clip.mp4").read_bytes()).hexdigest(), self.media_hash)

    def test_source_sidecar_replaced_during_real_export_invalidates_approval(self):
        changed = []
        with EncoderSession(self.base / "project") as session:
            session.import_folder(self.source, [Preset()])
            session.approve()

            def replace_sidecar(event):
                if event["status"] == "running" and not changed:
                    sidecar = self.source / "clip.srt"
                    replacement = self.source / "clip.srt.new"
                    replacement.write_text(self.approved_caption.replace("BLUE PANEL", "UNAPPROVED BLUE PANEL"))
                    replacement.replace(sidecar)
                    changed.append(True)

            session.run(on_event=replace_sidecar)
            self.assertEqual(changed, [True], "The real export never reached the intended interleaving")
            self.assert_failed_without_committed_media(session)

    def test_actual_delivered_cues_must_equal_frozen_approved_cues(self):
        changed = []
        with EncoderSession(self.base / "project") as session:
            session.import_folder(self.source, [Preset()])
            session.approve()

            def replace_staged_sidecar(event):
                if event["status"] == "checking" and not changed:
                    candidates = list(session.staging_dir.glob("*/clip.srt"))
                    self.assertEqual(len(candidates), 1)
                    candidates[0].write_text(self.approved_caption.replace("GREEN PANEL", "UNAPPROVED GREEN PANEL"))
                    changed.append(True)

            session.run(on_event=replace_staged_sidecar)
            self.assertEqual(changed, [True], "The real export never reached the postflight interleaving")
            self.assert_failed_without_committed_media(session)
            self.assertEqual((self.source / "clip.srt").read_text(), self.approved_caption)

    def test_valid_crlf_srt_with_fractional_milliseconds_keeps_its_original_bytes(self):
        original = ("1\r\n00:00:00,500 --> 00:00:01,500\r\nBLUE PANEL\r\n\r\n"
                    "2\r\n00:00:02,000 --> 00:00:03,000\r\nGREEN PANEL\r\n\r\n"
                    "3\r\n00:00:03,587 --> 00:00:04,000\r\nAMBER PANEL\r\n").encode()
        sidecar = self.source / "clip.srt"
        sidecar.write_bytes(original)
        with EncoderSession(self.base / "project") as session:
            session.import_folder(self.source, [Preset()])
            session.approve()
            session.run()
            job = session.jobs()[0]
            self.assertEqual(job["status"], "complete", job)
            self.assertEqual(Path(job["output"]).with_suffix(".srt").read_bytes(), original)
            self.assertEqual(sidecar.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
