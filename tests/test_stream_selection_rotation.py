"""Real media regression for attached-cover order and input rotation overrides.

An MP4 metadata atom may precede its movie tracks. FFmpeg then exposes its
attached cover before the actual video, so the video ordinal is not always zero.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from magic_encoder.core import EncoderSession, default_presets

ROOT = Path(__file__).resolve().parents[1]


def run(args):
    return subprocess.run(args, check=True, capture_output=True, timeout=90)


def probe(path):
    return json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)]).stdout)


def packet_hashes(path, stream):
    result = json.loads(run(["ffprobe", "-v", "error", "-select_streams", str(stream),
                             "-show_packets", "-show_data_hash", "sha256", "-show_entries",
                             "packet=data_hash", "-of", "json", str(path)]).stdout)
    return [packet["data_hash"] for packet in result["packets"]]


def boxes(data, start=0, end=None):
    end = len(data) if end is None else end
    cursor = start
    while cursor < end:
        size, kind = struct.unpack_from(">I4s", data, cursor)
        if size == 1:
            size = struct.unpack_from(">Q", data, cursor + 8)[0]
        elif size == 0:
            size = end - cursor
        if size < 8 or cursor + size > end:
            raise ValueError("Invalid fixture MP4 box bounds")
        yield cursor, size, kind
        cursor += size
    if cursor != end:
        raise ValueError("Incomplete fixture MP4 box")


def put_cover_metadata_before_tracks(path):
    """Move intact metadata within moov, preserving offsets and media bytes."""
    data = path.read_bytes()
    for offset, size, kind in boxes(data):
        if kind != b"moov":
            continue
        children = list(boxes(data, offset + 8, offset + size))
        if not any(kind == b"udta" for _, _, kind in children):
            raise ValueError("Fixture muxer did not emit its cover metadata")
        children.sort(key=lambda box: box[2] != b"udta")
        reordered = b"".join(data[start:start + length] for start, length, _ in children)
        path.write_bytes(data[:offset + 8] + reordered + data[offset + size:])
        return
    raise ValueError("Fixture muxer did not emit a movie atom")


class StreamSelectionRotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Independent local FFmpeg tools are required")
        cls.adjustment = json.loads((ROOT / "fixtures/approved-adjustments.json").read_text())["03_incorrect_rotation.mp4"]

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-stream-rotation-")
        self.root = Path(self.workspace.name)
        self.source = self.root / "source"
        self.source.mkdir()

    def tearDown(self):
        self.workspace.cleanup()

    def make_source(self, cover_first):
        original = ROOT / "fixtures/campaign/03_incorrect_rotation.mp4"
        media = self.source / "audio-first rotated campaign.mp4"
        args = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", "2", "-i", str(original)]
        if cover_first:
            cover = self.root / "cover.jpg"
            run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-filter_threads", "1", "-f", "lavfi", "-i",
                 "color=c=red:s=64x64:d=1", "-frames:v", "1", "-c:v", "mjpeg", "-threads:v", "2", "-update", "1", str(cover)])
            args += ["-i", str(cover), "-map", "1:v:0", "-map", "0:a:0", "-map", "0:v:0", "-c", "copy",
                     "-disposition:v:0", "attached_pic", str(media)]
        else:
            args += ["-map", "0:a:0", "-map", "0:v:0", "-c", "copy", str(media)]
        run(args)
        if cover_first:
            put_cover_metadata_before_tracks(media)
        shutil.copyfile(original.with_suffix(".srt"), media.with_suffix(".srt"))
        streams = probe(media)["streams"]
        real_video = next(stream for stream in streams if stream["codec_type"] == "video"
                          and not stream.get("disposition", {}).get("attached_pic"))
        self.assertEqual(real_video["index"], 2 if cover_first else 1)
        self.assertEqual(real_video["side_data_list"][0]["rotation"], 90)
        if cover_first:
            self.assertEqual(streams[0]["disposition"]["attached_pic"], 1)
        return media, real_video["index"]

    def check_queue(self, cover_first):
        media, video_index = self.make_source(cover_first)
        source_before = {path.name: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                         for path in self.source.iterdir()}
        full = default_presets()[0]
        small = replace(full, id="small-portrait", name="Small portrait", width=180, height=320)
        project = self.root / "project"
        with EncoderSession(project) as session:
            queued = session.import_folder(self.source, [full, small], {media.name: self.adjustment})
            self.assertEqual({job["plan"]["method"] for job in queued}, {"remux", "transcode"})
            self.assertTrue(all(job["inspection"]["video"]["index"] == video_index for job in queued))
            self.assertTrue(all(job["plan"]["rotation"] == 0 for job in queued))
            session.approve()
            session.run()
            jobs = session.jobs()
            self.assertEqual({job["status"] for job in jobs}, {"complete"},
                             json.dumps([{k: job.get(k) for k in ("status", "error", "preset")} for job in jobs]))
            for job in jobs:
                output = project / job["output"]
                streams = probe(output)["streams"]
                self.assertEqual(len(streams), 2)
                videos = [stream for stream in streams if stream["codec_type"] == "video"]
                self.assertEqual(len(videos), 1)
                video = videos[0]
                self.assertEqual((video["width"], video["height"]),
                                 (job["preset"]["width"], job["preset"]["height"]))
                self.assertTrue(all(side.get("rotation", 0) == 0 for side in video.get("side_data_list", [])))
                if not job["plan"]["video_encode"]:
                    self.assertEqual(packet_hashes(media, video_index), packet_hashes(output, "v:0"))
                if not job["plan"]["audio_encode"]:
                    self.assertEqual(packet_hashes(media, "a:0"), packet_hashes(output, "a:0"))
                # This independent decoder honors output rotation metadata by
                # default. The actual authored arrow must remain upright.
                pixels = run(["ffmpeg", "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                              "-ss", "0.2", "-i", str(output), "-map", "0:v:0", "-frames:v", "1",
                              "-vf", "scale=90:160", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]).stdout
                self.assertEqual(len(pixels), 90 * 160 * 3)
                top = (24 * 90 + 45) * 3
                bottom = (96 * 90 + 45) * 3
                self.assertTrue(all(channel > 220 for channel in pixels[top:top + 3]))
                self.assertLess(pixels[bottom], 100)
        self.assertEqual(source_before, {path.name: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
                                         for path in self.source.iterdir()})

    def test_phase1_cover_first_real_video_second_uses_selected_rotation_override(self):
        self.check_queue(cover_first=True)

    def test_phase1_audio_first_real_video_nonzero_index_uses_selected_rotation_override(self):
        self.check_queue(cover_first=False)


if __name__ == "__main__":
    unittest.main()
