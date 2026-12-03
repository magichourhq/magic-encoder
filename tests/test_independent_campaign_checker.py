#!/usr/bin/env python3
"""Independent synthetic-campaign controls; never imports the app."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).absolute().parent
ROOT = next(p for p in HERE.parents if (p / "pyproject.toml").is_file())
spec = importlib.util.spec_from_file_location("independent_campaign_checker",ROOT / "scripts/check_campaign_delivery.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
TRUTH = json.loads((ROOT / "fixtures/truth.json").read_text())
FIXTURES = {f["source"]:f for f in TRUTH["fixtures"]}
REELS = TRUTH["target_contract"]["reels"]


class IndependentControls(unittest.TestCase):
    def test_original_defects_are_observed(self):
        expected = {"01_wrong_dimensions.mp4":"every_frame_geometry_sar_progressive",
                    "02_variable_fps.mp4":"integer_pts_target_grid",
                    "03_incorrect_rotation.mp4":"rotation_metadata",
                    "04_clipped_audio.mp4":"decoded_sample_peak_above_minus_0_9_dbfs"}
        for name, defect in expected.items():
            with self.subTest(name=name):
                found = checker.inspect(("/usr/bin/ffmpeg","/usr/bin/ffprobe"),ROOT/"fixtures/campaign"/name,REELS)
                self.assertIn(defect,found["failures"])

    def test_caption_semantics_use_authored_reference(self):
        f = FIXTURES["05_caption_drift.mp4"]
        actual = checker.captions(ROOT/"fixtures/campaign"/f["captions"],f["caption_anchors"],checker.Fraction(4))
        self.assertIn("caption_anchor_drift",actual["failures"])
        self.assertIn("caption_out_of_actual_bounds",actual["failures"])
        with tempfile.TemporaryDirectory(prefix="magic-independent-srt-") as folder:
            path = Path(folder)/"test.srt"
            path.write_text("1\n00:00:00,580 --> 00:00:01,580\nBLUE PANEL\n\n2\n00:00:02,000 --> 00:00:03,000\nGREEN PANEL\n\n3\n00:00:03,600 --> 00:00:04,000\nAMBER PANEL\n")
            self.assertEqual([],checker.captions(path,f["caption_anchors"],checker.Fraction(4))["failures"])
            path.write_text(path.read_text().replace("00:00:00,580","00:00:00,581"))
            self.assertIn("caption_anchor_drift",checker.captions(path,f["caption_anchors"],checker.Fraction(4))["failures"])

    def test_authored_pixels_accept_upright_and_reject_rotated_reference(self):
        f = FIXTURES["06_unchanged.mp4"]
        cues = checker.captions(ROOT/"fixtures/campaign"/f["captions"],f["caption_anchors"],checker.Fraction(4))["cues"]
        positive = checker.pixel_oracle("/usr/bin/ffmpeg",ROOT/"fixtures/campaign"/f["source"],f,REELS,"pad",cues)
        self.assertEqual([],positive["failures"])
        with tempfile.TemporaryDirectory(prefix="magic-independent-orientation-") as folder:
            output = Path(folder) / "authored-upside-down.mp4"
            subprocess.run(["/usr/bin/ffmpeg", "-v", "error", "-nostdin", "-threads", "2",
                "-filter_threads", "1", "-i", str(ROOT/"fixtures/campaign"/f["source"]),
                "-vf", "hflip,vflip", "-c:v", "libx264", "-preset", "ultrafast", "-threads:v", "2",
                "-pix_fmt", "yuv420p", "-c:a", "copy", str(output)],
                check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
            rotated = checker.pixel_oracle("/usr/bin/ffmpeg",output,f,REELS,"pad",cues)
        self.assertIn("pixel_upright_arrow",rotated["failures"])
        self.assertIn("pixel_timed_panel",rotated["failures"])

    def test_compatible_original_passes_without_copying(self):
        found = checker.inspect(("/usr/bin/ffmpeg","/usr/bin/ffprobe"),ROOT/"fixtures/campaign/06_unchanged.mp4",REELS)
        self.assertEqual([],found["failures"])
        self.assertEqual(120,found["frame_count"])
        self.assertEqual("4",found["video_end"])

    def test_paths_reject_traversal_and_symlinks(self):
        with tempfile.TemporaryDirectory(prefix="magic-independent-path-") as folder:
            root = Path(folder)
            original = root/"original"
            original.write_bytes(b"preserved")
            (root/"alias").symlink_to(original)
            (root/"sub").mkdir()
            (root/"aliasdir").symlink_to(root/"sub",target_is_directory=True)
            for value in ("../original","/etc/passwd","alias","aliasdir/test","x\\y"):
                with self.subTest(value=value),self.assertRaises(ValueError):
                    checker.child(root,value)
            self.assertEqual(original,checker.child(root,"original"))
            self.assertEqual(b"preserved",original.read_bytes())

    def test_inventory_rejects_unlisted_missing_and_directory_symlink(self):
        with tempfile.TemporaryDirectory(prefix="magic-independent-inventory-") as folder:
            base = Path(folder)
            root = base/"checked"
            root.mkdir()
            held = base/"held"
            held.mkdir()
            (held/"must-not-traverse.txt").write_bytes(b"outside")
            (root/"media.mp4").write_bytes(b"fixture placeholder")
            self.assertEqual([],checker.inventory(root,{"media.mp4"})["failures"])
            (root/"extra.txt").write_bytes(b"unlisted")
            (root/"alias").symlink_to(held,target_is_directory=True)
            found = checker.inventory(root,{"media.mp4","missing.srt"})
            self.assertIn("unlisted_inventory_entry:extra.txt",found["failures"])
            self.assertIn("missing_inventory_entry:missing.srt",found["failures"])
            self.assertIn("unsafe_inventory_entry:alias",found["failures"])
            self.assertNotIn("alias/must-not-traverse.txt",found["entries"])
            self.assertEqual(b"outside",(held/"must-not-traverse.txt").read_bytes())
            (root/"pretend.json").mkdir()
            self.assertIn("inventory_kind_mismatch:pretend.json",checker.inventory(root,{"media.mp4","pretend.json"})["failures"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
