"""Real AAC overshoot, checked correction and delivery preservation.

Fixtures are locally authored synthetic pictures and tones, CC0-1.0. A clipped
880 Hz, 44.1 kHz PCM source reproduces stress seed 202612022475 without retaining
its unrelated video/caption cases. Every observation wrapper forwards to the
real encoder/checker. Independent FFmpeg 6 and the bundled FFmpeg 8 decode all
delivered audio samples; packet hashes prove the corrected video is unchanged.
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def command(arguments):
    result = subprocess.run([str(a) for a in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Real media command failed ({result.returncode}): {arguments!r}\n"
                             + result.stderr.decode(errors="replace"))
    return result.stdout


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def independent_peak(path, ffmpeg):
    raw = command([ffmpeg, "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                   "-i", path, "-map", "0:a:0", "-vn", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"])
    samples = array.array("f")
    samples.frombytes(raw)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples or not all(math.isfinite(value) for value in samples):
        raise AssertionError("Full independent PCM decode is empty or non-finite")
    peak = max(abs(value) for value in samples)
    return {"sample_count": len(samples), "sample_peak_dbfs": 20 * math.log10(peak) if peak else None}


def video_packets(path):
    probe = json.loads(command(["ffprobe", "-v", "error", "-threads", "2", "-select_streams", "v:0",
                               "-show_packets", "-show_data_hash", "sha256", "-show_entries",
                               "packet=data_hash,size", "-of", "json", path]))
    packets = probe["packets"]
    if not packets or any("data_hash" not in packet for packet in packets):
        raise AssertionError("Independent probe did not hash every encoded video packet")
    return [(packet["size"], packet["data_hash"]) for packet in packets]


def authored_fixture(path, clipped):
    duration = "3.0166666667"
    tone = (f"aevalsrc='clip(1.8*sin(2*PI*880*t),-1,1)':s=44100:d={duration}"
            if clipped else f"aevalsrc=0.15*sin(2*PI*440*t):s=44100:d={duration}")
    command(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
             "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=60:d={duration}",
             "-f", "lavfi", "-i", tone, "-map", "0:v:0", "-map", "1:a:0",
             "-vf", "setsar=4/3", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
             "-threads:v", "2", "-pix_fmt", "yuv420p", "-frames:v", "181", "-fps_mode", "cfr",
             "-c:a", "pcm_s16le", "-threads:a", "2", "-ar", "44100", "-ac", "2",
             "-af", "volume=1.15,pan=stereo|c0=c0|c1=c0" if clipped else "pan=stereo|c0=c0|c1=c0",
             "-t", duration, "-map_metadata", "-1", path])
    path.with_suffix(".srt").write_text(
        "1\n00:00:00,250 --> 00:00:02,750\nOriginal authored AAC overshoot regression\n", encoding="utf-8")


@unittest.skipUnless(PHASE >= 2, "Measured AAC peak correction and cancel/retry, hours 4–8")
class AudioPeakCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent FFmpeg/ffprobe are required for real media regressions")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-aac-peak-")
        cls.base = Path(cls.workspace.name)
        cls.sources = {}
        for name, clipped in (("quiet_control", False), ("clipped_880hz", True)):
            folder = cls.base / name
            folder.mkdir()
            path = folder / (name + ".mkv")
            authored_fixture(path, clipped)
            cls.sources[name] = path
        cls.tools = core.LocalTools()

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def preset(self, name, **overrides):
        return core.Preset(id=name, name="Checked AAC peak delivery", width=180, height=320, fps=30,
                           duration_seconds=None, min_duration=2.5, max_duration=4,
                           fit="crop", sample_rate=48000, channels=2, max_peak_dbfs=-1,
                           **overrides)

    def write_observations(self, data):
        destination = os.environ.get("MAGIC_ENCODER_PEAK_EVIDENCE_DIR")
        if destination:
            path = Path(destination)
            path.mkdir(parents=True, exist_ok=True)
            (path / (self._testMethodName + ".json")).write_text(
                json.dumps(data, indent=2, default=str, allow_nan=False) + "\n", encoding="utf-8")

    def completed_control(self, session):
        source = self.sources["quiet_control"]
        row = session.import_folder(source.parent, [self.preset("quiet-control")])[0]
        self.assertTrue(row["plan"]["ready"], row["plan"])
        session.approve(row["id"])
        session.run()
        completed = next(job for job in session.jobs() if job["id"] == row["id"])
        self.assertEqual(completed["status"], "complete", completed.get("error"))
        return {path: identity(path) for path in Path(completed["output"]).parent.iterdir() if path.is_file()}

    def import_clipped(self, session, preset):
        source = self.sources["clipped_880hz"]
        row = session.import_folder(source.parent, [preset], {source.name: {"accept_clipped": True}})[0]
        self.assertTrue(row["plan"]["ready"], row["plan"])
        self.assertTrue(row["plan"]["video_encode"], "Fixture must encode video before any audio correction")
        self.assertTrue(row["plan"]["audio_encode"])
        self.assertTrue(any(issue["code"] == "source_clipping" for issue in row["plan"]["issues"]))
        session.approve(row["id"])
        return row

    def test_real_aac_overshoot_is_corrected_without_reencoding_video_or_changing_prior_delivery(self):
        originals = {path: identity(path) for source in self.sources.values()
                     for path in (source, source.with_suffix(".srt"))}
        checks, encodes, encoder_commands = [], [], []
        with core.EncoderSession(self.base / "project-correction") as session:
            old_files = self.completed_control(session)
            row = self.import_clipped(session, self.preset("peak-corrected"))
            real_check, real_encode = session._check_output, session._encode

            def observe_check(output, job, **kwargs):
                result = real_check(output, job, **kwargs)
                checks.append({"ok": result["ok"], "failures": result["failures"],
                               "sample_peak_dbfs": result["observed"]["audio"]["sample_peak_dbfs"],
                               "video_packets": video_packets(output)})
                return result

            def observe_encode(job, output, cancel, callback, *args, **kwargs):
                encodes.append({key: str(value) if isinstance(value, Path) else value
                                for key, value in kwargs.items() if key != "video_inspection"})
                return real_encode(job, output, cancel, callback, *args, **kwargs)

            real_popen = core.subprocess.Popen

            def observe_popen(arguments, *args, **kwargs):
                if isinstance(arguments, (list, tuple)) and "-progress" in arguments:
                    encoder_commands.append([str(argument) for argument in arguments])
                return real_popen(arguments, *args, **kwargs)

            with patch.object(session, "_check_output", observe_check), patch.object(session, "_encode", observe_encode), \
                    patch.object(core.subprocess, "Popen", observe_popen):
                session.run()
            completed = next(job for job in session.jobs() if job["id"] == row["id"])
            observations = {"status": completed["status"], "error": completed.get("error"),
                            "checks": checks, "encodes": encodes, "encoder_commands": encoder_commands,
                            "tools": self.tools.versions(),
                            "verification": completed.get("verification")}
            self.write_observations(observations)
            self.assertGreaterEqual(len(checks), 2, "A real initial AAC overshoot must trigger a checked correction: "
                                    + str(completed.get("error")))
            self.assertGreater(checks[0]["sample_peak_dbfs"], -.9)
            self.assertTrue(checks[0]["failures"])
            self.assertTrue(all("Decoded audio peak" in failure for failure in checks[0]["failures"]))
            self.assertEqual(completed["status"], "complete", completed.get("error"))
            self.assertTrue(checks[-1]["ok"])
            self.assertEqual(len(encodes), len(checks))
            self.assertEqual(len(encoder_commands), len(encodes))
            self.assertTrue(encodes[1].get("video_source"), "Correction must reuse the already encoded picture")
            for arguments in encoder_commands[1:]:
                inputs = [arguments[index + 1] for index, argument in enumerate(arguments) if argument == "-i"]
                maps = [arguments[index + 1] for index, argument in enumerate(arguments) if argument == "-map"]
                self.assertEqual(inputs[0], row["source_path"], "Correction encoded prior lossy AAC instead of original audio")
                self.assertEqual(len(inputs), 2)
                self.assertIn("1:v:0", maps)
                self.assertIn("0:" + str(row["inspection"]["audio"]["index"]), maps)
                self.assertEqual(arguments[arguments.index("-c:v") + 1], "copy")
            for observed in checks[1:]:
                self.assertEqual(observed["video_packets"], checks[0]["video_packets"],
                                 "Audio correction changed encoded video packets")
            metadata = completed["verification"]["audio_peak_correction"]
            self.assertGreater(metadata["additional_reduction_db"], 0)
            self.assertLessEqual(metadata["additional_reduction_db"], 12)
            self.assertLess(metadata["applied_gain_db"], metadata["initial_gain_db"])
            self.assertTrue(metadata["video_stream_copied"])
            self.assertEqual(len(metadata["attempts"]), len(checks))
            self.assertLessEqual(len(checks) - 1, 3)
            self.assertEqual(row["plan"]["audio_max_extra_attenuation_db"], 12)
            self.assertEqual(row["plan"]["audio_max_peak_corrections"], 3)
            self.assertTrue(any("12" in fix and "dB" in fix for fix in row["plan"]["fixes"]),
                            "The extra attenuation budget was absent from the approved fix preview")
            peaks = {label: independent_peak(Path(completed["output"]), ffmpeg)
                     for label, ffmpeg in (("system", shutil.which("ffmpeg")), ("candidate", self.tools.tool("ffmpeg")))}
            observations["independent_decodes"] = peaks
            self.write_observations(observations)
            for decoded in peaks.values():
                self.assertGreater(decoded["sample_count"], 280000)
                self.assertLessEqual(decoded["sample_peak_dbfs"], -.9)
            for path, before in {**originals, **old_files}.items():
                self.assertEqual(identity(path), before, "An original or earlier successful delivery changed")
            self.assertFalse(any(session.staging_dir.iterdir()))
            self.assertTrue(session.verify_delivery()["ok"])
            rechecked = next(job for job in session.jobs() if job["id"] == row["id"])
            self.assertEqual(rechecked["verification"]["audio_peak_correction"], metadata,
                             "Fresh verification discarded the committed attenuation history")
            entry = next(entry for entry in session.manifest()["entries"] if entry["job_id"] == row["id"])
            self.assertEqual(entry["verification"]["audio_peak_correction"], metadata)

    def test_cancel_during_real_correction_commits_nothing_and_retry_preserves_prior_success(self):
        source = self.sources["clipped_880hz"]
        originals = {path: identity(path) for path in (source, source.with_suffix(".srt"))}
        encodes, peaks, events = [], [], []
        with core.EncoderSession(self.base / "project-cancel-correction") as session:
            old_files = self.completed_control(session)
            row = self.import_clipped(session, self.preset("peak-cancel"))
            real_encode, real_check = session._encode, session._check_output
            state = {"correction_active": False, "cancelled_after_real_progress": False}

            def observe_encode(job, output, cancel, callback, *args, **kwargs):
                encodes.append({"video_source": str(kwargs.get("video_source")) if kwargs.get("video_source") else None})
                state["correction_active"] = len(encodes) >= 2
                return real_encode(job, output, cancel, callback, *args, **kwargs)

            def observe_check(output, job, **kwargs):
                result = real_check(output, job, **kwargs)
                peaks.append(result["observed"]["audio"]["sample_peak_dbfs"])
                return result

            def progress(event):
                events.append(dict(event))
                if (state["correction_active"]
                        and event["message"] == "Adjusting audio level; preserving encoded video"):
                    state["cancelled_after_real_progress"] = True
                    session.cancel(row["id"])

            with patch.object(session, "_encode", observe_encode), patch.object(session, "_check_output", observe_check):
                session.run(progress)
            cancelled = next(job for job in session.jobs() if job["id"] == row["id"])
            self.write_observations({"status": cancelled["status"], "error": cancelled.get("error"),
                                     "encodes": encodes, "measured_peaks": peaks, "events": events, **state})
            self.assertTrue(state["cancelled_after_real_progress"], "No real corrective encode reached cancellation")
            self.assertEqual(cancelled["status"], "cancelled", cancelled.get("error"))
            self.assertFalse(Path(cancelled["output"]).parent.exists(), "Cancelled correction was committed")
            self.assertFalse(any(session.staging_dir.iterdir()), "Cancelled correction left an attempt behind")
            for path, before in {**originals, **old_files}.items():
                self.assertEqual(identity(path), before)
            session.retry(row["id"])
            session.run()
            completed = next(job for job in session.jobs() if job["id"] == row["id"])
            self.assertEqual(completed["status"], "complete", completed.get("error"))
            self.assertLessEqual(independent_peak(Path(completed["output"]), shutil.which("ffmpeg"))["sample_peak_dbfs"], -.9)
            for path, before in {**originals, **old_files}.items():
                self.assertEqual(identity(path), before)
            self.assertTrue(session.verify_delivery()["ok"])

    def test_real_non_peak_postflight_failure_is_never_bypassed_by_peak_correction(self):
        checks, encodes = [], []
        source = self.sources["clipped_880hz"]
        before = identity(source)
        with core.EncoderSession(self.base / "project-other-failure") as session:
            row = self.import_clipped(session, self.preset("peak-and-size-failure", max_bytes=100))
            real_check, real_encode = session._check_output, session._encode

            def observe_check(output, job, **kwargs):
                result = real_check(output, job, **kwargs)
                checks.append({"failures": result["failures"], "peak": result["observed"]["audio"]["sample_peak_dbfs"]})
                return result

            def observe_encode(*args, **kwargs):
                encodes.append(True)
                return real_encode(*args, **kwargs)

            with patch.object(session, "_check_output", observe_check), patch.object(session, "_encode", observe_encode):
                session.run()
            failed = next(job for job in session.jobs() if job["id"] == row["id"])
            self.write_observations({"status": failed["status"], "error": failed.get("error"), "checks": checks,
                                     "encoder_invocations": len(encodes)})
            self.assertEqual(len(checks), 1)
            self.assertGreater(checks[0]["peak"], -.9)
            self.assertTrue(any("audio peak" in item for item in checks[0]["failures"]))
            self.assertTrue(any("file size" in item for item in checks[0]["failures"]))
            self.assertEqual(len(encodes), 1, "Correction masked a real unrelated delivery failure")
            self.assertEqual(failed["status"], "failed")
            self.assertFalse(Path(failed["output"]).parent.exists())
            self.assertFalse(any(session.staging_dir.iterdir()))
            self.assertEqual(identity(source), before)


if __name__ == "__main__":
    unittest.main()
