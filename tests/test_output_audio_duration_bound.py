"""An approved final-picture hold shares its bounded audio inspection budget."""
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from magic_encoder import core


def media(command):
    result = subprocess.run([str(value) for value in command], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=180)
    if result.returncode or result.stderr.strip():
        raise AssertionError((command, result.returncode, result.stderr.decode(errors="replace")))
    return result.stdout


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


@unittest.skipUnless(int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3")) >= 3,
                     "Approved output audio duration, hours8–12")
class OutputAudioDurationBoundTests(unittest.TestCase):
    def test_real_600s_fractional_hold_checks_audio_without_expanding_source_scope(self):
        with tempfile.TemporaryDirectory(prefix="magic-encoder-output-audio-bound-") as temporary:
            base = Path(temporary)
            folder = base / "source"
            folder.mkdir()
            source = folder / "original-synthetic.mp4"
            # Original rights-cleared blue frames/silence. Only600 small video
            # pictures; AAC is deliberately short within one target-frame source
            # allowance, so the approved output needs a real silence-tail filter.
            media(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
                "-f", "lavfi", "-i", "color=c=blue:s=16x16:r=1:d=600",
                "-f", "lavfi", "-i", "anullsrc=r=32000:cl=mono:d=599.5",
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
                "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-threads:a", "2",
                "-b:a", "192000", source])
            original = identity(source)
            tools = core.LocalTools()
            preset = core.Preset(id="longtail", name="Fractional final-picture hold", width=16, height=16,
                fps=1.1001, duration_seconds=None, min_duration=0, max_duration=600,
                sample_rate=32000, channels=1, require_captions=False)
            with core.EncoderSession(base / "project", tools) as session:
                row, = session.import_folder(folder, [preset])
                self.assertTrue(row["plan"]["ready"], row["plan"])
                self.assertEqual(Fraction(row["inspection"]["video"]["decoded_duration_exact"]), 600)
                self.assertEqual(row["plan"]["expected_frame_count"], 661)
                endpoint = Fraction(6610000, 11001)
                self.assertEqual(Fraction(row["plan"]["expected_video_end_seconds"]), endpoint)
                self.assertGreater(endpoint, Fraction(600) + Fraction(2048, 32000))
                self.assertEqual(row["plan"]["audio_tail_padding"]["whole_samples_per_channel"], 19227343)
                session.approve(); session.run()
                final, = session.jobs()
                self.assertEqual(final["status"], "complete", final.get("error"))
                checked = final["verification"]
                self.assertTrue(checked["ok"], checked["failures"])
                self.assertTrue(checked["full_decode"]["ok"])
                self.assertEqual(checked["observed"]["video"]["frame_count"], 661)
                self.assertLessEqual(abs(Fraction(checked["observed"]["video"]["timeline_end_exact"]) - endpoint), Fraction(1, 500))
                self.assertGreater(checked["observed"]["audio"]["decoded_pcm_duration"], 600.8)
                output = Path(final["output"])
                output_before = identity(output)

                raw = json.loads(media(["ffprobe", "-v", "error", "-show_frames", "-select_streams", "v:0",
                    "-show_entries", "frame=best_effort_timestamp", "-of", "json", output]))
                self.assertEqual(len(raw["frames"]), 661)
                # Public source inspection remains capped even for a file that
                # this exact approved output contract successfully checked.
                with self.assertRaisesRegex(core.EncoderError, "600"):
                    core.inspect_media(output, tools)
                # Exercise the streaming source budget independently of the
                # earlier container/video metadata rejection above.
                with self.assertRaisesRegex(core.EncoderError, "sample budget"):
                    core._inspect_audio(output, tools, 600, 32000, 1)
                with self.assertRaisesRegex(core.EncoderError, "terminal-frame allowance"):
                    core.inspect_media(output, tools, _output_frame_allowance=1.003)
                with self.assertRaisesRegex(core.EncoderError, "terminal-frame allowance"):
                    core._inspect_audio(output, tools, 600, 32000, 1, _output_frame_allowance=1.003)
                self.assertEqual(identity(output), output_before)
            self.assertEqual(identity(source), original)


if __name__ == "__main__":
    unittest.main()
