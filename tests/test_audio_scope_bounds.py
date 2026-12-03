"""Oversized selected audio must be rejected before a campaign PCM scan."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]


class AudioScopeBoundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-audio-scope-")
        cls.base = Path(cls.workspace.name)
        cls.media = cls.base / "video4s-audio600_2s.mp4"
        generated = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2", "-filter_threads", "1",
            "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=30:d=4", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", "600.2", "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
            "-threads:v", "2", "-c:a", "aac", "-b:a", "192k", "-threads:a", "2", str(cls.media)],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
        if generated.returncode:
            cls.workspace.cleanup()
            raise AssertionError(generated.stderr.decode(errors="replace"))
        probed = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(cls.media)],
                                check=True, capture_output=True, text=True, timeout=30)
        cls.headers = json.loads(probed.stdout)

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def test_selected_audio_header_outside_scope_is_rejected_before_real_pcm_decode(self):
        video = next(stream for stream in self.headers["streams"] if stream["codec_type"] == "video")
        audio = next(stream for stream in self.headers["streams"] if stream["codec_type"] == "audio")
        self.assertAlmostEqual(float(video["duration"]), 4.0, delta=.001)
        self.assertGreater(float(audio["duration"]), 600.1)
        self.assertLess(self.media.stat().st_size, 1024 * 1024)
        # This observer forwards to the real decoder if called. It supplies no
        # synthetic media/result and imposes no host-dependent elapsed threshold.
        original = core._inspect_audio
        decoder_calls = []

        def observe_real_decoder(*args, **kwargs):
            decoder_calls.append(True)
            return original(*args, **kwargs)

        core._inspect_audio = observe_real_decoder
        try:
            with self.assertRaises(core.EncoderError) as caught:
                core.inspect_media(self.media)
        finally:
            core._inspect_audio = original
        self.assertIn("600", str(caught.exception))
        self.assertEqual(decoder_calls, [], "Known oversized audio was scanned before rejecting its header")

    def test_known_oversized_audio_is_blocked_while_next_regular_source_is_imported(self):
        source = self.base / "sources"
        source.mkdir()
        shutil.copyfile(self.media, source / "a_oversized_audio.mp4")
        for suffix in (".mp4", ".srt"):
            shutil.copyfile(ROOT / "fixtures" / "campaign" / ("06_unchanged" + suffix), source / ("b_good" + suffix))
        with core.EncoderSession(self.base / "project") as session:
            rows = session.import_folder(source, [core.Preset()])
            by_name = {row["source_name"]: row for row in rows}
            self.assertEqual(by_name["a_oversized_audio.mp4"]["status"], "blocked")
            self.assertTrue(any("600" in issue["message"] for issue in by_name["a_oversized_audio.mp4"]["plan"]["issues"]))
            self.assertEqual(by_name["b_good.mp4"]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
