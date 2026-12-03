"""Declared AAC pre-zero priming has an explicit approved presentation window."""
import array
import copy
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures/regression/negative-aac-priming-32k"


def media(command):
    result = subprocess.run([str(v) for v in command], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    if result.returncode or result.stderr.strip():
        raise AssertionError((command, result.returncode, result.stderr.decode(errors="replace")))
    return result.stdout


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@unittest.skipUnless(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) >= 3,
                     "Declared AAC presentation window, hours8–12")
class AACPrimingWindowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="magic-encoder-aac-priming-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.tools = core.LocalTools()
        self.provenance = json.loads((FIXTURE / "provenance.json").read_text())
        self.preset = core.Preset.from_dict(self.provenance["preset"])

    def source(self):
        folder = self.base / "source"
        folder.mkdir()
        for ext in (".mkv", ".srt"):
            shutil.copy2(FIXTURE / ("source" + ext), folder / ("source" + ext))
        return folder / "source.mkv"

    def imported(self, session, source):
        return session.import_folder(source.parent, [self.preset], {source.name: self.provenance["adjustments"]})[0]

    def test_real_declared_priming_uses_ordinary_approval_and_strict_export(self):
        source = self.source()
        before = {p:identity(p) for p in (source, source.with_suffix(".srt"))}
        with core.EncoderSession(self.base / "project", self.tools) as session:
            row = self.imported(session, source)
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertFalse(row["approved"])
            self.assertEqual(row["inspection"]["audio"]["initial_padding_samples"], 1024)
            self.assertEqual(Fraction(row["inspection"]["audio"]["decoded_duration_exact"]), Fraction(732, 125))
            window = row["plan"]["audio_priming_window"]
            self.assertEqual(Fraction(window["leading_priming_seconds"]), Fraction(4, 125))
            self.assertEqual(Fraction(window["delivery_decoded_duration_seconds"]), Fraction(728, 125))
            self.assertTrue(any(i["code"] == "aac_priming_window" for i in row["plan"]["issues"]))
            self.assertTrue(any("32.000 ms before zero" in fix for fix in row["plan"]["fixes"]))
            self.assertIsNone(row["plan"]["audio_tail_padding"])
            self.assertEqual(session.approve(), 1)
            session.run()
            final, = session.jobs()
            self.assertEqual(final["status"], "complete", final.get("error"))
            self.assertEqual(final["plan"]["audio_priming_window"], window)
            self.assertTrue(final["verification"]["ok"])
            self.assertTrue(session.verify_delivery()["ok"])
            self.assertTrue(session.package_zip().is_file())
        self.assertEqual({p:identity(p) for p in before}, before)

    def test_unapproved_or_changed_required_window_never_starts_an_encoder(self):
        source = self.source()
        calls = []
        actual = self.tools.popen
        def observe(name, arguments, **kwargs):
            if "-progress" in arguments:
                calls.append([name, *arguments])
            return actual(name, arguments, **kwargs)
        self.tools.popen = observe
        for variant in ("omitted", "null", "not_dict", "changed_prefix", "changed_header"):
            with self.subTest(variant=variant), core.EncoderSession(self.base / variant, self.tools) as session:
                row = self.imported(session, source)
                session.approve()
                row = session.jobs()[0]
                if variant == "omitted":
                    row["plan"].pop("audio_priming_window")
                elif variant == "null":
                    row["plan"]["audio_priming_window"] = None
                elif variant == "not_dict":
                    row["plan"]["audio_priming_window"] = []
                elif variant == "changed_prefix":
                    row["plan"]["audio_priming_window"]["leading_priming_seconds"] = "1"
                else:
                    row["plan"]["audio_priming_window"]["declared_initial_padding_samples"] = 2048
                # A self-consistent altered record tests the guard separately
                # from the ordinary approval fingerprint protection.
                row["approval_fingerprint"] = session._approval_fingerprint(row)
                session._save(row); calls.clear(); session.run()
                final, = session.jobs()
                self.assertEqual(final["status"], "failed")
                self.assertIn("AAC priming presentation window", final["error"])
                self.assertEqual(calls, [])
                self.assertFalse(Path(final["output"]).exists())

    def test_actual_undeclared_negative_content_and_shifted_or_long_audio_remain_blocked(self):
        for label in ("undeclared", "negative_shift", "positive_shift", "internal_gap", "long_tail"):
            with self.subTest(label=label):
                folder = self.base / label
                folder.mkdir()
                source = folder / "source.mkv"
                original = FIXTURE / "source.mkv"
                if label == "undeclared":
                    command = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-copyts", "-i", original,
                        "-f", "lavfi", "-i", "sine=frequency=550:sample_rate=32000:duration=5.856",
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", "asetpts=PTS-0.032/TB",
                        "-c:a", "pcm_s16le", "-ac", "2", "-avoid_negative_ts", "disabled", source]
                elif label in ("negative_shift", "positive_shift"):
                    offset = "-0.2" if label == "negative_shift" else "0.2"
                    command = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-copyts", "-i", original,
                        "-itsoffset", offset, "-i", original, "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                        "-avoid_negative_ts", "disabled", source]
                else:
                    audio_filter = "aselect='not(between(t,1,1.2))'" if label == "internal_gap" else "apad=pad_len=12800"
                    command = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-copyts", "-i", original,
                        "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", audio_filter,
                        "-c:a", "aac", "-threads:a", "2", "-b:a", "192000", "-avoid_negative_ts", "disabled", source]
                media(command)
                shutil.copy2(FIXTURE / "source.srt", source.with_suffix(".srt"))
                with core.EncoderSession(self.base / (label + "-project"), self.tools) as session:
                    row = self.imported(session, source)
                    self.assertEqual(row["status"], "blocked", row["plan"])
                    self.assertIsNone(row["plan"]["audio_priming_window"])
                    self.assertTrue(any(i["code"] in ("audio_delivery_coverage", "audio_video_start", "audio_delivery_start",
                        "audio_video_coverage", "audio_timestamp_gap", "audio_delivery_gap") for i in row["plan"]["issues"]))
                    session.approve(); session.run()
                    self.assertEqual(session.jobs()[0]["attempt"], 0)

    def generated(self, name, *, frames=120, seconds=4, marker=False):
        folder = self.base / name
        folder.mkdir()
        source = folder / "source.mkv"
        expression = ("aevalsrc='if(between(t,1,1.2),0.5,0.01)*sin(2*PI*550*t)':s=32000:d=" + str(seconds)
                      if marker else "sine=frequency=550:sample_rate=32000:duration=" + str(seconds))
        media(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
            "-f", "lavfi", "-i", "color=c=blue:s=16x16:r=30", "-f", "lavfi", "-i", expression,
            "-map", "0:v:0", "-map", "1:a:0", "-frames:v", frames, "-c:v", "libx264", "-preset", "ultrafast",
            "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-threads:a", "2", "-b:a", "192000", source])
        return source

    def test_declared_priming_and_approved_tail_share_raw_sample_goal(self):
        source = self.generated("tail", frames=119, seconds=3.9)
        preset = core.Preset(id="tail", width=16, height=16, fps=24, duration_seconds=None,
            min_duration=0, max_duration=10, sample_rate=44100, channels=1, require_captions=False)
        with core.EncoderSession(self.base / "tail-project", self.tools) as session:
            row, = session.import_folder(source.parent, [preset])
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertIsNotNone(row["plan"]["audio_priming_window"])
            padding = row["plan"]["audio_tail_padding"]
            self.assertIsNotNone(padding)
            raw_start = Fraction(row["inspection"]["audio"]["timestamps_start_exact"])
            self.assertEqual(padding["whole_samples_per_channel"], core._ceil_fraction((4 - raw_start) * 44100))
            session.approve(); session.run()
            final, = session.jobs()
            self.assertEqual(final["status"], "complete", final.get("error"))
            self.assertEqual(final["verification"]["observed"]["video"]["frame_count"], 96)

    def test_actual_amplitude_marker_keeps_positive_timeline_position(self):
        source = self.generated("marker", marker=True)
        preset = core.Preset(id="marker", width=16, height=16, duration_seconds=None,
            min_duration=0, max_duration=10, sample_rate=44100, channels=1, require_captions=False)
        with core.EncoderSession(self.base / "marker-project", self.tools) as session:
            row, = session.import_folder(source.parent, [preset])
            self.assertTrue(row["plan"]["ready"], row["plan"])
            self.assertIsNotNone(row["plan"]["audio_priming_window"])
            session.approve(); session.run()
            final, = session.jobs()
            self.assertEqual(final["status"], "complete", final.get("error"))
        def centroid(path, rate, origin):
            raw = media(["ffmpeg", "-v", "error", "-nostdin", "-copyts", "-threads", "2", "-i", path,
                "-map", "0:a:0", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"])
            values = array.array("f"); values.frombytes(raw)
            weighted = energy = 0.0
            for index, sample in enumerate(values):
                time = origin + index / rate
                if 0.5 <= time <= 1.7:
                    weight = max(0, sample * sample - 0.001)
                    weighted += time * weight; energy += weight
            return weighted / energy
        source_center = centroid(source, 32000, -.032)
        output_center = centroid(final["output"], 44100, 0)
        self.assertAlmostEqual(source_center, 1.1, delta=.005)
        self.assertAlmostEqual(output_center, source_center, delta=.005)


if __name__ == "__main__":
    unittest.main()
