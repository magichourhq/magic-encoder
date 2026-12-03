"""Requested AAC bitrate and measured average are different observations."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder.core import EncoderError, EncoderSession, Preset

ROOT = Path(__file__).resolve().parents[1]


class AudioBitrateObservationTests(unittest.TestCase):
    def test_preset_cannot_request_aac_below_pinned_nominal_minimum(self):
        with self.assertRaises(EncoderError):
            Preset(audio_bitrate=64000)
        self.assertEqual(Preset(audio_bitrate=128000).audio_bitrate, 128000)

    def test_encoded_silence_reports_actual_average_and_retains_nominal_caveat(self):
        with tempfile.TemporaryDirectory(prefix="magic-encoder-aac-observation-") as temporary:
            base = Path(temporary)
            source = base / "sources"
            source.mkdir()
            media = source / "silence.mp4"
            generated = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2",
                "-filter_threads", "1", "-i", str(ROOT / "fixtures" / "campaign" / "06_unchanged.mp4"),
                "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v:0", "-map", "1:a:0",
                "-t", "4", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-threads:a", "2", str(media)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            self.assertEqual(generated.returncode, 0, generated.stderr.decode(errors="replace"))
            shutil.copyfile(ROOT / "fixtures" / "campaign" / "06_unchanged.srt", media.with_suffix(".srt"))
            with EncoderSession(base / "project") as session:
                rows = session.import_folder(source, [Preset()])
                self.assertTrue(rows[0]["plan"]["audio_encode"])
                self.assertLess(rows[0]["inspection"]["audio"]["bitrate"], 128000)
                session.approve()
                session.run()
                job = session.jobs()[0]
                self.assertEqual(job["status"], "complete", job)
                probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                                        "stream=bit_rate", "-of", "json", job["output"]],
                                       check=True, capture_output=True, text=True, timeout=30)
                average = int(json.loads(probe.stdout)["streams"][0]["bit_rate"])
                self.assertLess(average, 128000, "Silence did not exercise AAC's low-complexity average bitrate")
                verification = job["verification"]
                self.assertTrue(verification["ok"])
                observation = verification["audio_bitrate_evidence"]
                self.assertEqual(observation["observed_average_bitrate_bps"], average)
                self.assertEqual(observation["requested_nominal_bitrate_bps"], 192000)
                self.assertEqual(observation["minimum_nominal_bitrate_bps"], 128000)
                self.assertEqual(observation["nominal_evidence"], "recorded_encoder_target")
                self.assertTrue(observation["average_is_not_nominal"])
                warnings = [warning for warning in verification["warnings"] if warning["code"] == "aac_average_below_nominal"]
                self.assertEqual(len(warnings), 1)
                self.assertIn("no measured 128 kb/s minimum is claimed", warnings[0]["message"])


if __name__ == "__main__":
    unittest.main()
