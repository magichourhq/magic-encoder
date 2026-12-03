"""Real decoder and file-reader cancellation, scheduled for hours 4–8.

The decoder barrier forwards to the real Popen and waits for actual frame or
PCM output. It then stops only that exact owned child. A cancellation request
must kill and reap it, including when a stdout read would otherwise block.
There are no replacement media tools or synthetic inspection results.
"""
from __future__ import annotations

import array
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from magic_encoder import core

PHASE = int(os.environ.get("MAGIC_ENCODER_TEST_PHASE", "3"))
LINUX = sys.platform.startswith("linux") and Path("/proc").is_dir()


def identity(path):
    return hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns


def make_media(path):
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-threads", "2",
        "-filter_threads", "1", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=3",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast",
        "-threads:v", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
        "-threads:a", "2", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(path)],
        check=True, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)


def video_arguments(path):
    return ["-v", "error", "-threads", "2", "-format_whitelist", core.SOURCE_DEMUXERS,
            "-protocol_whitelist", "file,pipe", "-select_streams", "v:0", "-show_frames",
            "-show_entries", "frame=width,height,best_effort_timestamp_time", "-of", "json", str(path)]


def is_video_scan(command):
    return (Path(command[0]).name == "ffprobe" and "-show_frames" in command
            and any("frame=" in str(arg) and "width" in str(arg) for arg in command))


def is_audio_scan(command):
    return Path(command[0]).name == "ffmpeg" and "pcm_f32le" in command


def is_audio_timeline(command):
    return (Path(command[0]).name == "ffprobe" and "-show_frames" in command
            and any("frame=" in str(arg) and "nb_samples" in str(arg) for arg in command))


