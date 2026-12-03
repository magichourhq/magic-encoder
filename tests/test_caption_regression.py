"""Caption correctness cases use real sidecar files and explicit timing truth."""
from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import unittest

from magic_encoder.core import EncoderError, caption_plan, parse_srt


class CaptionRegressionTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-caption-test-")
        self.path = Path(self.workspace.name) / "clip.srt"
        self.path.write_text("1\n00:00:00,500 --> 00:00:01,500\nBLUE PANEL\n\n"
                             "2\n00:00:02,000 --> 00:00:03,000\nGREEN PANEL\n", encoding="utf-8")
        self.anchors = [{"start": .5, "end": 1.5, "text": "BLUE PANEL"},
                        {"start": 2.0, "end": 3.0, "text": "GREEN PANEL"}]

    def tearDown(self):
        self.workspace.cleanup()

    def test_unreferenced_captions_remain_semantically_unverified(self):
        result = caption_plan(self.path, 4, {})
        self.assertEqual(result["sync_status"], "unverified")
        self.assertTrue(any(issue["code"] == "caption_sync_unverified" for issue in result["issues"]))
        self.assertFalse(any(issue["severity"] == "blocker" for issue in result["issues"]))

    def test_manual_review_does_not_claim_automatic_semantic_validation(self):
        result = caption_plan(self.path, 4, {"captions_reviewed": True})
        self.assertEqual(result["sync_status"], "operator_reviewed")
        self.assertTrue(any(issue["code"] == "caption_manual_review" for issue in result["issues"]))

    def test_in_bounds_drift_fails_trusted_reference(self):
        self.path.write_text("1\n00:00:00,500 --> 00:00:01,500\nBLUE PANEL\n\n"
                             "2\n00:00:02,600 --> 00:00:03,600\nGREEN PANEL\n", encoding="utf-8")
        result = caption_plan(self.path, 4, {"caption_anchors": self.anchors, "caption_reference": "Authored panel times"})
        self.assertEqual(result["sync_status"], "reference_mismatch")
        self.assertTrue(any(issue["code"] == "caption_anchor_drift" and issue["severity"] == "blocker"
                            for issue in result["issues"]))
        self.assertFalse(any(issue["code"] == "captions_bounds" for issue in result["issues"]))

    def test_duplicate_anchors_cannot_hide_unchecked_cue(self):
        try:
            result = caption_plan(self.path, 4, {"caption_anchors": [self.anchors[0], self.anchors[0]],
                                                "caption_reference": "Duplicate BLUE anchors leave GREEN unchecked"})
        except EncoderError:
            return  # Rejecting an ambiguous reference is an acceptable outcome.
        self.assertTrue(any(issue["code"] == "unanchored_captions" or issue["severity"] == "blocker"
                            for issue in result["issues"]),
                        "Duplicate BLUE anchors made the unrelated GREEN cue appear checked")

    def test_ambiguous_duplicate_cue_text_does_not_match_one_anchor(self):
        self.path.write_text("1\n00:00:00,500 --> 00:00:01,500\nBLUE PANEL\n\n"
                             "2\n00:00:02,000 --> 00:00:03,000\nBLUE PANEL\n", encoding="utf-8")
        result = caption_plan(self.path, 4, {"caption_anchors": [self.anchors[0]], "caption_reference": "Authored panel times"})
        self.assertEqual(result["sync_status"], "reference_mismatch")

    def test_adjustment_preview_keeps_original_hash_and_exact_boundary_change(self):
        self.path.write_text("1\n00:00:01,100 --> 00:00:02,100\nBLUE PANEL\n\n"
                             "2\n00:00:04,200 --> 00:00:04,800\nAMBER PANEL\n", encoding="utf-8")
        before = self.path.read_bytes()
        result = caption_plan(self.path, 4, {"caption_offset_ms": -600, "trim_captions": True})
        self.assertEqual(result["source_sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(result["preview"][0]["before"], [1.1, 2.1])
        self.assertEqual(result["preview"][0]["after"], [.5, 1.5])
        self.assertEqual(result["preview"][1]["before"], [4.2, 4.8])
        self.assertEqual(result["preview"][1]["after"], [3.6, 4])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(any(issue["code"] == "caption_trim_selected" for issue in result["issues"]))

    def test_outside_cue_is_blocked_until_explicit_choice(self):
        self.path.write_text("1\n00:00:03,600 --> 00:00:04,200\nAMBER PANEL\n", encoding="utf-8")
        original = caption_plan(self.path, 4, {})
        self.assertTrue(any(issue["code"] == "captions_bounds" for issue in original["issues"]))
        adjusted = caption_plan(self.path, 4, {"trim_captions": True})
        self.assertFalse(any(issue["severity"] == "blocker" for issue in adjusted["issues"]))
        self.assertEqual(adjusted["cues"][0]["end"], 4)

    def test_timestamp_quantization_boundary_does_not_create_false_blocker(self):
        self.path.write_text("1\n00:00:03,600 --> 00:00:04,000\nAMBER PANEL\n", encoding="utf-8")
        # A Matroska millisecond timebase reports 3.933 + .066 for a
        # four-second, 60-frame source. Its end is exactly the allowed 1ms away.
        before = self.path.read_bytes()
        valid = caption_plan(self.path, 3.933 + .066, {})
        self.assertFalse(any(i["severity"] == "blocker" for i in valid["issues"]))
        self.assertEqual(valid["preview"], [])
        self.assertEqual(self.path.read_bytes(), before)
        outside = caption_plan(self.path, 3.9988, {})
        self.assertTrue(any(i["code"] == "captions_bounds" for i in outside["issues"]))

    def test_reference_tolerance_includes_its_exact_boundary(self):
        anchors = [{**a, "start": a["start"] + .08, "end": a["end"] + .08} for a in self.anchors]
        valid = caption_plan(self.path, 4, {"caption_anchors": anchors, "caption_reference": "80ms boundary"})
        self.assertEqual(valid["sync_status"], "reference_match")
        anchors[0]["start"] += .001
        outside = caption_plan(self.path, 4, {"caption_anchors": anchors, "caption_reference": "81ms outside boundary"})
        self.assertEqual(outside["sync_status"], "reference_mismatch")

    def test_overlap_invalid_encoding_control_characters_and_markup(self):
        invalid = [b"\xff\xfe\xfa", b"1\n00:00:00,500 --> 00:00:01,500\nBLUE\x00PANEL\n",
                   b"1\n00:00:00,500 --> 00:00:01,500\n<i>BLUE</i>\n"]
        for data in invalid:
            with self.subTest(data=data):
                self.path.write_bytes(data)
                with self.assertRaises(EncoderError):
                    parse_srt(self.path)
        self.path.write_text("1\n00:00:00,500 --> 00:00:02,500\nBLUE PANEL\n\n"
                             "2\n00:00:02,000 --> 00:00:03,000\nGREEN PANEL\n", encoding="utf-8")
        result = caption_plan(self.path, 4, {})
        self.assertTrue(any(issue["code"] == "captions_overlap" for issue in result["issues"]))


if __name__ == "__main__":
    unittest.main()
