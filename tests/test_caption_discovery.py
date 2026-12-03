"""Folder checks must find common SRT suffix casing and reject ambiguity."""
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest

from magic_encoder.core import EncoderSession, Preset

ROOT = Path(__file__).resolve().parents[1]


class CaptionDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-caption-discovery-")
        self.base = Path(self.workspace.name)
        self.source = self.base / "sources"
        self.source.mkdir()
        self.media = self.source / "Campaign.MP4"
        self.caption = self.source / "Campaign.SRT"
        original = ROOT / "fixtures/campaign/06_unchanged.mp4"
        shutil.copyfile(original, self.media)
        shutil.copyfile(original.with_suffix(".srt"), self.caption)

    def tearDown(self):
        self.workspace.cleanup()

    def test_uppercase_sidecar_is_delivered_without_changing_original_bytes(self):
        originals = {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
                     for p in (self.media, self.caption)}
        with EncoderSession(self.base / "project") as session:
            job = session.import_folder(self.source, [Preset()])[0]
            self.assertTrue(job["plan"]["ready"], job["plan"])
            self.assertEqual(Path(job["caption_path"]), self.caption)
            session.approve()
            session.run()
            job = session.jobs()[0]
            self.assertEqual(job["status"], "complete", job.get("error"))
            self.assertEqual(Path(job["output"]).with_suffix(".srt").read_bytes(), self.caption.read_bytes())
            self.assertEqual(Path(job["output"]).read_bytes(), self.media.read_bytes())
        for path, before in originals.items():
            self.assertEqual((hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns), before)

    def test_duplicate_suffix_case_blocks_only_ambiguous_source_until_resolved(self):
        duplicate = self.source / "Campaign.srt"
        duplicate.write_text("1\n00:00:00,500 --> 00:00:01,500\nDifferent authored caption\n")
        shutil.copyfile(self.media, self.source / "Good.mp4")
        shutil.copyfile(self.caption, self.source / "Good.SrT")
        with EncoderSession(self.base / "project") as session:
            rows = session.import_folder(self.source, [Preset()])
            by_name = {j["source_name"]: j for j in rows}
            bad = by_name["Campaign.MP4"]
            self.assertEqual(bad["status"], "blocked")
            self.assertIn("caption_discovery", [i["code"] for i in bad["plan"]["issues"]])
            self.assertEqual(by_name["Good.mp4"]["status"], "pending")
            self.assertEqual(session.approve(), 1)
            duplicate.unlink()
            updated = session.update_job(bad["id"], {})
            self.assertTrue(updated["plan"]["ready"], updated["plan"])
            self.assertFalse(updated["approved"])
            session.approve(bad["id"])
            session.run()
            self.assertEqual([j["status"] for j in session.jobs()], ["complete", "complete"])
