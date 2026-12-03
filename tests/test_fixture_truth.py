"""Independent integrity and defect checks for the retained synthetic campaign."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class FixtureTruthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truth = json.loads((ROOT / "fixtures" / "truth.json").read_text())
        cls.items = {row["id"]: row for row in cls.truth["fixtures"]}

    def test_complete_rights_cleared_campaign_and_hashes(self):
        self.assertEqual(len(self.items), 6)
        self.assertEqual(self.truth["license"], "CC0-1.0")
        for row in self.items.values():
            for key, hash_key in (("source", "source_sha256"), ("captions", "captions_sha256")):
                data = (ROOT / "fixtures" / "campaign" / row[key]).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), row[hash_key], row[key])

    @unittest.skipUnless(shutil.which("ffprobe"), "ffprobe is required to independently inspect fixtures")
    def test_real_frame_timestamps_are_variable(self):
        row = self.items["02_variable_fps"]
        result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames",
                                 "-show_entries", "frame=best_effort_timestamp_time", "-of", "json",
                                 str(ROOT / "fixtures" / "campaign" / row["source"])],
                                check=True, capture_output=True, text=True)
        times = [float(frame["best_effort_timestamp_time"]) for frame in json.loads(result.stdout)["frames"]]
        deltas = [b - a for a, b in zip(times, times[1:])]
        self.assertTrue(any(abs(delta - 1 / 15) < .001 for delta in deltas))
        self.assertTrue(any(abs(delta - 1 / 30) < .001 for delta in deltas))
        self.assertGreater(max(deltas) - min(deltas), .03)

    def test_rotation_and_audio_conditions_measured(self):
        rotated = self.items["03_incorrect_rotation"]["ffprobe"]["streams"][0]
        self.assertEqual((rotated["width"], rotated["height"]), (1080, 1920))
        self.assertTrue(any(abs(float(side.get("rotation", 0))) == 90
                            for side in rotated.get("side_data_list", [])))
        clipped = self.items["04_clipped_audio"]["decoded_audio"]
        self.assertGreater(clipped["sample_peak_dbfs"], 0)
        self.assertGreater(clipped["samples_at_or_above_0_999"], 100)

    def test_pass_through_candidate_has_reels_media_contract(self):
        row = self.items["06_unchanged"]
        streams = row["ffprobe"]["streams"]
        video = next(stream for stream in streams if stream["codec_type"] == "video")
        audio = next(stream for stream in streams if stream["codec_type"] == "audio")
        self.assertEqual((video["width"], video["height"], video["codec_name"], video["pix_fmt"]),
                         (1080, 1920, "h264", "yuv420p"))
        self.assertEqual(video["avg_frame_rate"], "30/1")
        self.assertEqual((audio["codec_name"], int(audio["sample_rate"]), audio["channels"]), ("aac", 48000, 2))
        self.assertLessEqual(row["decoded_audio"]["sample_peak_dbfs"], -1)
        self.assertFalse(row["video_timing"]["variable_cadence"])
        self.assertEqual(row["expected_defects"], [])

    def test_caption_fixture_has_in_bounds_semantic_drift_and_out_of_bounds_cue(self):
        row = self.items["05_caption_drift"]
        srt = (ROOT / "fixtures" / "campaign" / row["captions"]).read_text()
        self.assertIn("00:00:02,600 --> 00:00:03,600\nGREEN PANEL", srt)
        self.assertIn("00:00:01,100 --> 00:00:02,100\nBLUE PANEL", srt)
        self.assertIn("00:00:04,200 --> 00:00:04,800", srt)
        green = next(anchor for anchor in row["caption_anchors"] if anchor["text"] == "GREEN PANEL")
        self.assertEqual((green["start"], green["end"]), (2.0, 3.0))
        self.assertLess(3.6, row["duration_seconds"])
        self.assertGreater(.6, row["caption_anchor_tolerance_seconds"])


if __name__ == "__main__":
    unittest.main()
