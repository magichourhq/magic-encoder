"""Invalid choices must reject a whole folder before changing the queue.

These real-media regressions belong to hours 4–8. The diagnostic in
evidence/import-choice-atomicity reuses the same cases without treating the
known earlier behavior as a successful regression run.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import unittest

from magic_encoder import core

ROOT = Path(__file__).resolve().parents[1]
PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))


def file_identity(path):
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "mtime_ns": path.stat().st_mtime_ns, "bytes": path.stat().st_size}


def tree_identity(folder):
    return {path.relative_to(folder).as_posix(): file_identity(path)
            for path in sorted(folder.rglob("*")) if path.is_file()}


def source_metadata(session):
    with sqlite3.connect(session.database) as database:
        row = database.execute("SELECT value FROM metadata WHERE key='source_folder'").fetchone()
    return row[0] if row else None


def copy_unchanged(folder, name):
    folder.mkdir(parents=True, exist_ok=True)
    for suffix in (".mp4", ".srt"):
        shutil.copyfile(ROOT / "fixtures" / "campaign" / ("06_unchanged" + suffix),
                        folder / (name + suffix))


def independently_check_completed(job, source):
    """Decode a real successful output independently of the application's check."""
    if job["status"] != "complete":
        raise AssertionError("The existing output did not actually complete: " + str(job.get("error")))
    output = Path(job["output"])
    result = subprocess.run(["ffprobe", "-v", "error", "-threads", "2", "-count_frames",
        "-show_entries", "stream=codec_type,codec_name,width,height,nb_read_frames,sample_rate,channels",
        "-of", "json", str(output)], stdin=subprocess.DEVNULL, capture_output=True,
        text=True, check=True, timeout=60)
    streams = json.loads(result.stdout)["streams"]
    videos = [stream for stream in streams if stream["codec_type"] == "video"]
    audios = [stream for stream in streams if stream["codec_type"] == "audio"]
    if len(streams) != 2 or len(videos) != 1 or len(audios) != 1:
        raise AssertionError("The completed fixture did not deliver exactly video and audio")
    video, audio = videos[0], audios[0]
    if (video["codec_name"], video["width"], video["height"], int(video["nb_read_frames"])) != (
            "h264", 1080, 1920, 120):
        raise AssertionError("The completed fixture did not decode to the required 120 frames")
    if (audio["codec_name"], int(audio["sample_rate"]), audio["channels"]) != ("aac", 48000, 2):
        raise AssertionError("The completed fixture did not deliver stereo 48 kHz AAC")
    if file_identity(output)["sha256"] != file_identity(source)["sha256"]:
        raise AssertionError("The unchanged control was not preserved byte for byte")
    if output.with_suffix(".srt").read_bytes() != source.with_suffix(".srt").read_bytes():
        raise AssertionError("The unchanged control's delivered captions were changed")
    return {"decoded_video_frames": 120, "geometry": [1080, 1920],
            "audio": "aac/stereo/48000", "byte_copy": True}


def observe_rejected_import(workspace, *, with_completed):
    """Return all before/after facts, even when the current version is defective."""
    incoming = workspace / "New source folder"
    for name in ("01_valid_choices", "02_invalid_choices"):
        copy_unchanged(incoming, name)
    retained_source = workspace / "Earlier source folder"
    prior_decode = None
    with core.EncoderSession(workspace / "Delivery project") as session:
        completed_folder = None
        if with_completed:
            copy_unchanged(retained_source, "completed_control")
            session.import_folder(retained_source, [core.Preset()],
                                  {"completed_control.mp4": {"captions_reviewed": True}})
            session.approve()
            session.run()
            completed = session.jobs()[0]
            prior_decode = independently_check_completed(
                completed, retained_source / "completed_control.mp4")
            completed_folder = Path(completed["output"]).parent
        before = {"jobs": session.jobs(), "source_folder": source_metadata(session),
                  "originals": tree_identity(incoming),
                  "earlier_originals": tree_identity(retained_source),
                  "completed_files": tree_identity(completed_folder) if completed_folder else {}}
        choices = {"01_valid_choices.mp4": {"captions_reviewed": True, "caption_offset_ms": 0},
                   "02_invalid_choices.mp4": {"captions_reviewed": True,
                                               "caption_offset_ms": "not an integer"}}
        events = []
        exception = None
        try:
            session.import_folder(incoming, [core.Preset()], choices, events.append)
        except core.EncoderError as error:
            exception = str(error)
        after = {"jobs": session.jobs(), "source_folder": source_metadata(session),
                 "originals": tree_identity(incoming),
                 "earlier_originals": tree_identity(retained_source),
                 "completed_files": tree_identity(completed_folder) if completed_folder else {}}
    return {"before": before, "after": after, "exception": exception,
            "events": events, "prior_output_independent_check": prior_decode}


@unittest.skipUnless(PHASE >= 2, "Atomic validation of folder choices, hours 4–8")
class ImportChoiceAtomicityTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("ffprobe"):
            self.skipTest("System ffprobe is required for the independent completed-output check")
        self.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-import-choices-test-")

    def tearDown(self):
        self.workspace.cleanup()

    def assert_rejected_without_mutation(self, *, with_completed):
        observation = observe_rejected_import(Path(self.workspace.name), with_completed=with_completed)
        self.assertIsNotNone(observation["exception"], "Invalid choices were accepted")
        self.assertIn("integer", observation["exception"])
        for field in ("jobs", "source_folder", "originals", "earlier_originals", "completed_files"):
            with self.subTest(preserved=field):
                self.assertEqual(observation["after"][field], observation["before"][field],
                                 "Rejected folder choices changed " + field)
        self.assertEqual(observation["events"], [],
                         "Import inspected media before validating every selected file's choices")

    def test_invalid_later_file_choices_leave_a_fresh_project_unchanged(self):
        self.assert_rejected_without_mutation(with_completed=False)

    def test_invalid_later_file_choices_preserve_completed_delivery_and_source_folder(self):
        self.assert_rejected_without_mutation(with_completed=True)


if __name__ == "__main__":
    unittest.main()
