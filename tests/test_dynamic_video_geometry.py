"""Real H.264 inputs whose decoded geometry or sample aspect changes midstream."""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from magic_encoder.core import EncoderSession, default_presets


def run(args):
    return subprocess.run(args, check=True, capture_output=True, timeout=90)


def decoded_probe(path):
    return json.loads(run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_frames",
                           "-show_entries", "stream=width,height,sample_aspect_ratio:frame=width,height,sample_aspect_ratio",
                           "-of", "json", str(path)]).stdout)


def make_segment(path, width=160, white_width=80, sar=1, color="blue", seconds=2):
    run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", "2", "-filter_threads", "1", "-f", "lavfi", "-i",
         f"color=c={color}:s={width}x160:r=30:d={seconds}", "-vf",
         f"drawbox=x={(width - white_width) // 2}:y=40:w={white_width}:h=80:color=white:t=fill,setsar={sar}",
         "-an", "-c:v", "libx264", "-threads:v", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p", str(path)])


def add_audio(video, output):
    run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", "2", "-i", str(video), "-f", "lavfi", "-i",
         "sine=frequency=440:sample_rate=48000:duration=4", "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
         "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-threads:a", "2", "-t", "4", str(output)])
    output.with_suffix(".srt").write_text("1\n00:00:00,000 --> 00:00:02,000\nBLUE SQUARE\n\n"
                                         "2\n00:00:02,000 --> 00:00:04,000\nGREEN SQUARE\n")


class DynamicVideoGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg tools are required")

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-dynamic-geometry-")
        self.root = Path(self.workspace.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.preset = replace(default_presets()[0], id="small-portrait", name="Small portrait", width=180, height=320)

    def tearDown(self):
        self.workspace.cleanup()

    def make_dynamic(self, geometry):
        first, second = self.root / "first.mp4", self.root / "second.mp4"
        make_segment(first)
        make_segment(second, width=320 if geometry else 160, white_width=80 if geometry else 40,
                     sar=1 if geometry else 2, color="green")
        listing = self.root / "concat.txt"
        listing.write_text("file 'first.mp4'\nfile 'second.mp4'\n")
        joined = self.root / "joined.mp4"
        run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", "2", "-f", "concat", "-safe", "0",
             "-i", str(listing), "-c:v", "copy", str(joined)])
        output = self.source / ("dynamic_geometry.mp4" if geometry else "dynamic_sar.mp4")
        add_audio(joined, output)
        if not geometry:
            # A fixed MP4 pasp atom overrides bitstream SAR for the entire clip.
            # Replace this optional atom with an equal-length free box, leaving
            # media payload bytes, sizes and offsets intact. The actual H.264
            # SPS changes are then exposed by independent frame decoding.
            data = output.read_bytes()
            self.assertEqual(data.count(b"pasp"), 1)
            offset = data.index(b"pasp")
            self.assertEqual(int.from_bytes(data[offset - 4:offset], "big"), 16)
            output.write_bytes(data[:offset] + b"free" + data[offset + 4:])
        return output

    def assert_blocked(self, output):
        before = {path.name: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                  for path in self.source.iterdir()}
        with EncoderSession(self.root / "project") as session:
            job = session.import_folder(self.source, [self.preset], {output.name: {"captions_reviewed": True}})[0]
            self.assertFalse(job["plan"]["ready"], json.dumps(job["plan"]))
            self.assertTrue(any(issue["severity"] == "blocker" for issue in job["plan"]["issues"]))
            session.approve()
            session.run()
            self.assertNotEqual(session.jobs()[0]["status"], "complete")
            self.assertEqual(list((self.root / "project" / "delivery").rglob("*.mp4")), [])
        after = {path.name: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                 for path in self.source.iterdir()}
        self.assertEqual(before, after)

    def test_phase1_changing_decoded_geometry_blocks_global_aspect_export(self):
        output = self.make_dynamic(geometry=True)
        frames = decoded_probe(output)["frames"]
        self.assertEqual(len(frames), 120)
        self.assertEqual({(frame["width"], frame["height"]) for frame in frames}, {(160, 160), (320, 160)})
        self.assert_blocked(output)

    def test_phase1_changing_decoded_sample_aspect_blocks_global_aspect_export(self):
        output = self.make_dynamic(geometry=False)
        frames = decoded_probe(output)["frames"]
        self.assertEqual(len(frames), 120)
        self.assertEqual({(frame["width"], frame["height"]) for frame in frames}, {(160, 160)})
        self.assertEqual({frame["sample_aspect_ratio"] for frame in frames}, {"1:1", "2:1"})
        self.assert_blocked(output)

    def test_phase1_constant_anamorphic_input_still_preserves_display_square(self):
        video = self.root / "constant.mp4"
        make_segment(video, white_width=40, sar=2, seconds=4)
        output = self.source / "constant_sar.mp4"
        add_audio(video, output)
        self.assertEqual({frame["sample_aspect_ratio"] for frame in decoded_probe(output)["frames"]}, {"2:1"})
        with EncoderSession(self.root / "project") as session:
            job = session.import_folder(self.source, [self.preset], {output.name: {"captions_reviewed": True}})[0]
            self.assertTrue(job["plan"]["ready"], json.dumps(job["plan"]))
            session.approve()
            session.run()
            job = session.jobs()[0]
            self.assertEqual(job["status"], "complete", job.get("error"))
            exported = self.root / "project" / job["output"]
            pixels = run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1", "-ss", "0.5",
                          "-i", str(exported), "-frames:v", "1", "-pix_fmt", "rgb24", "-threads:v", "2",
                          "-f", "rawvideo", "pipe:1"]).stdout
            coordinates = [(offset // 3 % 180, offset // 3 // 180) for offset in range(0, len(pixels), 3)
                           if all(channel > 220 for channel in pixels[offset:offset + 3])]
            xs, ys = [x for x, _ in coordinates], [y for _, y in coordinates]
            width, height = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            self.assertAlmostEqual(width / height, 1.0, delta=0.05)


if __name__ == "__main__":
    unittest.main()