class RealDecoderBarrier:
    """Pause an exact real decoder only after its pipe holds decoded output."""

    def __init__(self, match):
        self.match = match
        self.ready = threading.Event()
        self.blocked_read_started = threading.Event()
        self.processes = []
        self.observations = []
        self.original_popen = subprocess.Popen

    def popen(self, command, *args, **kwargs):
        matched = self.match(command)
        if matched:
            # Every authored scan produces more than one page. A full small
            # actual pipe keeps even a fast ffprobe alive until SIGSTOP is
            # observed; a larger pipe can hold its whole JSON and let it exit.
            kwargs = {**kwargs, "pipesize": 4096}
        proc = self.original_popen(command, *args, **kwargs)
        if not matched:
            return proc
        self.processes.append(proc)
        try:
            import fcntl
            import termios
            if proc.stdout is None:
                raise AssertionError("The actual inspection did not expose its stdout pipe")
            deadline = time.monotonic() + 15
            unread = array.array("i", [0])
            minimum_ready = 4096 if is_audio_scan(command) else 1024
            while time.monotonic() < deadline:
                fcntl.ioctl(proc.stdout.fileno(), termios.FIONREAD, unread, True)
                if unread[0] >= minimum_ready:
                    # Popen owns this exact live child. No /proc-wide process
                    # discovery, PID reuse decision or process-group signal is used.
                    os.kill(proc.pid, signal.SIGSTOP)
                    stop_deadline = time.monotonic() + 3
                    while True:
                        stopped = os.waitid(os.P_PID, proc.pid,
                            os.WSTOPPED | os.WNOHANG | os.WNOWAIT)
                        if stopped is not None and stopped.si_status == signal.SIGSTOP:
                            break
                        if proc.poll() is not None:
                            raise AssertionError("Real decoder exited before its kernel stop was observed")
                        if time.monotonic() >= stop_deadline:
                            raise AssertionError("Real decoder did not enter the observed kernel stop")
                        time.sleep(.001)
                    self.observations.append({"pid": proc.pid,
                        "tool": Path(command[0]).name, "decoded_stdout_bytes_ready": unread[0],
                        "kernel_stop_confirmed": True,
                        "source_present_in_command": any(str(arg).endswith(".mp4") for arg in command)})
                    if is_audio_scan(command):
                        stream = proc.stdout
                        barrier = self
                        observation = self.observations[-1]

                        class ObservedPCMReader:
                            def read(self, size=-1):
                                available = array.array("i", [0])
                                fcntl.ioctl(stream.fileno(), termios.FIONREAD, available, True)
                                if size < 0 or available[0] < size:
                                    observation["blocked_read_request_bytes"] = size
                                    observation["available_bytes_at_read"] = available[0]
                                    barrier.blocked_read_started.set()
                                return stream.read(size)

                            def __getattr__(self, name):
                                return getattr(stream, name)

                        proc.stdout = ObservedPCMReader()
                    self.ready.set()
                    return proc
                if proc.poll() is not None:
                    raise AssertionError("Real decoder exited before producing enough frame/PCM data")
                time.sleep(.002)
            raise AssertionError("Real decoder did not reach the observed output barrier")
        except BaseException:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None:
                    stream.close()
            raise

    def __enter__(self):
        self.patch = patch.object(core.subprocess, "Popen", self.popen)
        self.patch.start()
        return self

    def __exit__(self, *_):
        self.patch.stop()
        for proc in self.processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
            for stream in (proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    stream.close()


class RealFileReadBarrier:
    """Keep real bytes intact and hand control back after the first disk read."""

    def __init__(self, target):
        self.target = target.absolute()
        self.ready = threading.Event()
        self.release = threading.Event()
        self.read_bytes = 0
        self.files = []
        self.original_open = Path.open

    def open(self, path, *args, **kwargs):
        stream = self.original_open(path, *args, **kwargs)
        mode = args[0] if args else kwargs.get("mode", "r")
        if path.absolute() != self.target or mode != "rb":
            return stream
        self.files.append(stream)
        barrier = self

        class ObservedReader:
            def read(self, size=-1):
                data = stream.read(size)
                barrier.read_bytes += len(data)
                if data and not barrier.ready.is_set():
                    barrier.ready.set()
                    if not barrier.release.wait(15):
                        raise AssertionError("Test did not release the first real file-read barrier")
                return data

            def __enter__(self):
                stream.__enter__()
                return self

            def __exit__(self, *arguments):
                return stream.__exit__(*arguments)

            def __getattr__(self, name):
                return getattr(stream, name)

        return ObservedReader()

    def __enter__(self):
        observer = self

        def observed_open(path, *args, **kwargs):
            return observer.open(path, *args, **kwargs)

        self.patch = patch.object(Path, "open", observed_open)
        self.patch.start()
        return self

    def __exit__(self, *_):
        self.release.set()
        self.patch.stop()
        for stream in self.files:
            if not stream.closed:
                stream.close()


@unittest.skipUnless(PHASE >= 2, "Prompt inspection and hashing cancellation, hours 4–8")
class InspectionCancellationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise unittest.SkipTest("System FFmpeg is needed to author the real media fixture")
        cls.workspace = tempfile.TemporaryDirectory(prefix="magic-encoder-inspection-cancel-")
        cls.root = Path(cls.workspace.name)
        cls.media = cls.root / "Authored source with spaces Ω.mp4"
        make_media(cls.media)
        cls.original_identity = identity(cls.media)
        cls.tools = core.LocalTools()

    @classmethod
    def tearDownClass(cls):
        cls.workspace.cleanup()

    def wait_for_barrier(self, ready, worker, errors, timeout):
        deadline = time.monotonic() + timeout
        while not ready.wait(.01):
            if not worker.is_alive():
                self.fail(f"Inspection ended before the real activity barrier: {errors}")
            if time.monotonic() >= deadline:
                self.fail(f"No real activity reached the cancellation barrier: {errors}")

    def assert_decoder_cancelled(self, match, operation, expected=core.Cancelled):
        cancel = threading.Event()
        results, errors = [], []

        def work():
            try:
                results.append(operation(cancel))
            except BaseException as error:
                errors.append(error)

        with RealDecoderBarrier(match) as barrier:
            worker = threading.Thread(target=work, daemon=True)
            worker.start()
            try:
                self.wait_for_barrier(barrier.ready, worker, errors, 15)
                if match is is_audio_scan:
                    self.wait_for_barrier(barrier.blocked_read_started, worker, errors, 15)
                self.assertEqual(len(barrier.processes), 1)
                if expected is core.Cancelled:
                    self.assertIsNone(barrier.processes[0].poll(), "Decoder was no longer active at cancel")
                # An automatic timeout may correctly kill and reap the stopped
                # child before this observer thread is scheduled again. The
                # forwarded barrier already proves real decoded bytes and
                # SIGSTOP; explicit cancellation still requires a live child.
                requested = time.monotonic()
                if expected is core.Cancelled:
                    cancel.set()
                worker.join(5)
                self.assertFalse(worker.is_alive(), "The stopped real media child was not cancelled promptly")
                self.assertLess(time.monotonic() - requested, 5)
                self.assertEqual(results, [], "Cancelled inspection returned a usable result")
                self.assertEqual(len(errors), 1, errors)
                self.assertIsInstance(errors[0], expected, errors)
                self.assertIsNotNone(barrier.processes[0].returncode, "Cancellation left an unreaped media child")
                if expected is core.EncoderError:
                    self.assertEqual(barrier.processes[0].returncode, -signal.SIGKILL)
                for stream in (barrier.processes[0].stdout, barrier.processes[0].stderr):
                    self.assertTrue(stream.closed, "Cancellation retained an owned media pipe")
                self.assertGreaterEqual(barrier.observations[0]["decoded_stdout_bytes_ready"],
                                        4096 if match is is_audio_scan else 1024)
                if match is is_audio_scan:
                    self.assertLess(barrier.observations[0]["available_bytes_at_read"],
                                    barrier.observations[0]["blocked_read_request_bytes"])
            finally:
                cancel.set()
                for proc in barrier.processes:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=5)
                worker.join(5)
        self.assertFalse(worker.is_alive(), "The test's inspection worker did not shut down")
        self.assertEqual(identity(self.media), self.original_identity)
        return errors[0]

    @unittest.skipUnless(LINUX, "Exact-child SIGSTOP/FIONREAD media observation requires Linux")
    def test_capture_cancels_real_ffprobe_with_decoded_frames_waiting(self):
        self.assert_decoder_cancelled(is_video_scan, lambda cancel: self.tools.capture(
            "ffprobe", video_arguments(self.media), cancel_event=cancel))

    @unittest.skipUnless(LINUX, "Exact-child SIGSTOP/FIONREAD media observation requires Linux")
    def test_inspect_media_propagates_cancel_to_actual_video_frame_scan(self):
        self.assert_decoder_cancelled(is_video_scan, lambda cancel: core.inspect_media(
            self.media, self.tools, cancel_event=cancel))

    @unittest.skipUnless(LINUX, "Exact-child SIGSTOP/FIONREAD media observation requires Linux")
    def test_pcm_inspector_cancels_while_actual_audio_read_would_block(self):
        self.assert_decoder_cancelled(is_audio_scan, lambda cancel: core._inspect_audio(
            self.media, self.tools, 3, 48000, 2, cancel_event=cancel))

    @unittest.skipUnless(LINUX, "Exact-child SIGSTOP/FIONREAD media observation requires Linux")
    def test_inspect_media_propagates_cancel_to_actual_pcm_audio_scan(self):
        self.assert_decoder_cancelled(is_audio_scan, lambda cancel: core.inspect_media(
            self.media, self.tools, cancel_event=cancel))

    @unittest.skipUnless(LINUX, "Exact-child SIGSTOP/FIONREAD media observation requires Linux")
    def test_inspect_media_propagates_cancel_to_actual_audio_timeline_scan(self):
        self.assert_decoder_cancelled(is_audio_timeline, lambda cancel: core.inspect_media(
            self.media, self.tools, cancel_event=cancel))

    @unittest.skipUnless(LINUX, "Exact-child SIGSTOP/FIONREAD media observation requires Linux")
    def test_capture_timeout_reaps_actual_stopped_ffprobe(self):
        error = self.assert_decoder_cancelled(is_video_scan, lambda cancel: self.tools.capture(
            "ffprobe", video_arguments(self.media), timeout=.2, cancel_event=cancel),
            expected=core.EncoderError)
        self.assertEqual(str(error), "ffprobe inspection exceeded 0.2 seconds")

    @unittest.skipUnless(LINUX, "Exact-child SIGSTOP/FIONREAD media observation requires Linux")
    def test_capture_timeout_reaps_before_a_delayed_test_observer_resumes(self):
        actual_wait = self.wait_for_barrier

        def delayed(*args, **kwargs):
            actual_wait(*args, **kwargs)
            time.sleep(.35)

        with patch.object(self, "wait_for_barrier", delayed):
            self.test_capture_timeout_reaps_actual_stopped_ffprobe()

    def assert_hash_cancelled(self, source, operation):
        before = identity(source)
        cancel = threading.Event()
        results, errors = [], []

        def work():
            try:
                results.append(operation(cancel))
            except BaseException as error:
                errors.append(error)

        with RealFileReadBarrier(source) as barrier:
            worker = threading.Thread(target=work, daemon=True)
            worker.start()
            try:
                self.wait_for_barrier(barrier.ready, worker, errors, 10)
                cancel.set()
                barrier.release.set()
                worker.join(5)
                self.assertFalse(worker.is_alive(), "Hashing ignored cancellation after the first real block")
                self.assertEqual(results, [])
                self.assertEqual(len(errors), 1, errors)
                self.assertIsInstance(errors[0], core.Cancelled)
                self.assertTrue(all(stream.closed for stream in barrier.files))
            finally:
                cancel.set()
                barrier.release.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(identity(source), before)
        return barrier.read_bytes

    def test_sha256_cancels_between_real_source_file_blocks(self):
        source = self.root / "Reproducible hash input.bin"
        source.write_bytes((b"Magic Encoder authored hash cancellation fixture\n" * 200000))
        read_bytes = self.assert_hash_cancelled(source, lambda cancel: core.sha256(source, cancel_event=cancel))
        self.assertLess(read_bytes, source.stat().st_size, "Cancellation consumed the entire source file")
        source.unlink()

    def test_inspect_media_propagates_cancel_during_initial_source_hash(self):
        calls = []
        original_capture = self.tools.capture

        def capture(*args, **kwargs):
            calls.append(args[0])
            return original_capture(*args, **kwargs)

        with patch.object(self.tools, "capture", capture):
            self.assert_hash_cancelled(self.media, lambda cancel: core.inspect_media(
                self.media, self.tools, cancel_event=cancel))
        self.assertEqual(calls, [], "A cancelled initial hash still launched a media inspection")


if __name__ == "__main__":
    unittest.main()
