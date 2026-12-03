"""Real audio tails across source/output rates and final-picture rounding."""
from fractions import Fraction
import hashlib
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures/regression/audio-tail-32k-118frames"


def media(command):
    result = subprocess.run([str(value) for value in command], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=120)
    if result.returncode or result.stderr.strip():
        raise AssertionError((command, result.returncode, result.stderr.decode(errors="replace")))
    return result.stdout


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@unittest.skipUnless(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) >= 3, "Output audio-tail delivery, hours8–12")
class AudioTailDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="magic-encoder-audio-tail-")
        self.base = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)
        self.tools = core.LocalTools()
        self.provenance = json.loads((FIXTURE / "provenance.json").read_text())

    def source(self):
        directory = self.base / "source"
        directory.mkdir()
        for suffix in (".mov", ".srt"):
            shutil.copy2(FIXTURE / ("source" + suffix), directory / ("source" + suffix))
        return directory / "source.mov"

    def preset(self, **overrides):
        return core.Preset.from_dict({**self.provenance["profile"]["presets"][0], **overrides})

    def import_tail(self, session, source, **overrides):
        return session.import_folder(source.parent, [self.preset(**overrides)],
                                     {source.name: self.provenance["adjustments"]})[0]

    def packet_hashes(self, path, stream):
        raw = json.loads(media(["ffprobe", "-v", "error", "-select_streams", stream, "-show_packets",
            "-show_data_hash", "sha256", "-show_entries", "packet=data_hash", "-of", "json", path]))
        return [packet["data_hash"] for packet in raw["packets"]]

    def test_real_32k_30fps_source_exports_48k_25fps_with_frozen_silence_tail(self):
        source = self.source()
        originals = {path: identity(path) for path in (source, source.with_suffix(".srt"))}
        with core.EncoderSession(self.base / "project", self.tools) as session:
            row = self.import_tail(session, source)
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertEqual(Fraction(row["inspection"]["audio"]["timeline_end_exact"]), Fraction(488, 125))
            self.assertEqual(row["plan"]["expected_frame_count"], 99)
            padding = row["plan"]["audio_tail_padding"]
            self.assertEqual(padding["whole_samples_per_channel"], 190080)
            self.assertEqual(padding["additional_samples_per_channel"], 2688)
            self.assertEqual(Fraction(padding["seconds_exact"]), Fraction(7, 125))
            self.assertTrue(any(issue["code"] == "audio_tail_padding" for issue in row["plan"]["issues"]))
            self.assertTrue(any("56.000 ms" in fix for fix in row["plan"]["fixes"]))
            self.assertFalse(row["approved"])
            session.approve(); session.run()
            final = session.jobs()[0]
            self.assertEqual(final["status"], "complete", final.get("error"))
            self.assertEqual(final["plan"]["audio_tail_padding"], padding)
            self.assertTrue(session.verify_delivery()["ok"])
        output = Path(final["output"])
        for probe in dict.fromkeys(("ffprobe", self.tools.tool("ffprobe"))):
            raw = json.loads(media([probe, "-v", "error", "-select_streams", "v:0", "-show_frames",
                "-show_entries", "frame=best_effort_timestamp", "-of", "json", output]))
            self.assertEqual(len(raw["frames"]), 99)
        raw = media(["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-threads", "2", "-i", output,
            "-map", "0:a:0", "-vn", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"])
        self.assertEqual(len(raw) // (4 * 2), 190464)
        self.assertEqual({path: identity(path) for path in originals}, originals)

    def test_compatible_audio_is_stream_copied_when_target_allowance_already_covers_tail(self):
        source = self.source()
        with core.EncoderSession(self.base / "project", self.tools) as session:
            row = self.import_tail(session, source, sample_rate=32000)
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertIsNone(row["plan"]["audio_tail_padding"])
            self.assertFalse(row["plan"]["audio_encode"])
            session.approve(); session.run()
            final = session.jobs()[0]
            self.assertEqual(final["status"], "complete", final.get("error"))
        self.assertEqual(self.packet_hashes(source, "a:0"), self.packet_hashes(final["output"], "a:0"))

    def test_timing_incompatible_otherwise_compatible_aac_is_encoded_for_tail_only(self):
        source = self.source()
        converted = source.with_name("converted.mov")
        media(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-i", source,
            "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-c:a", "aac", "-threads:a", "2",
            "-b:a", "192000", "-ar", "48000", "-ac", "2", converted])
        source.unlink(); converted.rename(source)
        with core.EncoderSession(self.base / "project", self.tools) as session:
            row = self.import_tail(session, source)
            self.assertEqual(row["inspection"]["audio"]["sample_rate"], 48000)
            self.assertGreaterEqual(row["inspection"]["audio"]["bitrate"], 128000)
            self.assertLess(row["inspection"]["audio"]["sample_peak_dbfs"], -6)
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertIsNotNone(row["plan"]["audio_tail_padding"])
            self.assertTrue(row["plan"]["audio_encode"])
            session.approve(); session.run()
            final = session.jobs()[0]
            self.assertEqual(final["status"], "complete", final.get("error"))

    def test_compatible_copy_and_mov_remux_do_not_gain_padding_or_encoding(self):
        for extension in ("mp4", "mov"):
            with self.subTest(extension=extension):
                folder = self.base / extension
                folder.mkdir()
                original = ROOT / "fixtures/campaign/06_unchanged.mp4"
                target = folder / ("compatible." + extension)
                if extension == "mp4":
                    shutil.copy2(original, target)
                else:
                    media(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-i", original,
                        "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", target])
                shutil.copy2(original.with_suffix(".srt"), target.with_suffix(".srt"))
                with core.EncoderSession(self.base / ("project-" + extension), self.tools) as session:
                    row = session.import_folder(folder, [core.Preset()], {target.name: {"captions_reviewed": True}})[0]
                    self.assertEqual(row["plan"]["method"], "copy" if extension == "mp4" else "remux")
                    self.assertIsNone(row["plan"]["audio_tail_padding"])
                    self.assertFalse(row["plan"]["audio_encode"])
                    self.assertFalse(row["plan"]["video_encode"])
                    session.approve(); session.run()
                    final = session.jobs()[0]
                    self.assertEqual(final["status"], "complete", final.get("error"))
                for stream in ("v:0", "a:0"):
                    self.assertEqual(self.packet_hashes(target, stream), self.packet_hashes(final["output"], stream))
                if extension == "mp4":
                    self.assertEqual(identity(target)[0], identity(Path(final["output"]))[0])

    def test_real_internal_gap_and_long_missing_tail_remain_blocked(self):
        for label, audio_filter in (("gap", "aselect='not(between(t,1,1.2))'"), ("short", "atrim=end=3.5")):
            with self.subTest(kind=label):
                folder = self.base / label
                folder.mkdir()
                source = folder / "source.mov"
                media(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-i", FIXTURE / "source.mov",
                    "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", audio_filter,
                    "-c:a", "aac", "-threads:a", "2", "-b:a", "192000", source])
                shutil.copy2(FIXTURE / "source.srt", source.with_suffix(".srt"))
                with core.EncoderSession(self.base / ("project-" + label), self.tools) as session:
                    row = self.import_tail(session, source)
                    self.assertEqual(row["status"], "blocked")
                    self.assertTrue(any(issue["code"] in ("audio_video_coverage", "audio_timestamp_gap") for issue in row["plan"]["issues"]))
                    self.assertIsNone(row["plan"]["audio_tail_padding"])
                    session.approve(); session.run()
                    self.assertEqual(session.jobs()[0]["attempt"], 0)
                    self.assertFalse(Path(row["output"]).exists())

    def test_previous_policy_approval_cannot_silently_gain_a_silence_tail(self):
        source = self.source()
        project = self.base / "project"
        with core.EncoderSession(project, self.tools) as session:
            row = self.import_tail(session, source)
            row["inspection"]["policy_version"] = 6
            row["plan"].pop("audio_tail_padding")
            row["plan"]["fixes"] = [fix for fix in row["plan"]["fixes"] if "silence" not in fix]
            row["plan"]["issues"] = [issue for issue in row["plan"]["issues"] if issue["code"] != "audio_tail_padding"]
            row.update(approved=True, approval_fingerprint=session._approval_fingerprint(row))
            session._save(row)
        with core.EncoderSession(project, self.tools) as session:
            row = session.jobs()[0]
            self.assertEqual(row["status"], "blocked")
            self.assertTrue(row["needs_reinspection"])
            self.assertFalse(row["approved"])
            self.assertNotIn("audio_tail_padding", row["plan"])
            self.assertEqual(session.approve(), 0)
            session.run()
            self.assertEqual(session.jobs()[0]["attempt"], 0)

    def test_malformed_or_excessive_approved_tail_goal_never_starts_an_encoder(self):
        source = self.source()
        calls = []
        actual_popen = self.tools.popen

        def observe_real_tool(name, arguments, **kwargs):
            if "-progress" in arguments:
                calls.append([name, *arguments])
            return actual_popen(name, arguments, **kwargs)

        self.tools.popen = observe_real_tool
        for index, mutation in enumerate(("not_dict", "enormous", "endpoint", "sample_rate", "missing_field", "bool_goal")):
            with self.subTest(mutation=mutation), core.EncoderSession(self.base / ("bad-goal-" + str(index)), self.tools) as session:
                row = self.import_tail(session, source)
                session.approve()
                row = session.jobs()[0]
                padding = copy.deepcopy(row["plan"]["audio_tail_padding"])
                if mutation == "not_dict":
                    padding = []
                elif mutation == "enormous":
                    padding["whole_samples_per_channel"] = 2 ** 63
                elif mutation == "endpoint":
                    padding["target_end_seconds"] = "1000000000"
                elif mutation == "sample_rate":
                    padding["sample_rate"] = 96000
                elif mutation == "missing_field":
                    padding.pop("seconds_exact")
                else:
                    padding["whole_samples_per_channel"] = True
                row["plan"]["audio_tail_padding"] = padding
                # Model a self-consistent corrupted frozen record: ordinary
                # approval fingerprint rejection alone cannot prove this guard.
                row["approval_fingerprint"] = session._approval_fingerprint(row)
                session._save(row)
                calls.clear()
                session.run()
                final = session.jobs()[0]
                self.assertEqual(final["status"], "failed")
                self.assertIn("silence-tail plan is invalid", final["error"])
                self.assertEqual(calls, [], "An invalid/unbounded silence goal reached actual FFmpeg")
                self.assertFalse(Path(final["output"]).exists())


if __name__ == "__main__":
    unittest.main()
