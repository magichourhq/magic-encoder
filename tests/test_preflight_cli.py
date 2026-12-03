"""The actual CLI checks existing source bytes without running an export."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from magic_encoder.core import Preset

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))

# Audit events observe the real process and temporary-directory operations.
# They do not replace the encoder, importer, filesystem or command handler.
AUDITED_CLI = r'''
import json, os, pathlib, runpy, sys
audit_path = pathlib.Path(os.environ["MAGIC_ENCODER_PREFLIGHT_AUDIT"])
def observe(event, args):
    if event == "tempfile.mkdtemp":
        value = {"event": event, "path": str(args[0])}
    elif event == "subprocess.Popen":
        value = {"event": event, "executable": str(args[0]), "arguments": list(args[1])}
    else:
        return
    with audit_path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(value) + "\n")
sys.addaudithook(observe)
runpy.run_module("magic_encoder", run_name="__main__")
'''


def fingerprint(folder):
    return {path.relative_to(folder).as_posix():
            (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
            for path in folder.rglob("*") if path.is_file()}


@unittest.skipUnless(PHASE >= 2, "Read-only delivery preflight, hours 4–8")
class PreflightCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Local FFmpeg and ffprobe are required")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="magic-encoder-preflight-fixtures-")
        cls.authored = Path(cls.fixtures.name) / "authored.mp4"
        command = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                   "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=30:d=2",
                   "-f", "lavfi", "-i", "sine=frequency=880:sample_rate=48000:duration=2",
                   "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                   "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-threads:a", "2",
                   "-b:a", "192000", "-ac", "2", cls.authored]
        result = subprocess.run([str(value) for value in command], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=60)
        if result.returncode or result.stderr.strip():
            raise AssertionError(result.stderr.decode(errors="replace"))
        cls.clipped = Path(cls.fixtures.name) / "clipped.mkv"
        command = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                   "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=30:d=2",
                   "-f", "lavfi", "-i", "aevalsrc=1.4*sin(2*PI*880*t):s=48000:d=2:c=stereo",
                   "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                   "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-threads:a", "2", cls.clipped]
        result = subprocess.run([str(value) for value in command], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=60)
        if result.returncode or result.stderr.strip():
            raise AssertionError(result.stderr.decode(errors="replace"))

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-preflight-test-")
        self.base = Path(self.workspace.name)
        self.source = self.base / "source files Ω"
        self.source.mkdir()
        self.media = self.source / "campaign.mp4"
        shutil.copyfile(self.authored, self.media)
        self.caption = self.media.with_suffix(".srt")
        self.caption.write_bytes(b"1\r\n00:00:00,500 --> 00:00:01,500\r\nAuthored BLUE PANEL\r\n")
        self.temporary = self.base / "private temporary work"
        self.temporary.mkdir()
        self.preset = Preset(id="test-copy", name="Authored two-second delivery", width=160, height=90,
                             fps=30, duration_seconds=2, min_duration=1, max_duration=3).to_dict()
        self.preset_file = self.base / "preset.json"
        self.preset_file.write_text(json.dumps(self.preset), encoding="utf-8")
        self.audit = self.base / "audit.ndjson"

    def tearDown(self):
        self.workspace.cleanup()

    def call(self, *extra, preset_file=True, expected=0):
        before = fingerprint(self.source)
        command = [sys.executable, "-c", AUDITED_CLI, "preflight", "--source", str(self.source)]
        if preset_file:
            command += ["--preset-file", str(self.preset_file)]
        command += [str(value) for value in extra]
        env = dict(os.environ, TMPDIR=str(self.temporary), MAGIC_ENCODER_PREFLIGHT_AUDIT=str(self.audit))
        result = subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, env=env, timeout=60)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "", result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(fingerprint(self.source), before, "Preflight modified original bytes or mtimes")
        self.assertEqual(list(self.temporary.iterdir()), [], "Preflight left a private project behind")
        events = [json.loads(line) for line in self.audit.read_text().splitlines()] if self.audit.exists() else []
        for event in events:
            if event["event"] == "tempfile.mkdtemp":
                self.assertFalse(Path(event["path"]).exists(), "Private project survived CLI completion")
                self.assertNotIn(event["path"], result.stdout, "Report leaked a removed project path")
            elif event["event"] == "subprocess.Popen":
                arguments = event["arguments"]
                self.assertNotIn("libx264", arguments, "Preflight encoded video")
                if Path(event["executable"]).name == "ffmpeg":
                    self.assertTrue("-version" in arguments or arguments[-1] == "pipe:1",
                                    "Preflight wrote encoded media")
        for row in payload.get("files", []):
            self.assertFalse({"output", "output_relative", "job_id", "id", "approved"} & row.keys())
        return payload, events

    def choices(self, value):
        path = self.base / "adjustments.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_compatible_source_is_a_technical_match_with_honest_semantic_warning(self):
        payload, events = self.call()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["ready_for_approval"])
        self.assertEqual(payload["counts"]["matches_without_changes"], 1)
        row = payload["files"][0]
        self.assertEqual(row["source_relative"], self.media.name)
        self.assertEqual(row["plan"]["method"], "copy")
        self.assertEqual(row["plan"]["caption"]["sync_status"], "unverified")
        self.assertEqual(payload["blockers"], [])
        self.assertTrue(any(issue["code"] == "caption_sync_unverified" for issue in payload["warnings"]))
        self.assertEqual(sum(event["event"] == "tempfile.mkdtemp" for event in events), 1)

    def test_wrong_geometry_is_a_mismatch_even_when_fixes_are_ready_for_approval(self):
        second = {**self.preset, "id": "portrait", "width": 180, "height": 320}
        self.preset_file.write_text(json.dumps([self.preset, second]), encoding="utf-8")
        payload, _ = self.call(expected=2)
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["ready_for_approval"])
        self.assertEqual(payload["counts"]["checks"], 2)
        self.assertEqual(payload["counts"]["matches_without_changes"], 1)
        self.assertEqual(payload["counts"]["requires_changes"], 1)
        row = next(row for row in payload["files"] if row["target"] == "portrait")
        self.assertFalse(row["matches_without_changes"])
        self.assertTrue(row["plan"]["video_encode"])
        self.assertTrue(any("Scale to fit 180" in fix for fix in row["plan"]["fixes"]))

    def test_missing_required_caption_blocks_otherwise_compatible_media(self):
        self.caption.unlink()
        payload, _ = self.call(expected=2)
        self.assertFalse(payload["ready_for_approval"])
        self.assertEqual(payload["counts"]["blocked"], 1)
        self.assertTrue(any(issue["code"] == "captions_missing" for issue in payload["blockers"]))

    def test_caption_offset_is_a_proposed_change_even_if_media_is_copied(self):
        choices = self.choices({self.media.name: {"caption_offset_ms": 100}})
        payload, _ = self.call("--adjustments", choices, expected=2)
        row = payload["files"][0]
        self.assertTrue(payload["ready_for_approval"])
        self.assertFalse(row["matches_without_changes"])
        self.assertEqual(row["plan"]["method"], "copy")
        self.assertEqual(row["plan"]["caption"]["preview"][0]["after"], [.6, 1.6])

    def test_approved_caption_anchors_distinguish_actual_match_from_drift(self):
        value = {self.media.name: {"caption_anchors": [{"text": "Authored BLUE PANEL", "start": .5, "end": 1.5}],
                                   "caption_reference": "Locally authored BLUE panel timing"}}
        choices = self.choices(value)
        payload, _ = self.call("--adjustments", choices)
        self.assertEqual(payload["files"][0]["plan"]["caption"]["sync_status"], "reference_match")
        value[self.media.name]["caption_anchors"][0]["start"] = .8
        choices = self.choices(value)
        payload, _ = self.call("--adjustments", choices, expected=2)
        self.assertFalse(payload["ready_for_approval"])
        self.assertTrue(any(issue["code"] == "caption_anchor_drift" for issue in payload["blockers"]))

    def test_corrupt_media_is_isolated_and_next_good_source_is_checked(self):
        (self.source / "a_corrupt.mp4").write_bytes(b"Authored invalid MP4 fixture, no customer media")
        payload, _ = self.call(expected=2)
        self.assertEqual(payload["counts"]["sources"], 2)
        self.assertEqual(payload["counts"]["blocked"], 1)
        self.assertEqual(payload["counts"]["matches_without_changes"], 1)
        bad = next(row for row in payload["files"] if row["source_relative"] == "a_corrupt.mp4")
        self.assertIn("error", bad["inspection"])
        self.assertTrue(any(issue["code"] == "unreadable" for issue in payload["blockers"]))

    def test_empty_folder_cannot_report_success(self):
        self.media.unlink()
        self.caption.unlink()
        payload, _ = self.call(expected=2)
        self.assertFalse(payload["ready_for_approval"])
        self.assertEqual(payload["counts"]["checks"], 0)

    def test_clipping_acknowledgement_retains_warning_and_never_claims_unchanged_match(self):
        self.media.unlink()
        self.media = self.source / "campaign.mkv"
        shutil.copyfile(self.clipped, self.media)
        payload, _ = self.call(expected=2)
        self.assertFalse(payload["ready_for_approval"])
        self.assertTrue(any(issue["code"] == "clipping_acknowledgement" for issue in payload["blockers"]))
        payload, _ = self.call("--accept-clipped", expected=2)
        self.assertTrue(payload["ready_for_approval"])
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["blockers"], [])
        self.assertTrue(any(issue["code"] == "source_clipping" for issue in payload["warnings"]))
        self.assertTrue(payload["files"][0]["plan"]["audio_encode"])

    def test_invalid_complete_batches_are_rejected_before_any_private_project_or_decoder(self):
        cases = [
            ("duplicate IDs", [self.preset, self.preset], {}, None),
            ("destination limit", [{**self.preset, "id": f"target-{i}"} for i in range(17)], {}, None),
            ("empty preset batch", [], {}, None),
            ("invalid geometry", {**self.preset, "width": 17}, {}, None),
            ("wrong adjustment root", self.preset, [], None),
            ("late invalid choices", self.preset, {self.media.name: {}, "unused.mp4": {"trim_captions": "yes"}}, None),
            ("absolute adjustment name", self.preset, {str(self.media): {}}, None),
            ("duplicate selected preset", None, {}, ["--preset", "reels", "--preset", "reels"]),
        ]
        for label, presets, adjustments, selected in cases:
            with self.subTest(label=label):
                self.audit.unlink(missing_ok=True)
                if presets is not None:
                    self.preset_file.write_text(json.dumps(presets), encoding="utf-8")
                choices = self.choices(adjustments)
                payload, events = self.call(*(selected or []), "--adjustments", choices,
                                            preset_file=presets is not None, expected=2)
                self.assertFalse(payload["ok"])
                self.assertIn("error", payload)
                self.assertEqual(events, [], "Invalid batch created a temporary project or started a decoder")


if __name__ == "__main__":
    unittest.main()
