"""Check approved timing at the actual SRT resolution after boundary trim."""
from pathlib import Path
import tempfile
import unittest

from magic_encoder.core import caption_plan, parse_srt, render_srt


class CaptionResolutionTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-srt-resolution-")
        self.path = Path(self.workspace.name) / "authored.srt"
        self.path.write_bytes(b"1\n00:00:03,533 --> 00:00:04,053\nAMBER PANEL\n")
        self.original = self.path.read_bytes(), self.path.stat().st_mtime_ns

    def tearDown(self):
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), self.original)
        self.workspace.cleanup()

    def choices(self, end, tolerance=.08):
        return {"caption_offset_ms": -600, "trim_captions": True,
                "caption_anchors": [{"text": "AMBER PANEL", "start": 2.933, "end": end}],
                "caption_reference": "Authored timing reference at a fractional video end",
                "caption_anchor_tolerance_seconds": tolerance}

    def test_fractional_video_end_uses_delivered_milliseconds_before_anchor_check(self):
        plan = caption_plan(self.path, 3.333334, self.choices(3.253))
        self.assertFalse(any(i["severity"] == "blocker" for i in plan["issues"]), plan)
        self.assertEqual(plan["sync_status"], "reference_match")
        self.assertEqual(plan["cues"][0]["end"], 3.333)
        self.assertEqual(plan["preview"][0]["after"], [2.933, 3.333])
        actual = Path(self.workspace.name) / "delivered.srt"
        actual.write_text(render_srt(plan["cues"]), encoding="utf-8")
        self.assertEqual(parse_srt(actual), plan["cues"])
        checks = self.choices(3.253)
        checks.update(caption_offset_ms=0, trim_captions=False)
        self.assertEqual(caption_plan(actual, 3.333334, checks)["sync_status"], "reference_match")

    def test_eighty_one_millisecond_error_remains_a_blocker(self):
        plan = caption_plan(self.path, 3.333334, self.choices(3.252))
        self.assertTrue(any(i["code"] == "caption_anchor_drift" for i in plan["issues"]))

    def test_reference_precision_is_preserved(self):
        # Rounding the reference itself would conceal this real0.2ms excess.
        plan = caption_plan(self.path, 3.333334, self.choices(3.2536, .0792))
        self.assertTrue(any(i["code"] == "caption_anchor_drift" for i in plan["issues"]))

    def test_trim_that_collapses_a_cue_at_srt_resolution_is_blocked_before_export(self):
        tiny = Path(self.workspace.name) / "tiny.srt"
        tiny.write_bytes(b"1\n00:00:00,001 --> 00:00:00,002\nAuthored short cue\n")
        plan = caption_plan(tiny, .0014, {"trim_captions": True, "captions_reviewed": True})
        self.assertEqual(plan["cues"][0]["start"], plan["cues"][0]["end"])
        self.assertTrue(any(i["code"] == "captions_bounds" for i in plan["issues"]))


if __name__ == "__main__":
    unittest.main()
