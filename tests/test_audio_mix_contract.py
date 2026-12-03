"""Channel conversion must preserve a bounded, documented audio mix.

All fixtures are authored synthetic tones and pictures, generated locally.
Independent system FFmpeg decodes every delivered PCM sample. These tests
exercise the output contract and prior successful delivery preservation.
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

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def media_command(arguments):
    result = subprocess.run([str(a) for a in arguments], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=60)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Media command failed ({result.returncode}): {arguments!r}\n"
                             + result.stderr.decode(errors="replace"))
    return result.stdout


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def independent_pcm(path):
    probe = json.loads(media_command(["ffprobe", "-v", "error", "-select_streams", "a:0",
                                     "-show_entries", "stream=channels,sample_rate", "-of", "json", path]))
    stream = probe["streams"][0]
    data = media_command(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                          "-i", path, "-map", "0:a:0", "-vn", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"])
    samples = array.array("f")
    samples.frombytes(data)
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples or not all(math.isfinite(value) for value in samples):
        raise AssertionError("Decoded audio is empty or non-finite")
    peak = max(abs(value) for value in samples)
    return {"samples": samples, "channels": int(stream["channels"]), "rate": int(stream["sample_rate"]),
            "peak_dbfs": 20 * math.log10(peak) if peak else None}


@unittest.skipUnless(PHASE >= 2, "Channel-mix preflight and reviewed fixes, hours 4–8")
class AudioMixContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg and ffprobe are required")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-audio-mix-")
        cls.base = Path(cls.workspace.name)
        cls.sources = {}
        definitions = {
            "correlated_clipped": (2, 32000, "stereo", "1.0*sin(2*PI*330*t)|1.0*sin(2*PI*330*t)", "aac"),
            "mono": (1, 32000, "mono", "0.4*sin(2*PI*523*t)", "pcm_f32le"),
            "near_ceiling": (2, 32000, "stereo", "0.7*sin(2*PI*330*t)|0.7*sin(2*PI*330*t)", "pcm_f32le"),
        }
        layouts = {3: "3.0", 4: "quad", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}
        for channels, layout in layouts.items():
            definitions[f"multichannel_{channels}"] = (
                channels, 48000, layout,
                "|".join(f"0.1*sin(2*PI*{220 + channel * 70}*t)" for channel in range(channels)), "pcm_f32le")
        for name, (channels, rate, layout, expression, codec) in definitions.items():
            folder = cls.base / name
            folder.mkdir()
            destination = folder / (name + (".mp4" if codec == "aac" else ".mkv"))
            args = ["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                    "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=30:d=4",
                    "-f", "lavfi", "-i", f"aevalsrc={expression}:s={rate}:d=4:c={layout}",
                    "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                    "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", codec, "-threads:a", "2"]
            if codec == "aac":
                args += ["-b:a", "192000"]
            args += [destination]
            media_command(args)
            destination.with_suffix(".srt").write_text(
                "1\n00:00:00,500 --> 00:00:03,500\nOriginal synthetic audio-mix fixture\n")
            cls.sources[name] = destination

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def preset(self, name, channels=1, rate=44100, ceiling=-3):
        return core.Preset(id=name, name="Bounded audio mix", width=160, height=90, fps=30,
                           min_duration=3, max_duration=5, duration_seconds=4,
                           channels=channels, sample_rate=rate, max_peak_dbfs=ceiling)

    def test_correlated_stereo_downmix_meets_peak_and_keeps_prior_success_and_originals(self):
        source = self.sources["correlated_clipped"]
        originals = {path: fingerprint(path) for path in (source, source.with_suffix(".srt"))}
        source_pcm = independent_pcm(source)
        self.assertGreater(source_pcm["peak_dbfs"], 0, "Fixture does not exercise acknowledged source clipping")
        project = self.base / "project-stereo-mono"
        with core.EncoderSession(project) as session:
            first = session.import_folder(source.parent, [self.preset("stereo-control", channels=2, rate=32000, ceiling=-6)],
                                          {source.name: {"accept_clipped": True}})[0]
            session.approve(first["id"])
            session.run()
            completed = session.jobs()[0]
            self.assertEqual(completed["status"], "complete", completed.get("error"))
            old_files = {path: fingerprint(path) for path in Path(completed["output"]).parent.iterdir() if path.is_file()}
            second = session.import_folder(source.parent, [self.preset("mono-resample")],
                                           {source.name: {"accept_clipped": True}})[0]
            self.assertTrue(second["plan"]["ready"], second["plan"])
            self.assertTrue(any(issue["code"] == "source_clipping" for issue in second["plan"]["issues"]))
            session.approve(second["id"])
            session.run()
            for path, before in {**originals, **old_files}.items():
                self.assertEqual(fingerprint(path), before, "Source or prior completed delivery changed")
            job = next(job for job in session.jobs() if job["id"] == second["id"])
            self.assertEqual(job["status"], "complete", job.get("error"))
            actual = independent_pcm(Path(job["output"]))
            self.assertEqual((actual["channels"], actual["rate"]), (1, 44100))
            self.assertLessEqual(actual["peak_dbfs"], -2.9, "Implicit channel mixing raised the delivered peak")
            self.assertTrue(job["verification"]["ok"])

    def test_near_ceiling_correlated_pcm_downmix_does_not_add_power(self):
        source = self.sources["near_ceiling"]
        before = fingerprint(source)
        original_peak = independent_pcm(source)["peak_dbfs"]
        self.assertLess(original_peak, -3)
        self.assertGreater(original_peak, -3.2)
        with core.EncoderSession(self.base / "project-near-ceiling") as session:
            row = session.import_folder(source.parent, [self.preset("near-ceiling")])[0]
            self.assertTrue(row["plan"]["ready"], row["plan"])
            session.approve()
            session.run()
            job = session.jobs()[0]
            self.assertEqual(fingerprint(source), before)
            self.assertEqual(job["status"], "complete", job.get("error"))
            self.assertLessEqual(independent_pcm(Path(job["output"]))["peak_dbfs"], -2.9)

    def test_mono_upmix_retains_equal_channel_content(self):
        source = self.sources["mono"]
        before = fingerprint(source)
        original_peak = independent_pcm(source)["peak_dbfs"]
        with core.EncoderSession(self.base / "project-mono-stereo") as session:
            row = session.import_folder(source.parent, [self.preset("stereo", channels=2)])[0]
            self.assertTrue(row["plan"]["ready"], row["plan"])
            session.approve()
            session.run()
            job = session.jobs()[0]
            self.assertEqual(job["status"], "complete", job.get("error"))
            actual = independent_pcm(Path(job["output"]))
            self.assertEqual((actual["channels"], actual["rate"]), (2, 44100))
            left = actual["samples"][::2]
            right = actual["samples"][1::2]
            self.assertGreater(len(left), 170000)
            self.assertAlmostEqual(max(abs(v) for v in left), max(abs(v) for v in right), delta=.0001)
            self.assertLess(max(abs(a - b) for a, b in zip(left, right)), .0001)
            self.assertLessEqual(actual["peak_dbfs"], -2.9)
            self.assertAlmostEqual(actual["peak_dbfs"], original_peak, delta=.5,
                                   msg="Mono duplication silently changed the per-channel level")
            self.assertEqual(fingerprint(source), before)

    def test_three_to_eight_channel_sources_are_inspected_but_blocked_before_downmix(self):
        for channels in range(3, 9):
            with self.subTest(source_channels=channels):
                source = self.sources[f"multichannel_{channels}"]
                before = fingerprint(source)
                with core.EncoderSession(self.base / f"project-multi-{channels}") as session:
                    row = session.import_folder(source.parent, [self.preset(f"multi-{channels}")])[0]
                    self.assertEqual(row["inspection"]["audio"]["channels"], channels)
                    self.assertFalse(row["plan"]["ready"], "Unreviewed multichannel content was implicitly mixed")
                    self.assertTrue(any(issue["severity"] == "blocker" and "channel" in issue["message"].lower()
                                        for issue in row["plan"]["issues"]), row["plan"])
                    self.assertEqual(session.approve(), 0)
                    session.run()
                    self.assertEqual(session.jobs()[0]["status"], "blocked")
                    self.assertFalse(any(session.delivery_dir.rglob("*.mp4")))
                    self.assertEqual(fingerprint(source), before)


if __name__ == "__main__":
    unittest.main()
