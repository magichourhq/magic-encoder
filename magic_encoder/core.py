"""Local media inspection and durable, bounded export queue.

Copyright 2026 Magic Hour. SPDX-License-Identifier: GPL-3.0-or-later
The core has no GUI or network dependency. FFmpeg inputs are local files only.
"""
from __future__ import annotations

import array
from contextlib import contextmanager
import dataclasses
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from fractions import Fraction
from functools import wraps
from typing import Callable

from . import __version__

MEDIA_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v", ".mkv", ".webm"})
SOURCE_DEMUXERS = "mov,matroska,webm"
MAX_SOURCE_SECONDS = 600
MAX_CAPTION_BYTES = 2 * 1024 * 1024
MAX_SOURCE_FILES = 10000
INSPECTION_POLICY_VERSION = 9
AUDIO_MAX_EXTRA_ATTENUATION_DB = 12.0
AUDIO_MAX_PEAK_CORRECTIONS = 3


class EncoderError(RuntimeError):
    pass


class Cancelled(EncoderError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise Cancelled("Inspection cancelled")


def sha256(path: Path, *, cancel_event: threading.Event | None = None) -> str:
    _check_cancelled(cancel_event)
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            _check_cancelled(cancel_event)
            block = f.read(1024 * 1024)
            _check_cancelled(cancel_event)
            if not block:
                break
            h.update(block)
    _check_cancelled(cancel_event)
    return h.hexdigest()


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def atomic_json(path: Path, data, *, expected_hashes=None, history_directory=None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    serialized = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    prepared = None
    created = False
    expected_new = hashlib.sha256(serialized).hexdigest()
    try:
        with tmp.open("xb") as f:
            created = True
            f.write(serialized)
            f.flush()
            os.fsync(f.fileno())
            info = os.fstat(f.fileno())
            prepared = (info.st_dev, info.st_ino)
        if expected_hashes is None:
            os.replace(tmp, path)
        else:
            from .atomic_manifest import ManifestConflict, publish_manifest
            try:
                if history_directory is None:
                    raise ManifestConflict("Guarded manifest publication requires a preservation history directory")
                publish_manifest(tmp, path, set(expected_hashes), prepared, expected_new,
                                 history_directory=history_directory)
            except ManifestConflict as exc:
                raise EncoderError(str(exc)) from exc
        fsync_dir(path.parent)
    finally:
        if created and expected_hashes is not None and history_directory is not None:
            from .atomic_manifest import retain_temporary
            retain_temporary(tmp, history_directory)


def fsync_dir(path: Path) -> None:
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def safe_directory(path: Path, create: bool = False) -> Path:
    path = Path(os.path.abspath(os.path.expanduser(str(path))))
    for part in [path, *path.parents]:
        if part.is_symlink():
            raise EncoderError(f"Choose a real folder, not a symbolic link: {part}")
    if create:
        path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir():
        raise EncoderError(f"Folder does not exist: {path}")
    return path.resolve()


def local_file(path: Path) -> Path:
    path = Path(os.path.abspath(str(path)))
    if path.is_symlink() or not path.is_file():
        raise EncoderError(f"Expected a local regular file: {path.name}")
    for parent in path.parents:
        if parent.is_symlink():
            raise EncoderError("Symbolic links are not imported")
    return path.resolve()


@dataclasses.dataclass(frozen=True)
class Preset:
    id: str = "reels"
    name: str = "Instagram Reels campaign"
    width: int = 1080
    height: int = 1920
    fps: float = 30.0
    duration_seconds: float | None = 4.0
    min_duration: float = 3.0
    max_duration: float = 60.0
    crf: int = 20
    audio_bitrate: int = 192000
    sample_rate: int = 48000
    channels: int = 2
    max_peak_dbfs: float = -1.0
    fit: str = "pad"
    require_captions: bool = True
    min_bytes: int = 0
    max_bytes: int = 4000000000

    def __post_init__(self):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}", self.id):
            raise EncoderError("Preset ID must use letters, digits, underscores or hyphens")
        if not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 120:
            raise EncoderError("Give the preset a short name")
        for name in ("width", "height"):
            value = getattr(self, name)
            if type(value) is not int or not 16 <= value <= 8192 or value % 2:
                raise EncoderError("Output dimensions must be even integers from 16 to 8192")
        try:
            fps = float(Fraction(str(self.fps)))
        except (ValueError, ZeroDivisionError):
            raise EncoderError("Frame rate must be a number or fraction") from None
        object.__setattr__(self, "fps", fps)
        for n in ("fps", "min_duration", "max_duration", "max_peak_dbfs"):
            if type(getattr(self, n)) not in (float, int) or not math.isfinite(getattr(self, n)):
                raise EncoderError(f"{n} must be finite")
        if not 1 <= fps <= 120:
            raise EncoderError("Frame rate must be between 1 and 120")
        if not 0 <= self.min_duration <= self.max_duration <= MAX_SOURCE_SECONDS:
            raise EncoderError("Duration bounds must be ordered and no greater than 600 seconds")
        if self.duration_seconds is not None:
            if type(self.duration_seconds) not in (float, int) or not math.isfinite(self.duration_seconds):
                raise EncoderError("Exact duration must be finite or unset")
            if not self.min_duration <= self.duration_seconds <= self.max_duration:
                raise EncoderError("Exact duration must fit the duration bounds")
        if type(self.crf) is not int or not 0 <= self.crf <= 40:
            raise EncoderError("CRF must be an integer from 0 to 40")
        if type(self.audio_bitrate) is not int or not 128000 <= self.audio_bitrate <= 512000:
            raise EncoderError("AAC target must be between 128000 and 512000 bits per second for this delivery contract")
        if (type(self.sample_rate) is not int or type(self.channels) is not int
                or self.sample_rate not in (32000, 44100, 48000) or self.channels not in (1, 2)):
            raise EncoderError("Choose mono/stereo audio at 32000, 44100 or 48000 Hz")
        if not -30 <= self.max_peak_dbfs <= -0.5:
            raise EncoderError("Audio ceiling must be between -30 and -0.5 dBFS")
        if self.fit not in ("pad", "crop"):
            raise EncoderError("Fit must be pad or crop")
        if type(self.require_captions) is not bool:
            raise EncoderError("Caption requirement must be boolean")
        if (type(self.min_bytes) is not int or type(self.max_bytes) is not int
                or not 0 <= self.min_bytes <= self.max_bytes <= 100000000000):
            raise EncoderError("File-size bounds must be ordered and nonnegative")

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Preset":
        try:
            return cls(**data)
        except TypeError as exc:
            raise EncoderError(f"Invalid preset: {exc}") from None


def default_presets() -> list[Preset]:
    return [Preset(), Preset(id="linkedin", name="LinkedIn video ad campaign", width=1080,
                             height=1350, fps=25, min_bytes=75000, max_bytes=500000000)]


def child_environment(base_environment=None):
    """Capture the actual spawning thread just before creating its media child."""
    if not sys.platform.startswith("linux"):
        raise EncoderError("Protected media execution currently requires Linux /proc")
    pid, tid = os.getpid(), threading.get_native_id()

    def start_ticks(thread_id):
        fields = Path(f"/proc/{pid}/task/{thread_id}/stat").read_text().rsplit(")", 1)[1].split()
        if len(fields) <= 19 or fields[0] in {"Z", "X", "x"} or not fields[19].isdigit():
            raise EncoderError("Cannot establish the media tool owner's identity")
        return fields[19]

    try:
        process_start, creator_start = start_ticks(pid), start_ticks(tid)
    except (OSError, IndexError) as exc:
        raise EncoderError(f"Cannot read Linux owner identity: {exc}") from None
    environment = dict(os.environ if base_environment is None else base_environment)
    environment.update(MAGIC_ENCODER_EXPECTED_PARENT_PID=str(pid),
        MAGIC_ENCODER_EXPECTED_CREATOR_TID=str(tid),
        MAGIC_ENCODER_EXPECTED_PARENT_START_TICKS=process_start,
        MAGIC_ENCODER_EXPECTED_CREATOR_START_TICKS=creator_start)
    return environment


def checked_executable(path):
    try:
        path = Path(path).resolve(strict=True)
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or not os.access(path, os.X_OK):
            raise EncoderError(f"Not an executable regular file: {path}")
        if info.st_mode & (stat.S_ISUID | stat.S_ISGID):
            raise EncoderError(f"Privileged media executables are unsupported: {path}")
        try:
            capability = os.getxattr(path, "security.capability")
        except OSError as exc:
            if exc.errno not in {errno.ENODATA, errno.ENOTSUP}:
                raise EncoderError(f"Cannot check executable capabilities: {path}: {exc}") from None
            capability = b""
        if capability:
            raise EncoderError(f"Executables with file capabilities are unsupported: {path}")
        return str(path)
    except OSError as exc:
        raise EncoderError(f"Cannot use media executable {path}: {exc}") from None


@contextmanager
def _regular_artifact(path):
    """Read one regular artifact without following its terminal symlink."""
    path = local_file(Path(path))
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise EncoderError(f"Expected a regular delivery artifact: {path.name}")
        yield stream
        after = os.fstat(stream.fileno())
        current = local_file(path).stat()
        signature = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
        if signature(before) != signature(after) or signature(after) != signature(current):
            raise EncoderError(f"Delivery artifact changed while checking it: {path.name}")


def _artifact_sha256(path):
    digest = hashlib.sha256()
    with _regular_artifact(path) as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_artifact_json(path, maximum=2 * 1024 * 1024):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate receipt key: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"Nonfinite receipt value: {value}")

    with _regular_artifact(path) as stream:
        if os.fstat(stream.fileno()).st_size > maximum:
            raise EncoderError("Delivery receipt exceeds its bounded JSON size")
        data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise EncoderError("Delivery receipt exceeds its bounded JSON size")
    value = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid_constant)
    if not isinstance(value, dict):
        raise EncoderError("Delivery receipt must be a JSON object")
    return value


class LocalTools:
    def __init__(self, ffmpeg: str | None = None, ffprobe: str | None = None,
                 launcher: str | None = None):
        self._paths = {}
        self._versions = None
        bundle = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        for name, explicit in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)):
            candidates = [explicit, os.environ.get("MAGIC_ENCODER_" + name.upper()),
                          str(bundle / "bin" / name), str(Path(sys.executable).parent / "bin" / name),
                          str(Path(__file__).resolve().parents[1] / "vendor" / "bin" / name),
                          shutil.which(name)]
            found = next((str(Path(p).resolve()) for p in candidates if p and Path(p).is_file()
                          and os.access(p, os.X_OK)), None)
            if not found:
                raise EncoderError(f"{name} is missing. Use the offline package or install a compatible local FFmpeg build.")
            self._paths[name] = checked_executable(found)

        if not sys.platform.startswith("linux"):
            raise EncoderError("Protected media execution currently requires Linux. Use the tested Ubuntu 24.04 ARM64 package.")
        candidates = ([launcher] if launcher is not None else [
            str(bundle / "bin/magic-encoder-owned-tool"),
            str(Path(sys.executable).parent / "bin/magic-encoder-owned-tool"),
            str(Path(__file__).resolve().parents[1] / "vendor/bin/magic-encoder-owned-tool")])
        found = next((path for path in candidates if path and Path(path).is_file() and os.access(path, os.X_OK)), None)
        if found is None:
            raise EncoderError("Linux media launcher is missing. From the repository root, run `python3 scripts/build_owned_tool.py`, or use the tested offline package.")
        self.launcher = checked_executable(found)

    def popen(self, name: str, args: list[str], **kwargs):
        if "executable" in kwargs or kwargs.get("shell") or kwargs.get("preexec_fn") is not None:
            raise EncoderError("The owned media launcher cannot be overridden")
        environment = child_environment(kwargs.pop("env", None))
        return subprocess.Popen([self.tool(name), *args], executable=self.launcher,
                                env=environment, **kwargs)

    def tool(self, name: str) -> str:
        return self._paths[name]

    def capture(self, name: str, args: list[str], timeout: float = 180,
                *, cancel_event: threading.Event | None = None) -> bytes:
        _check_cancelled(cancel_event)
        proc = None
        deadline = time.monotonic() + timeout
        try:
            proc = self.popen(name, args, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            while True:
                _check_cancelled(cancel_event)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise EncoderError(f"{name} inspection exceeded {timeout:g} seconds")
                try:
                    stdout, stderr = proc.communicate(timeout=min(.1, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
            _check_cancelled(cancel_event)
            if proc.returncode or stderr.strip():
                tail = stderr.decode("utf-8", "replace")[-1800:]
                raise EncoderError(f"{name} could not read this local media: {tail.strip()}")
            return stdout
        except OSError as exc:
            raise EncoderError(f"Cannot run {name}: {exc}") from None
        finally:
            if proc is not None:
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                proc.wait()
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        stream.close()

    def versions(self) -> dict:
        if self._versions is None:
            self._versions = {name: self.capture(name, ["-version"], 15).decode().splitlines()[0]
                              for name in ("ffmpeg", "ffprobe")}
        return dict(self._versions)


def _number(value, default=0.0) -> float:
    try:
        n = float(Fraction(str(value)))
        return n if math.isfinite(n) else default
    except (ValueError, ZeroDivisionError, TypeError):
        return default


def _fps_fraction(fps: float) -> Fraction:
    """Use the encoder's bounded rational rate for planning and checking too."""
    return Fraction(str(fps)).limit_denominator(1_000_000)


def _exact_fraction(value, description: str) -> Fraction:
    try:
        return Fraction(str(value))
    except (ValueError, ZeroDivisionError, TypeError):
        raise EncoderError(f"{description} is missing or invalid") from None


def _timestamp_ticks(value, description: str) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value):
        return int(value)
    raise EncoderError(f"{description} is missing or is not an integer timestamp")


def _decoded_video_timing(frames: list[dict], stream: dict) -> dict:
    timebase = _exact_fraction(stream.get("time_base"), "Video time base")
    if timebase <= 0:
        raise EncoderError("Video time base must be positive")
    ticks = [_timestamp_ticks(frame.get("best_effort_timestamp"), "Decoded video PTS") for frame in frames]
    if any(b <= a for a, b in zip(ticks, ticks[1:])):
        raise EncoderError("Decoded video timestamps do not increase")
    final_duration = _timestamp_ticks(frames[-1].get("duration", frames[-1].get("pkt_duration")),
                                      "Final decoded video frame duration")
    if final_duration <= 0:
        raise EncoderError("Final decoded video frame duration must be positive")
    timestamps = [tick * timebase for tick in ticks]
    deltas = [b - a for a, b in zip(timestamps, timestamps[1:])]
    tolerance = min(timebase, Fraction(1, 1000))
    lower = upper = None
    if deltas:
        lower = max(Fraction(0), max((timestamp - timestamps[0] - tolerance) / i
                                     for i, timestamp in enumerate(timestamps) if i))
        upper = min((timestamp - timestamps[0] + tolerance) / i
                    for i, timestamp in enumerate(timestamps) if i)
    constant = lower is not None and lower <= upper
    median_delta = sorted(deltas)[len(deltas) // 2] if deltas else final_duration * timebase
    eof = timestamps[-1] + final_duration * timebase
    return {"frame_count": len(frames), "time_base": str(timebase),
            "timestamps_start_ticks": ticks[0], "timestamps_end_ticks": ticks[-1],
            "final_frame_duration_ticks": final_duration,
            "timestamps_start_exact": str(timestamps[0]), "timestamps_end_exact": str(timestamps[-1]),
            "timeline_end_exact": str(eof), "decoded_duration_exact": str(eof - timestamps[0]),
            "period_lower_seconds": str(lower) if lower is not None else None,
            "period_upper_seconds": str(upper) if upper is not None else None,
            "grid_tolerance_seconds": str(tolerance), "cadence_tolerance_seconds": float(tolerance),
            "constant_fps": bool(constant),
            "measured_fps": float((len(frames) - 1) / (timestamps[-1] - timestamps[0])) if deltas else _number(stream.get("avg_frame_rate")),
            "timestamps_start": float(timestamps[0]), "timestamps_end": float(timestamps[-1]),
            "timeline_end": float(eof),
            "min_frame_delta": float(min(deltas)) if deltas else None,
            "max_frame_delta": float(max(deltas)) if deltas else None,
            "max_cadence_deviation": float(max((abs(delta - median_delta) for delta in deltas), default=0))}


def _fits_frame_grid(video: dict, rate: Fraction) -> bool:
    if not video.get("constant_fps"):
        return False
    try:
        return (Fraction(video["period_lower_seconds"]) <= 1 / rate
                <= Fraction(video["period_upper_seconds"]))
    except (KeyError, ValueError, ZeroDivisionError, TypeError):
        return False


def _ceil_fraction(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


def _round_nearest_away(value: Fraction) -> int:
    if value < 0:
        return -_round_nearest_away(-value)
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def _expected_video_timeline(video: dict, rate: Fraction, encode: bool) -> dict:
    first = _exact_fraction(video.get("timestamps_start_exact"), "Decoded video first PTS")
    end = _exact_fraction(video.get("timeline_end_exact"), "Decoded video EOF")
    if encode:
        first_tick, end_tick = _round_nearest_away(first * rate), _ceil_fraction(end * rate)
        count, first, end = end_tick - first_tick, first_tick / rate, end_tick / rate
    else:
        count = video["frame_count"]
    return {"expected_frame_count": count, "expected_video_start_seconds": str(first),
            "expected_video_end_seconds": str(end), "output_fps_exact": str(rate)}


def _proposed_audio_priming_window(audio: dict, video: dict, expected: dict,
                                  preset: Preset, audio_encode: bool) -> dict | None:
    """Recognize only a declared, contiguous first AAC block before zero."""
    try:
        initially_encoded = (audio["codec"] != "aac" or audio["sample_rate"] != preset.sample_rate
            or audio["channels"] != preset.channels or audio["bitrate"] < 128000
            or (audio["sample_peak_dbfs"] is not None and audio["sample_peak_dbfs"] > preset.max_peak_dbfs))
        if not audio_encode or not initially_encoded or audio["codec"] != "aac":
            return None
        declared, first_samples, source_rate = (audio.get("initial_padding_samples", 0),
                                                audio.get("first_frame_samples"), audio["sample_rate"])
        if (type(declared) is not int or not 0 < declared <= 2048
                or type(first_samples) is not int or not 0 < first_samples <= declared
                or type(source_rate) is not int or not 0 < source_rate <= 192000):
            return None
        start, end, decoded = (Fraction(audio[key]) for key in
                              ("timestamps_start_exact", "timeline_end_exact", "decoded_duration_exact"))
        quantum = Fraction(audio["time_base_exact"])
        second_start = Fraction(audio["second_frame_start_exact"])
        target_start = Fraction(expected["expected_video_start_seconds"])
        prefix = -start
        source_tolerance = max(1 / _fps_fraction(preset.fps), Fraction(2048, source_rate)) + Fraction(1, 500)
        target_tolerance = max(1 / _fps_fraction(preset.fps), Fraction(2048, preset.sample_rate)) + Fraction(1, 500)
        if (not 0 < quantum <= Fraction(1, 1000)
                or target_start != 0 or not 0 < prefix <= Fraction(declared, source_rate)
                or start != _round_nearest_away(-Fraction(first_samples, source_rate) / quantum) * quantum
                or second_start != 0 or abs(start + Fraction(first_samples, source_rate)) > quantum
                or prefix > target_tolerance
                or audio.get("decoded_sample_rates") != [source_rate]
                or Fraction(audio["max_timestamp_discontinuity_exact"]) > quantum
                or abs((end - start) - decoded) > quantum
                or not 0 < decoded <= MAX_SOURCE_SECONDS + Fraction(2048, source_rate)
                or abs(start - Fraction(video["timestamps_start_exact"])) > source_tolerance
                or abs(end - Fraction(video["timeline_end_exact"])) > source_tolerance
                or abs(decoded - Fraction(video["decoded_duration_exact"])) > source_tolerance):
            return None
        return {"kind": "declared_aac_priming_before_zero", "declared_initial_padding_samples": declared,
            "first_frame_samples": first_samples, "source_sample_rate": source_rate,
            "output_sample_rate": preset.sample_rate, "source_start_seconds": str(start),
            "source_time_base_seconds": str(quantum), "second_frame_start_seconds": str(second_start),
            "source_end_seconds": str(end), "decoded_duration_seconds": str(decoded),
            "presentation_start_seconds": "0", "leading_priming_seconds": str(prefix),
            "delivery_decoded_duration_seconds": str(decoded - prefix)}
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


def _approved_audio_priming_window(job: dict, preset: Preset) -> dict | None:
    """Require the exact frozen window whenever declared priming is used."""
    plan = job["plan"]
    frozen = plan.get("audio_priming_window")
    try:
        video, audio = job["inspection"]["video"], job["inspection"]["audio"]
        expected = _expected_video_timeline(video, _fps_fraction(preset.fps), plan["video_encode"])
        proposed = _proposed_audio_priming_window(audio, video, expected, preset, plan["audio_encode"])
        if proposed is None and frozen is None:
            return None
        if (not isinstance(frozen, dict) or proposed is None or frozen != proposed
                or any(plan.get(key) != value for key, value in expected.items())):
            raise ValueError("Declared AAC presentation window differs from its inspected source")
        return frozen
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError, EncoderError):
        raise EncoderError("The approved AAC priming presentation window is missing or invalid. Reinspect and approve this source again.") from None


def _approved_audio_tail_samples(job: dict, preset: Preset) -> int | None:
    """Bound a frozen silence goal against actual inspected source timing."""
    plan = job["plan"]
    padding = plan.get("audio_tail_padding")
    if padding is None:
        return None
    try:
        if not isinstance(padding, dict) or not plan["audio_encode"]:
            raise ValueError("Not an encoded silence-tail plan")
        video, audio = job["inspection"]["video"], job["inspection"]["audio"]
        rate = _fps_fraction(preset.fps)
        expected = _expected_video_timeline(video, rate, plan["video_encode"])
        if any(plan.get(key) != value for key, value in expected.items()):
            raise ValueError("Frozen video timeline differs from its inspected source")
        start = Fraction(audio["timestamps_start_exact"])
        end = Fraction(audio["timeline_end_exact"])
        decoded = Fraction(audio["decoded_duration_exact"])
        video_end = Fraction(video["timeline_end_exact"])
        video_duration = Fraction(video["decoded_duration_exact"])
        target_start = Fraction(expected["expected_video_start_seconds"])
        target_end = Fraction(expected["expected_video_end_seconds"])
        source_rate = audio["sample_rate"]
        if type(source_rate) is not int or not 0 < source_rate <= 192000:
            raise ValueError("Invalid source sample rate")
        if not 0 < video_duration <= MAX_SOURCE_SECONDS or not 0 < decoded <= MAX_SOURCE_SECONDS + Fraction(2048, source_rate):
            raise ValueError("Source duration is outside the campaign bound")
        if abs(start - target_start) > max(1 / rate, Fraction(2048, preset.sample_rate)) + Fraction(1, 500):
            raise ValueError("Silence padding cannot shift the source origin")
        if abs((end - start) - decoded) > Fraction(1, max(source_rate, preset.sample_rate)):
            raise ValueError("Silence padding cannot repair a source gap")
        whole_samples = padding["whole_samples_per_channel"]
        if type(whole_samples) is not int or whole_samples != _ceil_fraction((target_end - start) * preset.sample_rate):
            raise ValueError("Silence goal differs from the exact proposed endpoint")
        added = Fraction(whole_samples, preset.sample_rate) - decoded
        source_tolerance = max(1 / rate, Fraction(2048, source_rate)) + Fraction(1, 500)
        limit = source_tolerance + max(Fraction(0), target_end - video_end) + Fraction(1, preset.sample_rate)
        if not 0 < added <= limit or whole_samples > _ceil_fraction((MAX_SOURCE_SECONDS + 1 / rate + source_tolerance) * preset.sample_rate):
            raise ValueError("Silence goal exceeds the inspected source bound")
        if (type(padding["sample_rate"]) is not int or padding["sample_rate"] != preset.sample_rate
                or type(padding["additional_samples_per_channel"]) is not int
                or padding["additional_samples_per_channel"] != _ceil_fraction(added * preset.sample_rate)
                or Fraction(padding["seconds_exact"]) != added
                or Fraction(padding["source_start_seconds"]) != start
                or Fraction(padding["source_end_seconds"]) != end
                or Fraction(padding["target_end_seconds"]) != target_end):
            raise ValueError("Silence goal fields are inconsistent")
        return whole_samples
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError, EncoderError):
        raise EncoderError("The approved audio silence-tail plan is invalid or exceeds its bounded source timing. Reinspect and approve this source again.") from None


def inspect_media(path: Path, tools: LocalTools | None = None,
                  *, cancel_event: threading.Event | None = None,
                  _output_frame_allowance: float = 0.0) -> dict:
    _check_cancelled(cancel_event)
    # Public imports keep the 600-second source cap. Only postflight supplies
    # its already approved terminal-picture hold, still checked against the
    # exact frozen count/endpoints below.
    if not 0 <= _output_frame_allowance <= 1.002:
        raise EncoderError("Invalid output terminal-frame allowance")
    video_limit = MAX_SOURCE_SECONDS + _output_frame_allowance
    tools = tools or LocalTools()
    path = local_file(path)
    before_hash = sha256(path, cancel_event=cancel_event)
    raw = tools.capture("ffprobe", ["-v", "error", "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-threads", "2",
                                   "-show_streams", "-show_format", "-of", "json", str(path)], cancel_event=cancel_event)
    try:
        probe = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise EncoderError("ffprobe returned invalid inspection data") from None
    if not set(probe.get("format", {}).get("format_name", "").split(",")) & {"mov", "matroska", "webm"}:
        raise EncoderError("Import a self-contained MP4/MOV or Matroska/WebM media file; playlists and indirect references are unsupported")
    streams = probe.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    if not videos:
        raise EncoderError("No readable video stream. This release handles video campaign files.")
    v = videos[0]
    duration = _number(v.get("duration"), _number(probe.get("format", {}).get("duration")))
    if not 0 < duration <= video_limit:
        raise EncoderError("This campaign release inspects files from 0 to 600 seconds")
    width, height = int(v.get("width", 0)), int(v.get("height", 0))
    if not 0 < width <= 8192 or not 0 < height <= 8192:
        raise EncoderError("Unsupported video geometry (maximum 8192 pixels per side)")
    rotation = 0.0
    for side in v.get("side_data_list", []):
        if "rotation" in side:
            rotation = _number(side["rotation"]) % 360
    if not rotation:
        rotation = _number(v.get("tags", {}).get("rotate", 0)) % 360
    frame_raw = tools.capture("ffprobe", ["-v", "error", "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-threads", "2",
        "-select_streams", str(v["index"]), "-show_frames", "-show_entries",
        "frame=width,height,pix_fmt,sample_aspect_ratio,interlaced_frame,best_effort_timestamp,duration,pkt_duration",
        "-of", "json", str(path)], timeout=max(180, duration * 3), cancel_event=cancel_event)
    frames = json.loads(frame_raw).get("frames", [])
    if not frames:
        raise EncoderError("No frames could be decoded")
    timing = _decoded_video_timing(frames, v)
    actual_duration = float(Fraction(timing["decoded_duration_exact"]))
    if not 0 < actual_duration <= video_limit:
        raise EncoderError("Decoded video timeline exceeds the 600-second campaign limit and approved terminal hold")
    nominal_fps = _number(v.get("avg_frame_rate"), _number(v.get("r_frame_rate")))
    if any(not f.get("width") or not f.get("height") for f in frames):
        raise EncoderError("Decoded frame geometry is incomplete")
    geometry = sorted({(int(f["width"]), int(f["height"])) for f in frames})
    pixel_formats = sorted({f.get("pix_fmt") or "unknown" for f in frames})
    decoded_sars = sorted({str(f.get("sample_aspect_ratio") or "unknown") for f in frames})
    audio = None
    if audios:
        a = audios[0]
        channels, rate = int(a.get("channels", 0)), int(a.get("sample_rate", 0))
        if not 1 <= channels <= 8 or not 1 <= rate <= 192000:
            raise EncoderError("This release inspects one to eight audio channels at up to 192000 Hz")
        audio_duration = _number(a.get("duration"), _number(probe.get("format", {}).get("duration")))
        if audio_duration > video_limit + 2048 / rate + 0.002:
            raise EncoderError("Selected audio exceeds the 600-second campaign limit")
        audio = _inspect_audio(path, tools, duration, rate, channels, cancel_event=cancel_event,
                               _output_frame_allowance=_output_frame_allowance)
        audio.update({"codec": a.get("codec_name"), "sample_rate": int(a.get("sample_rate", 0)),
                      "index": int(a["index"]),
                      "initial_padding_samples": a.get("initial_padding", 0),
                      "channels": int(a.get("channels", 0)), "bitrate": int(a.get("bit_rate", 0)),
                      "duration": _number(a.get("duration"), duration), "start_time": _number(a.get("start_time")),
                      "decoded_pcm_duration": audio["decoded_sample_count"] / (rate * channels)})
        audio.update(_audio_timeline(path, tools, a, duration, cancel_event=cancel_event))
    if sha256(path, cancel_event=cancel_event) != before_hash:
        raise EncoderError("Source changed during inspection. Import it again after the writer finishes.")
    _check_cancelled(cancel_event)
    return {"schema_version": 1, "policy_version": INSPECTION_POLICY_VERSION,
            "name": path.name, "size_bytes": path.stat().st_size,
            "sha256": before_hash, "container": probe.get("format", {}).get("format_name", ""),
            "major_brand": probe.get("format", {}).get("tags", {}).get("major_brand", "").strip(),
            "duration": actual_duration, "container_duration": _number(probe.get("format", {}).get("duration")),
            "stream_counts": {t: sum(s.get("codec_type") == t for s in streams)
                              for t in ("video", "audio", "subtitle", "data", "attachment")},
            "stream_count": len(streams), "video": {"index": int(v["index"]), "codec": v.get("codec_name"), "width": width,
                "height": height, "display_width": height if round(rotation) % 180 else width,
                "display_height": width if round(rotation) % 180 else height, "rotation": rotation,
                "sample_aspect_ratio": v.get("sample_aspect_ratio", "1:1"), "pix_fmt": v.get("pix_fmt"),
                "nominal_fps": nominal_fps, "nominal_fps_exact": v.get("avg_frame_rate"),
                **timing,
                "decoded_geometry": [list(p) for p in geometry], "decoded_pixel_formats": pixel_formats,
                "decoded_sample_aspect_ratios": decoded_sars,
                "interlaced_frames": sum(bool(f.get("interlaced_frame")) for f in frames)},
            "audio": audio, "inspected_at": utc_now()}


def _audio_timeline(path: Path, tools: LocalTools, stream: dict, duration: float,
                    *, cancel_event: threading.Event | None = None) -> dict:
    """Measure decoded placement, including gaps; container duration is insufficient."""
    _check_cancelled(cancel_event)
    raw = tools.capture("ffprobe", ["-v", "error", "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-threads", "2",
        "-select_streams", str(stream["index"]), "-show_frames", "-show_entries",
        "frame=best_effort_timestamp,nb_samples,sample_rate", "-of", "json", str(path)],
        timeout=max(180, duration * 3), cancel_event=cancel_event)
    frames = json.loads(raw).get("frames", [])
    rate = int(stream.get("sample_rate", 0))
    timebase = _exact_fraction(stream.get("time_base"), "Audio time base")
    if not frames or rate <= 0 or timebase <= 0:
        raise EncoderError("Audio has no measurable decoded timeline")
    times, lengths, rates = [], [], set()
    for frame in frames:
        _check_cancelled(cancel_event)
        timestamp = _timestamp_ticks(frame.get("best_effort_timestamp"), "Decoded audio PTS") * timebase
        sample_rate = int(frame.get("sample_rate", rate))
        samples = int(frame.get("nb_samples", 0))
        if samples <= 0 or sample_rate <= 0:
            raise EncoderError("Decoded audio timestamps or sample counts are incomplete")
        times.append(timestamp)
        lengths.append(Fraction(samples, sample_rate))
        rates.add(sample_rate)
    if any(b <= a for a, b in zip(times, times[1:])):
        raise EncoderError("Decoded audio timestamps do not increase")
    discontinuity = max((abs(times[i + 1] - times[i] - lengths[i])
                         for i in range(len(times) - 1)), default=Fraction(0))
    return {"timestamps_start": float(times[0]), "timestamps_end": float(times[-1]),
            "timeline_end": float(times[-1] + lengths[-1]), "decoded_duration": float(sum(lengths)),
            "timestamps_start_exact": str(times[0]), "timeline_end_exact": str(times[-1] + lengths[-1]),
            "decoded_duration_exact": str(sum(lengths)), "decoded_sample_rates": sorted(rates),
            "max_timestamp_discontinuity": float(discontinuity),
            "max_timestamp_discontinuity_exact": str(discontinuity),
            "first_frame_samples": int(frames[0]["nb_samples"]), "time_base_exact": str(timebase),
            "second_frame_start_exact": str(times[1]) if len(times) > 1 else None,
            "decoded_frame_count": len(frames)}


def _inspect_audio(path: Path, tools: LocalTools, duration: float, sample_rate: int, channels: int,
                   *, cancel_event: threading.Event | None = None,
                   _output_frame_allowance: float = 0.0) -> dict:
    if not 0 <= _output_frame_allowance <= 1.002:
        raise EncoderError("Invalid output terminal-frame allowance")
    _check_cancelled(cancel_event)
    args = [tools.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror", "-threads", "2",
            "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn",
            "-threads", "2", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
    # Scan PCM incrementally; even the maximum input does not become a raw media export.
    proc = tools.popen("ffmpeg", args[1:], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors = []
    def drain_errors():
        for line in iter(proc.stderr.readline, b""):
            errors.append(line[-4000:])
            if len(errors) > 40:
                del errors[:20]
    error_reader = threading.Thread(target=drain_errors, daemon=True)
    error_reader.start()
    peak, count, near_full_scale, carry = 0.0, 0, 0, b""
    deadline = time.monotonic() + max(180, duration * 3)
    watchdog_stop = threading.Event()
    timed_out = threading.Event()

    def watch_activity():
        # The PCM reader can block inside read() when the exact owned decoder
        # stops producing bytes. A separate watcher kills that child so the
        # pipe reaches EOF, even if the child has been stopped with SIGSTOP.
        while not watchdog_stop.wait(.05):
            cancelled = cancel_event is not None and cancel_event.is_set()
            expired = time.monotonic() >= deadline
            if cancelled or expired:
                if expired:
                    timed_out.set()
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                return

    watchdog = threading.Thread(target=watch_activity, daemon=True)
    watchdog.start()

    def check_activity():
        _check_cancelled(cancel_event)
        if timed_out.is_set() or time.monotonic() >= deadline:
            raise EncoderError("Audio inspection timed out")

    try:
        while True:
            check_activity()
            chunk = proc.stdout.read(65536)
            check_activity()
            if not chunk:
                break
            data = carry + chunk
            cut = len(data) // 4 * 4
            samples = array.array("f")
            samples.frombytes(data[:cut])
            if sys.byteorder != "little":
                samples.byteswap()
            carry = data[cut:]
            for sample in samples:
                if not math.isfinite(sample):
                    raise EncoderError("Audio contains non-finite decoded samples")
                absolute = abs(sample)
                peak = max(peak, absolute)
                near_full_scale += absolute >= 0.999
            count += len(samples)
            if count > ((MAX_SOURCE_SECONDS + _output_frame_allowance) * sample_rate + 2048) * channels:
                raise EncoderError("Decoded audio exceeds the 600-second campaign sample budget")
        code = proc.wait(timeout=15)
        check_activity()
        error_reader.join(2)
        if code != 0 or carry or any(e.strip() for e in errors):
            detail = b"".join(errors).decode("utf-8", "replace")[-1000:]
            raise EncoderError("Audio could not be fully decoded: " + detail.strip())
        if not count:
            raise EncoderError("The audio stream contains no decoded samples")
    finally:
        watchdog_stop.set()
        if proc.poll() is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            proc.wait()
        watchdog.join(2)
        proc.stdout.close()
        error_reader.join(2)
        proc.stderr.close()
    return {"sample_peak": peak, "sample_peak_dbfs": 20 * math.log10(peak) if peak > 0 else None,
            "decoded_sample_count": count, "near_full_scale_samples": near_full_scale,
            "source_clipping_suspected": near_full_scale > 0, "measurement": "decoded sample peak, not true peak"}


def import_folder(folder: Path) -> list[Path]:
    folder = safe_directory(folder)
    found = []
    def unreadable_directory(error):
        raise EncoderError(f"Cannot inspect every source folder: {error}") from error
    for root, dirs, files in os.walk(folder, followlinks=False, onerror=unreadable_directory):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not (Path(root) / d).is_symlink())
        for name in sorted(files):
            p = Path(root) / name
            if p.suffix.lower() in MEDIA_EXTENSIONS and not p.is_symlink() and p.is_file():
                found.append(p)
                if len(found) > MAX_SOURCE_FILES:
                    raise EncoderError("Import at most 10,000 video sources in one campaign")
    return found


def _caption_index(folder: Path) -> dict[str, list[Path]]:
    """Index suffix-insensitive SRT names once per source directory."""
    result = {}
    for path in folder.iterdir():
        if path.suffix.lower() == ".srt":
            result.setdefault(path.stem, []).append(path)
    return result


def discover_caption(media: Path, index: dict | None = None) -> Path | None:
    candidates = (index if index is not None else _caption_index(media.parent)).get(media.stem, [])
    if len(candidates) > 1:
        raise EncoderError(f"Ambiguous caption sidecars for {media.name}: keep one matching basename with an SRT suffix")
    return candidates[0] if candidates else None


_STAMP = re.compile(r"^(\d{2,3}):([0-5]\d):([0-5]\d)[,.](\d{3})$")


def _parse_stamp(text: str) -> float:
    m = _STAMP.fullmatch(text.strip())
    if not m:
        raise EncoderError(f"Invalid SRT timestamp: {text[:40]}")
    h, m_, s, ms = map(int, m.groups())
    return h * 3600 + m_ * 60 + s + ms / 1000


def _stamp(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def _read_caption_bytes(path: Path) -> bytes:
    path = local_file(path)
    if path.stat().st_size > MAX_CAPTION_BYTES:
        raise EncoderError("SRT sidecar exceeds the 2 MiB campaign limit")
    with path.open("rb") as f:
        data = f.read(MAX_CAPTION_BYTES + 1)
    if len(data) > MAX_CAPTION_BYTES:
        raise EncoderError("SRT sidecar exceeds the 2 MiB campaign limit")
    return data


def parse_srt(path: Path) -> list[dict]:
    return _parse_srt_bytes(_read_caption_bytes(path))


def _parse_srt_bytes(data: bytes) -> list[dict]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise EncoderError("Caption sidecar must be UTF-8 SRT") from None
    if "\x00" in text or re.search(r"[\x01-\x08\x0b\x0c\x0e-\x1f]", text):
        raise EncoderError("Captions contain unsupported control characters")
    result = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].strip().isdigit() or " --> " not in lines[1]:
            raise EncoderError("Each SRT cue needs an index, timestamp line and text")
        timing = lines[1].split(" --> ")
        if len(timing) != 2:
            raise EncoderError("Invalid SRT timing line")
        start, end = map(_parse_stamp, timing)
        content = "\n".join(lines[2:]).strip()
        if not content or re.search(r"<[^>]*>|\{\\", content):
            raise EncoderError("This delivery contract requires plain, nonempty caption text")
        if end <= start:
            raise EncoderError("Caption end must follow its start")
        result.append({"index": len(result) + 1, "start": start, "end": end, "text": content})
    if not result:
        raise EncoderError("Required caption sidecar is empty")
    return result


def render_srt(cues: list[dict]) -> str:
    return "\n\n".join(f"{i}\n{_stamp(c['start'])} --> {_stamp(c['end'])}\n{c['text']}"
                       for i, c in enumerate(cues, 1)) + "\n"


def _same_caption_cues(actual: list[dict], approved: list[dict]) -> bool:
    # SRT carries integer milliseconds. Compare those units, not binary float
    # representations such as 3.5869999999999997 versus 3.587.
    def serialized(cues):
        return [(i, round(c["start"] * 1000), round(c["end"] * 1000), c["text"])
                for i, c in enumerate(cues, 1)]
    return serialized(actual) == serialized(approved)


def _validate_adjustments(data: dict) -> dict:
    if not isinstance(data, dict):
        raise EncoderError("Per-file adjustments must be a JSON object")
    allowed = {"caption_offset_ms", "trim_captions", "rotation_override", "rotation_confirmed",
               "accept_clipped", "caption_anchors", "caption_reference", "captions_reviewed",
               "caption_anchor_tolerance_seconds"}
    if set(data) - allowed:
        raise EncoderError("Unknown adjustments: " + ", ".join(sorted(set(data) - allowed)))
    result = dict(data)
    offset = result.get("caption_offset_ms", 0)
    if type(offset) is not int or abs(offset) > MAX_SOURCE_SECONDS * 1000:
        raise EncoderError("Caption offset must be an integer number of milliseconds within ten minutes")
    rotation = result.get("rotation_override")
    if rotation is not None and (type(rotation) is not int or rotation not in (0, 90, 180, 270)):
        raise EncoderError("Confirmed orientation must be 0, 90, 180 or 270 degrees")
    for k in ("trim_captions", "rotation_confirmed", "accept_clipped", "captions_reviewed"):
        if k in result and type(result[k]) is not bool:
            raise EncoderError(f"{k} must be boolean")
    anchors = result.get("caption_anchors", [])
    if not isinstance(anchors, list) or len(anchors) > 10000:
        raise EncoderError("Caption timing anchors must be a list of at most 10,000 cues")
    for a in anchors:
        if not isinstance(a, dict) or not isinstance(a.get("text"), str):
            raise EncoderError("A caption anchor needs text and start/end times")
        if not all(type(a.get(k)) in (int, float) and math.isfinite(a[k]) for k in ("start", "end")):
            raise EncoderError("Caption anchor times must be finite numbers")
        if a["start"] < 0 or a["end"] <= a["start"]:
            raise EncoderError("Caption anchor times must be ordered and nonnegative")
    tolerance = result.get("caption_anchor_tolerance_seconds", 0.08)
    if type(tolerance) not in (int, float) or not math.isfinite(tolerance) or not 0 <= tolerance <= 1:
        raise EncoderError("Caption anchor tolerance must be between zero and one second")
    if "caption_reference" in result and (not isinstance(result["caption_reference"], str)
                                           or len(result["caption_reference"]) > 1000):
        raise EncoderError("Caption reference must be a short text description")
    if anchors and not result.get("caption_reference"):
        raise EncoderError("Describe the approved timing reference for the caption anchors")
    return result


def caption_plan(path: Path | None, duration: float, adjustments: dict, required: bool = True) -> dict:
    result = {"source_sha256": None, "cues": [], "preview": [], "issues": [], "sync_status": "not_present"}
    def issue(severity, code, message):
        result["issues"].append({"severity": severity, "code": code, "message": message})
    if path is None or not path.is_file():
        if required:
            issue("blocker", "captions_missing", "Add a UTF-8 SRT sidecar with the same basename as this source")
        return result
    try:
        data = _read_caption_bytes(path)
        original = _parse_srt_bytes(data)
        result["source_sha256"] = hashlib.sha256(data).hexdigest()
    except (EncoderError, OSError) as exc:
        issue("blocker", "captions_invalid", str(exc))
        return result
    offset = adjustments.get("caption_offset_ms", 0) / 1000
    for before in original:
        cue = dict(before)
        cue["start"], cue["end"] = round(cue["start"] + offset, 6), round(cue["end"] + offset, 6)
        if adjustments.get("trim_captions"):
            cue["start"], cue["end"] = max(0, cue["start"]), min(duration, cue["end"])
        # SRT delivers whole milliseconds. Evaluate the exact cue timing that
        # will be written, including any fractional media-end boundary trim.
        cue["start"], cue["end"] = (round(cue[k] * 1000) / 1000 for k in ("start", "end"))
        if cue["start"] < -0.0005 or cue["end"] - duration > 0.001 + 1e-9 or cue["end"] <= cue["start"]:
            issue("blocker", "captions_bounds", f"Cue {cue['index']} falls outside 0–{duration:.3f}s. Select an offset/trim or edit the sidecar.")
        if result["cues"] and cue["start"] < result["cues"][-1]["end"] - 0.0005:
            issue("blocker", "captions_overlap", f"Cue {cue['index']} overlaps or precedes the previous cue")
        if not _same_caption_cues([before], [cue]):
            result["preview"].append({"index": cue["index"], "text": cue["text"],
                                      "before": [before["start"], before["end"]],
                                      "after": [cue["start"], cue["end"]]})
        result["cues"].append(cue)
    anchors = adjustments.get("caption_anchors", [])
    if anchors:
        checked, mismatches, covered = 0, [], set()
        tolerance = adjustments.get("caption_anchor_tolerance_seconds", 0.08)
        for anchor in anchors:
            matches = [c for c in result["cues"] if c["text"] == anchor["text"]]
            if len(matches) != 1:
                mismatches.append(f"Expected one cue for {anchor['text'][:60]!r}")
                continue
            cue = matches[0]
            covered.add(cue["index"])
            if max(abs(cue[k] - anchor[k]) for k in ("start", "end")) > tolerance + 1e-9:
                mismatches.append(f"Cue {cue['index']} differs from its approved timing anchor by more than {tolerance:.3f}s")
            checked += 1
        for message in mismatches:
            issue("blocker", "caption_anchor_drift", message)
        result["sync_status"] = "reference_match" if not mismatches else "reference_mismatch"
        result["anchors_checked"] = checked
        result["reference"] = adjustments["caption_reference"]
        if len(covered) != len(result["cues"]):
            issue("warning", "unanchored_captions", "Some caption cues have no approved timing anchor; review their semantic sync")
            result["sync_status"] = "partial_reference_match" if not mismatches else "reference_mismatch"
    elif adjustments.get("captions_reviewed"):
        result["sync_status"] = "operator_reviewed"
        issue("warning", "caption_manual_review", "Caption sync was marked reviewed by the operator; no automatic semantic test was performed")
    else:
        result["sync_status"] = "unverified"
        issue("warning", "caption_sync_unverified", "Caption bounds can be checked. Semantic sync needs an approved timing reference or visual review.")
    if adjustments.get("trim_captions") and result["preview"]:
        issue("warning", "caption_trim_selected", "Caption boundary trimming is explicitly selected; review the before/after cue table")
    return result


def plan_file(info: dict, preset: Preset, caption_path: Path | None = None, adjustments: dict | None = None) -> dict:
    adj = _validate_adjustments(adjustments or {})
    issues, fixes = [], []
    def issue(severity, code, message):
        issues.append({"severity": severity, "code": code, "message": message})
    if "error" in info:
        return {"ready": False, "method": "blocked", "issues": [{"severity": "blocker", "code": "unreadable", "message": info["error"]}],
                "fixes": [], "caption": {}, "video_encode": False, "audio_encode": False}
    v, a = info["video"], info["audio"]
    duration = info["duration"]
    target_duration = preset.duration_seconds if preset.duration_seconds is not None else duration
    if len(v.get("decoded_geometry", [])) > 1:
        issue("blocker", "changing_source_geometry", "Decoded frame geometry changes during this file. Split it into clips with consistent geometry before import; a single scale setting could distort the picture.")
    if len(v.get("decoded_sample_aspect_ratios", [])) > 1:
        issue("blocker", "changing_source_pixel_aspect", "Decoded sample aspect ratio changes during this file. Split it into clips with a consistent pixel aspect before import.")
    if abs(v["timestamps_start"]) > 0.002:
        issue("blocker", "video_timeline_origin", "Decoded video does not begin at zero. Align the source and its captions explicitly before re-importing.")
    if not preset.min_duration - 0.001 <= duration <= preset.max_duration + 0.001:
        issue("blocker", "duration_bounds", f"Source {duration:.3f}s is outside the preset duration bounds")
    if abs(duration - target_duration) > 1 / preset.fps + 0.002:
        issue("blocker", "duration_exact", f"Source is {duration:.3f}s; preset requires {target_duration:.3f}s. Edit the preset or trim the source separately.")
    rotation = adj.get("rotation_override")
    if rotation is None:
        rotation = round(v["rotation"]) % 360
        if rotation and not adj.get("rotation_confirmed"):
            issue("blocker", "rotation_confirmation", "Rotation metadata is present. Confirm the upright orientation in the preview.")
    if rotation not in (0, 90, 180, 270):
        issue("blocker", "rotation_unsupported", "This release supports quarter-turn rotations only")
    display_w, display_h = (v["height"], v["width"]) if rotation % 180 else (v["width"], v["height"])
    video_encode = v["codec"] != "h264" or v["pix_fmt"] != "yuv420p"
    if v["codec"] != "h264":
        fixes.append(f"Re-encode video from {v['codec']} to H.264")
    if v["pix_fmt"] != "yuv420p":
        fixes.append(f"Convert video pixel format from {v['pix_fmt']} to 8-bit yuv420p (4:2:0)")
    if (display_w, display_h) != (preset.width, preset.height) or v["sample_aspect_ratio"] != "1:1":
        video_encode = True
        fixes.append(f"Scale to fit {preset.width}×{preset.height} and {'pad without cropping' if preset.fit == 'pad' else 'crop edges (selected)'}")
        if display_w < preset.width or display_h < preset.height:
            issue("warning", "upscale", "This destination requires upscaling. Check sharpness in the preview.")
    if rotation or v["rotation"] or adj.get("rotation_override") is not None:
        if rotation or (display_w, display_h) != (preset.width, preset.height):
            video_encode = True
        fixes.append(f"Use confirmed {rotation}° orientation and write zero rotation metadata")
    rate = _fps_fraction(preset.fps)
    if not _fits_frame_grid(v, rate):
        video_encode = True
        fixes.append(f"Convert decoded frame cadence to constant {preset.fps:g} fps")
        fixes.append("Keep the complete source timeline; hold the final picture for less than one output frame if needed")
    if v["interlaced_frames"]:
        video_encode = True
        fixes.append("Deinterlace to progressive frames")
    if video_encode and rotation in (0, 90, 180, 270):
        try:
            video_filter({"rotation": rotation}, preset, info)
        except EncoderError as exc:
            issue("blocker", "video_transform_unavailable", str(exc))
    try:
        expected_timing = _expected_video_timeline(v, rate, video_encode)
    except EncoderError as exc:
        expected_timing = {}
        issue("blocker", "video_timing_unavailable", str(exc))
    else:
        if expected_timing["expected_frame_count"] < 2:
            issue("blocker", "insufficient_output_frames", "This export would contain fewer than two pictures, so its constant cadence cannot be measured. Choose a higher frame rate or a longer source.")
    audio_encode, gain_db, audio_channel_mix = False, 0.0, "preserve"
    audio_tail_padding = None
    audio_priming_window = None
    if a is None:
        issue("blocker", "audio_missing", "This delivery preset requires an audio stream. Add approved audio before export.")
    else:
        if a["channels"] > 2:
            issue("blocker", "audio_channel_layout", "This delivery workflow converts mono and stereo sources. Supply an approved mono or stereo mix before export; surround channels are not downmixed automatically.")
        elif a["channels"] == 2 and preset.channels == 1:
            audio_channel_mix = "average_stereo_to_mono"
            fixes.append("Average left and right equally to mono before peak attenuation; review the resulting mix")
        elif a["channels"] == 1 and preset.channels == 2:
            audio_channel_mix = "duplicate_mono_to_stereo"
            fixes.append("Duplicate mono into left and right without raising either channel's level")
        timing_tolerance = max(1 / preset.fps, 2048 / max(1, a["sample_rate"])) + 0.002
        audio_start = a.get("timestamps_start", a["start_time"])
        audio_end = a.get("timeline_end", a["start_time"] + a["duration"])
        video_end = v.get("timeline_end", v["timestamps_start"] + duration)
        source_timing_valid = True
        if abs(audio_start - v["timestamps_start"]) > timing_tolerance:
            source_timing_valid = False
            issue("blocker", "audio_video_start", "Decoded audio and video start at different times. Align the source explicitly; export will not silently shift either stream.")
        if (abs(audio_end - video_end) > timing_tolerance
                or abs(a.get("decoded_duration", a["duration"]) - duration) > timing_tolerance):
            source_timing_valid = False
            issue("blocker", "audio_video_coverage", "Decoded audio does not cover the video timeline within one video frame or two AAC packets. Repair the source before export.")
        if a.get("max_timestamp_discontinuity", 0) > timing_tolerance:
            source_timing_valid = False
            issue("blocker", "audio_timestamp_gap", "Decoded audio has a timestamp gap or overlap. Repair its timeline before export.")
        if a["source_clipping_suspected"]:
            issue("warning", "source_clipping", "Source audio reaches full scale. Lowering its peak cannot restore clipped detail.")
            if not adj.get("accept_clipped"):
                issue("blocker", "clipping_acknowledgement", "Replace the clipped audio, or explicitly accept the retained source-quality warning")
        if a["codec"] != "aac" or a["sample_rate"] != preset.sample_rate or a["channels"] != preset.channels or a["bitrate"] < 128000:
            audio_encode = True
            fixes.append(f"Encode AAC {preset.channels} channel(s), {preset.sample_rate} Hz, {preset.audio_bitrate // 1000} kb/s")
        peak = a["sample_peak_dbfs"]
        if peak is not None and peak > preset.max_peak_dbfs:
            audio_encode = True
        if expected_timing:
            # Source coverage alone is insufficient: the final-picture hold
            # can extend the video, and a new sample rate changes AAC's packet
            # allowance. Freeze any necessary silence as an approved transform.
            output_start = Fraction(expected_timing["expected_video_start_seconds"])
            output_end = Fraction(expected_timing["expected_video_end_seconds"])
            start = _exact_fraction(a.get("timestamps_start_exact", str(audio_start)), "Decoded audio start")
            end = _exact_fraction(a.get("timeline_end_exact", str(audio_end)), "Decoded audio EOF")
            decoded = _exact_fraction(a.get("decoded_duration_exact", str(a.get("decoded_duration", a["duration"]))), "Decoded audio duration")
            audio_priming_window = _proposed_audio_priming_window(a, v, expected_timing, preset, audio_encode)
            delivery_decoded = decoded
            if audio_priming_window is not None:
                delivery_decoded = Fraction(audio_priming_window["delivery_decoded_duration_seconds"])
                fixes.append(f"Honor the declared AAC priming presentation window: {float(-start) * 1000:.3f} ms before zero. Preserve source timestamps; verify the delivered audio interval.")
                issue("warning", "aac_priming_window", "The first decoded AAC block is declared encoder priming before zero. Review the proposed presentation window before approving export.")
            output_tolerance = max(1 / rate, Fraction(2048, preset.sample_rate)) + Fraction(1, 500)
            target_timing_valid = source_timing_valid
            if abs(start - output_start) > output_tolerance:
                target_timing_valid = False
                issue("blocker", "audio_delivery_start", "Decoded audio starts outside the proposed delivery timing allowance. Align the source explicitly before export.")
            if a.get("max_timestamp_discontinuity", 0) > float(output_tolerance):
                target_timing_valid = False
                issue("blocker", "audio_delivery_gap", "Decoded audio has a gap or overlap outside the proposed delivery timing allowance. Repair its timeline before export.")
            if end - output_end > output_tolerance or delivery_decoded - (output_end - output_start) > output_tolerance:
                issue("blocker", "audio_delivery_coverage", "Decoded audio extends beyond the proposed delivery timeline. Repair the source separately; export will not trim audio content.")
            elif (output_end - end > output_tolerance
                    or (output_end - output_start) - delivery_decoded > output_tolerance):
                contiguous = abs((end - start) - decoded) <= Fraction(1, max(a["sample_rate"], preset.sample_rate))
                whole_samples = _ceil_fraction((output_end - start) * preset.sample_rate)
                padding = Fraction(whole_samples, preset.sample_rate) - decoded
                hold = max(Fraction(0), output_end - Fraction(v.get("timeline_end_exact", str(video_end))))
                padding_limit = Fraction(str(timing_tolerance)) + hold + Fraction(1, preset.sample_rate)
                if target_timing_valid and contiguous and 0 < padding <= padding_limit:
                    audio_tail_padding = {"whole_samples_per_channel": whole_samples,
                        "additional_samples_per_channel": _ceil_fraction(padding * preset.sample_rate),
                        "seconds_exact": str(padding), "sample_rate": preset.sample_rate,
                        "source_start_seconds": str(start), "source_end_seconds": str(end),
                        "target_end_seconds": str(output_end)}
                    if not audio_encode:
                        fixes.append(f"Encode AAC {preset.channels} channel(s), {preset.sample_rate} Hz, {preset.audio_bitrate // 1000} kb/s")
                    audio_encode = True
                    fixes.append(f"Append {float(padding) * 1000:.3f} ms of silence to the audio tail to cover the proposed {float(output_end):.6f}s video endpoint")
                    issue("warning", "audio_tail_padding", "The proposed delivery needs a short silence tail. Review its duration in the fixes before approving export.")
                elif source_timing_valid:
                    issue("blocker", "audio_delivery_coverage", "Decoded audio cannot cover the proposed delivery timeline with a bounded silence tail. Repair the source before export.")
        if audio_encode and peak is not None:
            # Resampling and AAC can overshoot even if the source is below
            # the ceiling. Reserve initial headroom for every encoded stream.
            gain_db = min(0.0, preset.max_peak_dbfs - peak - 1.0)
        if gain_db < 0:
            fixes.append(f"Attenuate audio {gain_db:.2f} dB, then measure the decoded output peak")
        if audio_encode:
            fixes.append(f"Measure encoded AAC; if its peak alone fails, apply up to {AUDIO_MAX_EXTRA_ATTENUATION_DB:g} dB additional attenuation in at most {AUDIO_MAX_PEAK_CORRECTIONS} checks, preserving the encoded video")
    extras = info["stream_count"] != 2
    if extras:
        fixes.append("Map the first video and audio streams only; omit other streams")
        issue("warning", "extra_streams", "Extra streams will not be delivered. Confirm that the selected first audio/video streams are correct.")
    if info.get("caption_discovery_error"):
        caption = {"source_sha256": None, "cues": [], "preview": [], "sync_status": "unverified",
                   "issues": [{"severity": "blocker", "code": "caption_discovery", "message": info["caption_discovery_error"]}]}
    else:
        caption = caption_plan(caption_path, target_duration, adj, preset.require_captions)
    issues.extend(caption["issues"])
    if caption["preview"]:
        fixes.append(f"Apply {adj.get('caption_offset_ms', 0):+d} ms caption offset" + (" and selected boundary trim" if adj.get("trim_captions") else ""))
    brand = info.get("major_brand", "")
    is_mp4 = "mp4" in info["container"].split(",") and (brand.startswith("iso") or brand in ("mp41", "mp42", "avc1", "M4V", "dash"))
    metadata_change = bool(v["rotation"]) or adj.get("rotation_override") is not None
    method = "transcode" if video_encode or audio_encode else ("remux" if extras or metadata_change or not is_mp4 else "copy")
    if method == "copy" and not preset.min_bytes <= info["size_bytes"] <= preset.max_bytes:
        issue("blocker", "unchanged_size_bounds", "The unchanged file is outside this preset's size bounds. Change the delivery contract or choose a separate approved compression target.")
    if method == "copy":
        fixes.insert(0, "Keep the media bytes unchanged; copy the original file")
    elif not video_encode:
        fixes.insert(0, "Stream-copy the compatible video without re-encoding")
    if a is not None and not audio_encode and method != "copy":
        fixes.append("Stream-copy the compatible audio without re-encoding")
    return {"ready": not any(i["severity"] == "blocker" for i in issues), "method": method,
            "issues": issues, "fixes": fixes, "caption": caption, "video_encode": video_encode,
            "audio_encode": audio_encode, "audio_gain_db": gain_db, "audio_channel_mix": audio_channel_mix,
            "audio_tail_padding": audio_tail_padding,
            "audio_priming_window": audio_priming_window,
            "audio_max_extra_attenuation_db": AUDIO_MAX_EXTRA_ATTENUATION_DB if audio_encode else 0.0,
            "audio_max_peak_corrections": AUDIO_MAX_PEAK_CORRECTIONS if audio_encode else 0,
            "rotation": rotation,
            "duration": target_duration, "output_geometry": [preset.width, preset.height], "output_fps": preset.fps,
            "source_video": {k: v[k] for k in ("width", "height", "sample_aspect_ratio", "interlaced_frames")},
            **expected_timing}


def _serialized_queue_operation(method):
    """Reserve the queue operation without blocking a native cancel callback."""
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._operation():
            return method(self, *args, **kwargs)
    return call


class EncoderSession:
    """A local project with one writer, frozen job settings and immutable outputs."""

    def __init__(self, project_dir: Path, tools: LocalTools | None = None):
        self.project_dir = safe_directory(project_dir, create=True)
        self.tools = tools or LocalTools()
        self.state_dir = safe_directory(self.project_dir / ".magic-encoder", create=True)
        self.delivery_dir = safe_directory(self.project_dir / "delivery", create=True)
        self.staging_dir = safe_directory(self.state_dir / "staging", create=True)
        self.database = self.state_dir / "queue.sqlite3"
        manifest_path = self.delivery_dir / "manifest.json"
        if not self.database.exists() and (manifest_path.exists() or manifest_path.is_symlink()):
            raise EncoderError("This destination already contains a delivery manifest. Choose an empty project folder; existing files are preserved.")
        self._closed = False
        self._mutex = threading.RLock()
        self._running_mutex = threading.Lock()
        self._cancel_events: dict[str, threading.Event] = {}
        self._stop = threading.Event()
        self._owner = (self.state_dir / "owner.lock").open("a+b")
        try:
            if os.name == "posix":
                import fcntl
                fcntl.flock(self._owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                if self._owner.tell() == 0:
                    self._owner.write(b"0")
                    self._owner.flush()
                self._owner.seek(0)
                msvcrt.locking(self._owner.fileno(), msvcrt.LK_NBLCK, 1)
        except (OSError, BlockingIOError):
            self._owner.close()
            raise EncoderError("This project is already open in another Magic Encoder process") from None
        try:
            if self.database.is_symlink():
                raise EncoderError("Queue database cannot be a symbolic link")
            with self._db() as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=FULL")
                db.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, position INTEGER NOT NULL, payload TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at TEXT NOT NULL, job_id TEXT, action TEXT NOT NULL, detail TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            self._recover()
        except BaseException:
            self._owner.close()
            raise

    @contextmanager
    def _db(self):
        if self._closed:
            raise EncoderError("This project is closed")
        db = sqlite3.connect(self.database, timeout=30)
        try:
            db.execute("PRAGMA synchronous=FULL")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _record(self, action: str, job_id: str | None = None, detail="") -> None:
        with self._mutex, self._db() as db:
            db.execute("INSERT INTO events (at, job_id, action, detail) VALUES (?,?,?,?)",
                       (utc_now(), job_id, action, str(detail)[:2000]))

    def _save(self, job: dict) -> None:
        job["updated_at"] = utc_now()
        with self._mutex, self._db() as db:
            db.execute("UPDATE jobs SET payload=? WHERE id=?", (canonical(job), job["id"]))

    def _get(self, job_id: str) -> dict:
        with self._mutex, self._db() as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise EncoderError("Queue item does not exist")
        return json.loads(row[0])

    def jobs(self) -> list[dict]:
        with self._mutex, self._db() as db:
            rows = db.execute("SELECT payload FROM jobs ORDER BY position,id").fetchall()
        return [json.loads(row[0]) for row in rows]

    @contextmanager
    def _operation(self):
        if not self._running_mutex.acquire(blocking=False):
            raise EncoderError("Wait for the current queue operation to finish")
        try:
            if self._closed:
                raise EncoderError("This project is closed")
            yield
        finally:
            self._running_mutex.release()

    @staticmethod
    def _current_plan(info, preset, caption, adjustments):
        plan = plan_file(info, preset, caption, adjustments)
        if info.get("policy_version") != INSPECTION_POLICY_VERSION:
            plan["ready"] = False
            plan["issues"].append({"severity": "blocker", "code": "inspection_policy",
                "message": "This saved inspection uses an older checking policy. Reinspect this row and approve the refreshed plan before export."})
        return plan

    def _read_committed_receipt(self, job, *, directory=None, require_saved=True) -> dict:
        """Validate transaction identity without renewing a saved decode observation."""
        try:
            relative = self._saved_output_relative(job)
            directory = safe_directory(Path(directory)) if directory is not None else self._output_path(job).parent
            directory = safe_directory(directory)
            media = directory / relative.name
            sidecar = media.with_suffix(".srt")
            receipt_path = directory / "receipt.json"
            data = _read_artifact_json(receipt_path)
            digest_pattern = r"[a-f0-9]{64}"
            if data.get("job_id") != job["id"] or data.get("source_sha256") != job["inspection"].get("sha256"):
                raise EncoderError("Receipt job or source identity differs from the frozen queue item")
            if not isinstance(data.get("source_sha256"), str) or not re.fullmatch(digest_pattern, data["source_sha256"]):
                raise EncoderError("Receipt source identity is missing or invalid")
            output_hash = data.get("output_sha256")
            if not isinstance(output_hash, str) or not re.fullmatch(digest_pattern, output_hash):
                raise EncoderError("Receipt media hash is missing or invalid")
            if _artifact_sha256(media) != output_hash:
                raise EncoderError("Committed media is missing or changed from its receipt")
            verification = data.get("verification")
            if (not isinstance(verification, dict) or verification.get("ok") is not True
                    or verification.get("failures") != []
                    or (verification.get("observed") or {}).get("sha256") != output_hash):
                raise EncoderError("Receipt lacks a passing checked identity for the actual media")
            approved_cues = job["plan"]["caption"].get("cues", [])
            if not _same_caption_cues((verification.get("captions") or {}).get("cues", []), approved_cues):
                raise EncoderError("Receipt captions differ from the frozen approved cues")
            caption_hash = data.get("caption_sha256")
            if approved_cues:
                if (not isinstance(caption_hash, str) or not re.fullmatch(digest_pattern, caption_hash)
                        or _artifact_sha256(sidecar) != caption_hash):
                    raise EncoderError("Committed captions are missing or changed from their receipt")
                if not _same_caption_cues(parse_srt(local_file(sidecar)), approved_cues):
                    raise EncoderError("Committed caption cues differ from the frozen approved plan")
            elif caption_hash is not None:
                raise EncoderError("Receipt declares captions absent from the approved plan")
            completed = data.get("completed_at")
            if not isinstance(completed, str) or datetime.fromisoformat(completed).tzinfo is None:
                raise EncoderError("Receipt completion identity is missing or invalid")
            if "format_version" in data and (type(data["format_version"]) is not int or data["format_version"] != 1):
                raise EncoderError("Unknown delivery receipt format")
            if "output_name" in data and data["output_name"] != relative.name:
                raise EncoderError("Receipt output filename differs from the approved destination")
            if "approval_fingerprint" in data and data["approval_fingerprint"] != job.get("approval_fingerprint"):
                raise EncoderError("Receipt approval differs from the frozen queue plan")
            if require_saved:
                if (job.get("output_sha256") != output_hash or job.get("caption_sha256") != caption_hash
                        or job.get("completed_at") != completed):
                    raise EncoderError("Receipt does not match the committed identities saved in the queue")
                # New commits freeze the whole receipt. Earlier valid projects
                # retain their existing media/caption/completion identities.
                saved_receipt_hash = job.get("receipt_sha256")
                if saved_receipt_hash is not None and _artifact_sha256(receipt_path) != saved_receipt_hash:
                    raise EncoderError("Delivery receipt changed after its committed identity was saved")
            return data
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
            raise EncoderError(f"Cannot validate the committed delivery receipt: {exc}") from None

    def _integrity_failure(self, job, error):
        message = "Committed output integrity check failed: " + str(error)
        job.update(status="failed", error=message, progress=0.0,
                   verification={"ok": False, "failures": [message], "integrity_checked_at": utc_now()})
        self._save(job)
        self._record("committed_integrity_failed", job["id"], message)

    def _recover(self):
        for job in self.jobs():
            if job["status"] == "inspecting":
                job.update(status="blocked", progress=0.0, approved=False, error=None,
                           needs_reinspection=True, interrupted_at=utc_now())
                job.pop("approval_fingerprint", None)
                job.pop("approved_at", None)
                job["plan"]["ready"] = False
                job["plan"]["issues"] = [issue for issue in job["plan"]["issues"] if issue["code"] != "inspection_interrupted"]
                job["plan"]["issues"].append({"severity": "blocker", "code": "inspection_interrupted",
                    "message": "Source reinspection was interrupted before its new facts were saved. Reinspect this row again and approve the refreshed plan."})
                self._save(job)
                self._record("interrupted_inspection_blocked", job["id"], "Previous source facts retained; explicit reinspection required")
            if job["status"] == "complete":
                try:
                    self._read_committed_receipt(job)
                except EncoderError as exc:
                    self._integrity_failure(job, exc)
                    continue
                else:
                    # No save, timestamp renewal or artifact rewrite on reopen.
                    continue
            if job["status"] == "committing":
                try:
                    data = self._read_committed_receipt(job)
                except EncoderError as exc:
                    try:
                        occupied = os.path.lexists(self.delivery_dir / self._saved_output_relative(job).parent)
                    except (EncoderError, OSError):
                        occupied = True
                    if occupied:
                        self._integrity_failure(job, exc)
                        continue
                else:
                    job.update(status="complete", progress=1.0, error=None)
                    self._save(job)
                    self._record("recovered_atomic_commit", job["id"])
                    continue
            if job["status"] in ("running", "checking", "committing"):
                job.update(status="pending", progress=0.0, error=None, interrupted_at=utc_now())
                self._save(job)
                self._record("interrupted_job_pending", job["id"], "Source and saved approval will be revalidated before resuming")
            if job["status"] != "complete" and job["inspection"].get("policy_version") != INSPECTION_POLICY_VERSION:
                job["plan"]["ready"] = False
                job["plan"]["issues"] = [issue for issue in job["plan"]["issues"] if issue["code"] != "inspection_policy"]
                job["plan"]["issues"].append({"severity": "blocker", "code": "inspection_policy",
                    "message": "Reinspect this row under the current checking policy and approve its refreshed plan."})
                job.update(approved=False, status="blocked", progress=0.0, needs_reinspection=True)
                job.pop("approval_fingerprint", None)
                job.pop("approved_at", None)
                self._save(job)
                self._record("inspection_refresh_required", job["id"], str(job["inspection"].get("policy_version")))
        # Staging files are solely generated, never a final output. Retain them
        # until retry begins, when a matching job receipt proves their role.

    @_serialized_queue_operation
    def import_folder(self, source_folder: Path, presets: list[Preset], adjustments: dict | None = None,
                      on_event: Callable | None = None) -> list[dict]:
        source = safe_directory(source_folder)
        if self.project_dir == source or self.project_dir.is_relative_to(source) or source.is_relative_to(self.project_dir):
            raise EncoderError("Choose a project folder outside the source tree to preserve originals and avoid recursive imports")
        if not presets or len({p.id for p in presets}) != len(presets):
            raise EncoderError("Select at least one preset, with a distinct ID for each destination")
        if len(presets) > 16:
            raise EncoderError("Select at most 16 destinations in one campaign")
        adjustments = {} if adjustments is None else adjustments
        if not isinstance(adjustments, dict):
            raise EncoderError("Adjustments must map relative source names to JSON objects")
        paths = import_folder(source)
        validated = {path.relative_to(source).as_posix():
                     _validate_adjustments(adjustments.get(path.relative_to(source).as_posix(), {}))
                     for path in paths}
        if not paths:
            self._record("empty_import", detail="No supported regular local video files; symbolic links are ignored")
            return []
        created = []
        old_jobs = self.jobs()
        existing = {(j["source_path"], canonical(j["preset"])): j for j in old_jobs}
        position = len(old_jobs)
        caption_indexes = {}
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES ('source_folder',?)", (str(source),))
        for index, path in enumerate(paths):
            relative = path.relative_to(source).as_posix()
            adj = validated[relative]
            if on_event:
                on_event({"status": "inspecting", "progress": index / len(paths), "message": path.name})
            try:
                info = inspect_media(path, self.tools)
            except (EncoderError, OSError) as exc:
                try:
                    failed_hash = sha256(path)
                except OSError:
                    failed_hash = None
                info = {"error": str(exc), "name": path.name, "sha256": failed_hash,
                        "policy_version": INSPECTION_POLICY_VERSION}
            try:
                if path.parent not in caption_indexes:
                    caption_indexes[path.parent] = _caption_index(path.parent)
                caption = discover_caption(path, caption_indexes[path.parent])
            except (EncoderError, OSError) as exc:
                caption = None
                info["caption_discovery_error"] = str(exc)
            for preset in presets:
                old = existing.get((str(path), canonical(preset.to_dict())))
                try:
                    caption_hash = sha256(local_file(caption)) if caption else None
                except (EncoderError, OSError):
                    caption_hash = None
                if (old and old["inspection"].get("sha256") == info.get("sha256")
                        and old["inspection"].get("caption_discovery_error") == info.get("caption_discovery_error")
                        and old["plan"]["caption"].get("source_sha256") == caption_hash
                        and old["inspection"].get("policy_version") == INSPECTION_POLICY_VERSION
                        and canonical(old["adjustments"]) == canonical(adj)):
                    if (old["status"] != "complete" and caption is not None and caption_hash
                            and old.get("caption_path") != str(caption)):
                        old["caption_path"] = str(caption)
                        self._save(old)
                        self._record("caption_path_refreshed", old["id"],
                                     "Same approved caption bytes found under the current sidecar filename")
                    created.append(old)
                    continue
                plan = self._current_plan(info, preset, caption, adj)
                identity = canonical({"source": str(path), "sha": info.get("sha256"), "preset": preset.to_dict(),
                                      "caption_sha": plan["caption"].get("source_sha256"), "nonce": uuid.uuid4().hex})
                job_id = hashlib.sha256(identity.encode()).hexdigest()[:20]
                stem = re.sub(r"[^\w.-]+", "_", path.stem, flags=re.UNICODE).strip("._").encode("utf-8")[:64].decode("utf-8", "ignore") or "clip"
                relative_output = Path(preset.id) / (stem + "-" + job_id) / (stem + ".mp4")
                job = {"id": job_id, "source_name": path.name, "source_path": str(path), "source_relative": relative,
                       "caption_path": str(caption) if caption else None, "target": preset.id, "preset": preset.to_dict(),
                       "inspection": info, "adjustments": adj, "plan": plan, "approved": False,
                       "status": "pending" if plan["ready"] else "blocked", "progress": 0.0,
                       "output": str(self.delivery_dir / relative_output), "output_relative": relative_output.as_posix(),
                       "error": None, "attempt": 0, "created_at": utc_now(), "updated_at": utc_now()}
                with self._mutex, self._db() as db:
                    db.execute("INSERT INTO jobs VALUES (?,?,?)", (job_id, position, canonical(job)))
                position += 1
                created.append(job)
                self._record("imported", job_id, plan["method"])
        return created

    @staticmethod
    def _editable(job):
        if job["status"] not in ("pending", "blocked", "cancelled", "failed"):
            raise EncoderError("Only pending, blocked, cancelled or failed items can be edited")

    def _fresh_caption(self, job):
        try:
            caption = discover_caption(Path(job["source_path"]))
            job["inspection"].pop("caption_discovery_error", None)
        except (EncoderError, OSError) as exc:
            caption = None
            job["inspection"]["caption_discovery_error"] = str(exc)
        job["caption_path"] = str(caption) if caption else None
        return caption

    def _saved_output_relative(self, job):
        value = job.get("output_relative")
        if not isinstance(value, str):
            raise EncoderError("Unsafe saved output path")
        relative = Path(value)
        if (relative.is_absolute() or len(relative.parts) != 3 or ".." in relative.parts
                or relative.as_posix() != value or relative.parts[0] != job.get("target")):
            raise EncoderError("Unsafe saved output path")
        return relative

    def _preserve_occupied_output(self, job):
        original = self._saved_output_relative(job)
        safe_directory(self.delivery_dir)
        target_parent = self.delivery_dir / original.parts[0]
        if not os.path.lexists(target_parent):
            return
        safe_directory(target_parent)
        occupied = self.delivery_dir / original.parent
        if not os.path.lexists(occupied):
            return
        retained = job.setdefault("retained_prior_outputs", [])
        if job["output_relative"] not in retained:
            retained.append(job["output_relative"])
        number = max(1, job["attempt"] + 1)
        while True:
            parent = original.parent.with_name(original.parent.name + "-retry" + str(number))
            relative = parent / original.name
            candidate = self.delivery_dir / relative
            if not os.path.lexists(candidate.parent):
                break
            number += 1
        job["output_relative"] = relative.as_posix()
        job["output"] = str(candidate)

    def _replace_plan(self, job, preset, adjustments):
        caption = self._fresh_caption(job)
        job["plan"] = self._current_plan(job["inspection"], preset, caption, adjustments)
        if job.get("needs_reinspection"):
            job["plan"]["ready"] = False
            job["plan"]["issues"].append({"severity": "blocker", "code": "inspection_refresh",
                "message": "This row needs a fresh source inspection. Reinspect it and approve the refreshed plan before export."})
        self._preserve_occupied_output(job)
        job.update(preset=preset.to_dict(), adjustments=adjustments, approved=False, error=None, progress=0.0,
                   status="pending" if job["plan"]["ready"] else "blocked")
        for key in ("approval_fingerprint", "approved_at", "verification", "output_sha256", "caption_sha256", "receipt_sha256", "completed_at"):
            job.pop(key, None)

    @_serialized_queue_operation
    def update_job(self, job_id: str, adjustments: dict) -> dict:
        with self._mutex:
            job = self._get(job_id)
            self._editable(job)
            _validate_adjustments(adjustments)
            merged = _validate_adjustments({**job["adjustments"], **adjustments})
            self._replace_plan(job, Preset.from_dict(job["preset"]), merged)
            self._save(job)
            self._record("adjustments_updated", job_id)
            return job

    @_serialized_queue_operation
    def update_preset(self, job_id: str, preset: Preset) -> dict:
        if not isinstance(preset, Preset):
            raise EncoderError("Choose valid delivery requirements")
        with self._mutex:
            job = self._get(job_id)
            self._editable(job)
            if preset.id != job["target"]:
                raise EncoderError("Editing requirements must retain the same destination ID")
            self._replace_plan(job, preset, job["adjustments"])
            self._save(job)
            self._record("preset_updated", job_id, canonical(preset.to_dict()))
            return job

    @_serialized_queue_operation
    def reinspect_job(self, job_id: str, on_event: Callable | None = None) -> dict:
        cancel = threading.Event()
        with self._mutex:
            job = self._get(job_id)
            self._editable(job)
            old_hash = job["inspection"].get("sha256")
            self._cancel_events[job_id] = cancel
            job.update(status="inspecting", approved=False, progress=0.0, error=None)
            job.pop("approval_fingerprint", None)
            job.pop("approved_at", None)
            self._save(job)
        try:
            self._emit(on_event, job, "Inspecting the current source and caption sidecar")
            path = local_file(Path(job["source_path"]))
            try:
                info = inspect_media(path, self.tools, cancel_event=cancel)
            except Cancelled:
                raise
            except (EncoderError, OSError) as exc:
                try:
                    failed_hash = sha256(path, cancel_event=cancel)
                except OSError:
                    failed_hash = None
                info = {"error": str(exc), "name": path.name, "sha256": failed_hash,
                        "policy_version": INSPECTION_POLICY_VERSION}
            # Publish source facts, caption discovery and the new plan together.
            job["inspection"] = info
            job.pop("needs_reinspection", None)
            self._replace_plan(job, Preset.from_dict(job["preset"]), job["adjustments"])
            with self._mutex:
                _check_cancelled(cancel)
                self._save(job)
                self._record("source_reinspected", job_id,
                             canonical({"previous_source_sha256": old_hash, "source_sha256": info.get("sha256")}))
            self._emit(on_event, job, "Inspection refreshed; review and approve the new plan")
            return job
        except Cancelled:
            with self._mutex:
                saved = self._get(job_id)
                saved.update(status="cancelled", progress=0.0, error=None, approved=False)
                self._save(saved)
                self._record("reinspection_cancelled", job_id)
            self._emit(on_event, saved, "Inspection cancelled; saved source facts retained")
            raise
        except BaseException as exc:
            with self._mutex:
                saved = self._get(job_id)
                saved.update(status="failed", progress=0.0, error=str(exc), approved=False)
                self._save(saved)
                self._record("reinspection_failed", job_id, str(exc))
            raise
        finally:
            with self._mutex:
                self._cancel_events.pop(job_id, None)

    @_serialized_queue_operation
    def approve(self, job_id: str | None = None) -> int:
        count = 0
        with self._mutex, self._db() as db:
            for job in ([self._get(job_id)] if job_id else self.jobs()):
                if job["status"] not in ("pending", "blocked", "failed"):
                    continue
                if (not job["plan"]["ready"] or job.get("needs_reinspection")
                        or job["inspection"].get("policy_version") != INSPECTION_POLICY_VERSION):
                    continue
                job.update(approved=True, approved_at=utc_now(), updated_at=utc_now(),
                           approval_fingerprint=self._approval_fingerprint(job))
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (canonical(job), job["id"]))
                db.execute("INSERT INTO events (at,job_id,action,detail) VALUES (?,?,?,?)",
                           (utc_now(), job["id"], "plan_approved", "Selected transforms and listed warnings accepted"))
                count += 1
        return count

    @staticmethod
    def _approval_fingerprint(job: dict) -> str:
        return hashlib.sha256(canonical({"preset": job["preset"], "adjustments": job["adjustments"],
            "source_sha256": job["inspection"].get("sha256"), "plan": job["plan"]}).encode()).hexdigest()

    def _output_path(self, job: dict) -> Path:
        relative = self._saved_output_relative(job)
        path = self.delivery_dir / relative
        for parent in [path, *path.parents]:
            if parent == self.project_dir.parent:
                break
            if parent.is_symlink():
                raise EncoderError("Output paths cannot contain symbolic links")
        if path.resolve().is_relative_to(self.delivery_dir) is False:
            raise EncoderError("Output must remain inside this delivery folder")
        return path

    def cancel(self, job_id: str):
        with self._mutex:
            job = self._get(job_id)
            if job["status"] in ("complete", "committing"):
                return
            event = self._cancel_events.get(job_id)
            if event:
                event.set()
            elif job["status"] not in ("committing",):
                job.update(status="cancelled", error=None, progress=0.0)
                self._save(job)
                self._record("cancelled_pending", job_id)

    @_serialized_queue_operation
    def retry(self, job_id: str):
        with self._mutex:
            job = self._get(job_id)
            if job["status"] not in ("cancelled", "failed"):
                raise EncoderError("Retry is available for failed or cancelled items")
            self._preserve_occupied_output(job)
            job.update(status="pending" if job["plan"]["ready"] else "blocked", error=None, progress=0.0)
            self._save(job)
            self._record("retry_queued", job_id)

    def stop_after_current(self):
        self._stop.set()

    def run(self, on_event: Callable | None = None):
        if not self._running_mutex.acquire(blocking=False):
            raise EncoderError("The queue is already running")
        self._stop.clear()
        try:
            for snapshot in self.jobs():
                if self._stop.is_set():
                    break
                with self._mutex:
                    job = self._get(snapshot["id"])
                    if job["status"] != "pending" or not job.get("approved"):
                        continue
                    cancel = threading.Event()
                    self._cancel_events[job["id"]] = cancel
                try:
                    self._run_job(job, cancel, on_event)
                except Cancelled:
                    job.update(status="cancelled", progress=0.0, error=None)
                    self._save(job)
                    self._record("cancelled_active", job["id"])
                    self._emit(on_event, job, "Cancelled; successful outputs retained")
                except Exception as exc:
                    job.update(status="failed", error=str(exc), progress=0.0)
                    self._save(job)
                    self._record("export_failed", job["id"], str(exc))
                    self._emit(on_event, job, str(exc))
                finally:
                    with self._mutex:
                        self._cancel_events.pop(job["id"], None)
            self._write_manifest()
        finally:
            self._running_mutex.release()

    @staticmethod
    def _emit(callback, job, message):
        if callback:
            callback({"job_id": job["id"], "status": job["status"], "progress": job["progress"], "message": message})

    def _run_job(self, job: dict, cancel: threading.Event, callback):
        _check_cancelled(cancel)
        if job.get("needs_reinspection") or job["inspection"].get("policy_version") != INSPECTION_POLICY_VERSION:
            raise EncoderError("Reinspect this row under the current checking policy and approve it before export")
        if self._approval_fingerprint(job) != job.get("approval_fingerprint"):
            raise EncoderError("Saved approval no longer matches the preset or fix plan. Review and approve again.")
        source = local_file(Path(job["source_path"]))
        if sha256(source, cancel_event=cancel) != job["inspection"]["sha256"]:
            raise EncoderError("Source changed after inspection. Reinspect this row and approve the refreshed plan.")
        caption_source = Path(job["caption_path"]) if job.get("caption_path") else None
        expected_caption = job["plan"]["caption"].get("source_sha256")
        if expected_caption and (not caption_source or not caption_source.is_file() or sha256(local_file(caption_source), cancel_event=cancel) != expected_caption):
            raise EncoderError("Caption sidecar changed after approval. Update and approve the plan again.")
        output = self._output_path(job)
        if output.parent.exists():
            raise EncoderError("Output directory already exists. Existing delivery files are never overwritten.")
        safe_directory(output.parent.parent, create=True)
        # A checked receipt remains ownership proof after attempt.json was
        # unlinked. Every uncertain or foreign stage is retained untouched.
        safe_directory(self.staging_dir)
        pattern = re.compile(re.escape(job["id"]) + r"-[a-f0-9]{32}")
        for old in self.staging_dir.iterdir():
            if not pattern.fullmatch(old.name):
                continue
            try:
                before = old.lstat()
                if not stat.S_ISDIR(before.st_mode) or stat.S_ISLNK(before.st_mode):
                    self._record("staging_preserved", job["id"], str(old) + ": not a real owned directory")
                    continue
                try:
                    marker = _read_artifact_json(old / "attempt.json", 65536)
                    owned = (marker.get("job_id") == job["id"]
                             and marker.get("source_sha256") == job["inspection"]["sha256"])
                except (EncoderError, OSError, ValueError, RecursionError):
                    owned = False
                if not owned:
                    self._read_committed_receipt(job, directory=old, require_saved=False)
                    owned = True
                current = old.lstat()
                if (before.st_dev, before.st_ino) != (current.st_dev, current.st_ino):
                    raise EncoderError("Stage identity changed during its ownership check")
                if owned:
                    shutil.rmtree(old)
                    self._record("owned_staging_retired", job["id"], old.name)
            except (EncoderError, OSError, ValueError, TypeError, RecursionError) as exc:
                self._record("staging_preserved", job["id"], str(old) + ": " + str(exc))
        stage = self.staging_dir / (job["id"] + "-" + uuid.uuid4().hex)
        stage.mkdir()
        atomic_json(stage / "attempt.json", {"job_id": job["id"], "source_sha256": job["inspection"]["sha256"], "created_at": utc_now()})
        media = stage / output.name
        job.update(status="running", attempt=job["attempt"] + 1, progress=0.0, error=None, started_at=utc_now())
        self._save(job)
        self._emit(callback, job, "Copying unchanged media" if job["plan"]["method"] == "copy" else "Exporting local media")
        committed = False
        try:
            if job["plan"]["method"] == "copy":
                with source.open("rb") as inp, media.open("xb") as out:
                    while True:
                        if cancel.is_set():
                            raise Cancelled()
                        chunk = inp.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                    out.flush()
                    os.fsync(out.fileno())
                if sha256(media, cancel_event=cancel) != job["inspection"]["sha256"]:
                    raise EncoderError("Unchanged copy did not match the original hash")
            else:
                self._encode(job, media, cancel, callback)
            if cancel.is_set():
                raise Cancelled()
            cues = job["plan"]["caption"].get("cues", [])
            if cues:
                sidecar = media.with_suffix(".srt")
                caption_bytes = _read_caption_bytes(caption_source)
                if hashlib.sha256(caption_bytes).hexdigest() != expected_caption:
                    raise EncoderError("Caption sidecar changed during export; the output was not committed")
                source_cues = _parse_srt_bytes(caption_bytes)
                if _same_caption_cues(source_cues, cues) and not job["plan"]["caption"]["preview"]:
                    sidecar.write_bytes(caption_bytes)
                else:
                    sidecar.write_text(render_srt(cues), encoding="utf-8", newline="\n")
                if not _same_caption_cues(parse_srt(sidecar), cues):
                    raise EncoderError("Delivered caption cues do not match the approved plan")
                with sidecar.open("rb") as f:
                    os.fsync(f.fileno())
            job.update(status="checking", progress=0.95)
            self._save(job)
            self._emit(callback, job, "Checking the exported file")
            verification = self._check_output(media, job, cancel_event=cancel)
            verification = self._correct_audio_peak(media, job, verification, cancel, callback)
            job["verification"] = verification
            self._save(job)
            if not verification["ok"]:
                raise EncoderError("Output checks failed: " + "; ".join(verification["failures"]))
            if cancel.is_set():
                raise Cancelled()
            if sha256(source, cancel_event=cancel) != job["inspection"]["sha256"]:
                raise EncoderError("Source changed during export; the output was not committed")
            if expected_caption and sha256(local_file(caption_source), cancel_event=cancel) != expected_caption:
                raise EncoderError("Caption sidecar changed during export; the output was not committed")
            media_hash = sha256(media, cancel_event=cancel)
            caption_hash = sha256(media.with_suffix(".srt"), cancel_event=cancel) if cues else None
            completed_at = utc_now()
            receipt = {"format_version": 1, "job_id": job["id"], "output_name": output.name,
                       "approval_fingerprint": job.get("approval_fingerprint"),
                       "output_sha256": media_hash, "caption_sha256": caption_hash,
                       "source_sha256": job["inspection"]["sha256"], "verification": verification,
                       "completed_at": completed_at}
            atomic_json(stage / "receipt.json", receipt)
            receipt_hash = _artifact_sha256(stage / "receipt.json")
            (stage / "attempt.json").unlink()
            with media.open("rb") as f:
                os.fsync(f.fileno())
            fsync_dir(stage)
            with self._mutex:
                _check_cancelled(cancel)
                job.update(status="committing", verification=verification, output_sha256=media_hash,
                           caption_sha256=caption_hash, receipt_sha256=receipt_hash, completed_at=completed_at)
                self._save(job)
            if output.parent.exists():
                raise EncoderError("Output destination appeared during export; nothing was overwritten")
            os.rename(stage, output.parent)
            fsync_dir(output.parent.parent)
            committed = True
            job.update(status="complete", progress=1.0)
            self._save(job)
            self._record("output_committed", job["id"], media_hash)
            self._emit(callback, job, "Export checked and committed")
        finally:
            if not committed and stage.exists():
                shutil.rmtree(stage)

    def _correct_audio_peak(self, media: Path, job: dict, verification: dict,
                            cancel: threading.Event, callback) -> dict:
        """Use only the frozen attenuation budget; never bypass another check."""
        plan = job["plan"]
        if not verification.get("audio_peak_only") or not plan["audio_encode"]:
            return verification
        maximum = plan.get("audio_max_extra_attenuation_db", 0.0)
        count = plan.get("audio_max_peak_corrections", 0)
        if (not isinstance(maximum, (int, float)) or not math.isfinite(maximum)
                or not 0 < maximum <= AUDIO_MAX_EXTRA_ATTENUATION_DB
                or type(count) is not int or not 0 < count <= AUDIO_MAX_PEAK_CORRECTIONS):
            return verification
        preset = Preset.from_dict(job["preset"])
        initial_gain = gain = plan["audio_gain_db"]
        attempts = [{"pass": 0, "sample_peak_dbfs": verification["observed"]["audio"]["sample_peak_dbfs"],
                     "gain_db": gain, "ok": verification["ok"]}]
        video_info = verification["observed"]
        base_video = media.parent / (".audio-peak-video-" + uuid.uuid4().hex + ".mp4")
        corrections = 0
        try:
            for number in range(1, count + 1):
                _check_cancelled(cancel)
                peak = verification["observed"]["audio"]["sample_peak_dbfs"]
                # AAC ringing is nonlinear for clipped waveforms. A real
                # 44.1k-to-48k fixture needs more than a sub-dB adjustment.
                step = max(1.5, peak - preset.max_peak_dbfs + 1.0)
                reduction = min(maximum, initial_gain - gain + step)
                next_gain = initial_gain - reduction
                if next_gain >= gain:
                    break
                if corrections == 0:
                    os.rename(media, base_video)
                else:
                    media.unlink()
                gain = next_gain
                self._record("audio_peak_adjustment", job["id"],
                             json.dumps({"pass": number, "measured_peak_dbfs": peak,
                                         "gain_db": gain, "additional_reduction_db": reduction}))
                self._emit(callback, job, f"Correcting AAC peak: {reduction:.2f} dB additional attenuation")
                self._encode(job, media, cancel, callback, video_source=base_video,
                             video_inspection=video_info, audio_gain_db=gain)
                corrections += 1
                _check_cancelled(cancel)
                self._emit(callback, job, "Rechecking the corrected audio and complete output")
                verification = self._check_output(media, job, cancel_event=cancel)
                attempts.append({"pass": number,
                                 "sample_peak_dbfs": verification["observed"]["audio"]["sample_peak_dbfs"],
                                 "gain_db": gain, "ok": verification["ok"]})
                if not verification.get("audio_peak_only"):
                    break
            verification["audio_peak_correction"] = {
                "initial_gain_db": initial_gain, "applied_gain_db": gain,
                "additional_reduction_db": initial_gain - gain,
                "maximum_additional_reduction_db": maximum, "maximum_corrections": count,
                "attempts": attempts, "video_stream_copied": corrections > 0}
            return verification
        finally:
            base_video.unlink(missing_ok=True)

    def _encode(self, job: dict, output: Path, cancel: threading.Event, callback, *,
                video_source: Path | None = None, video_inspection: dict | None = None,
                audio_gain_db: float | None = None):
        preset = Preset.from_dict(job["preset"])
        plan = job["plan"]
        _approved_audio_priming_window(job, preset)
        tail_samples = _approved_audio_tail_samples(job, preset)
        correcting_audio = video_source is not None
        if correcting_audio:
            video_source = local_file(video_source)
            if not video_inspection or not isinstance(video_inspection.get("video"), dict):
                raise EncoderError("Audio correction requires inspection of the encoded video")
            if audio_gain_db is None:
                raise EncoderError("Audio correction requires an explicit approved gain")
        gain_db = plan["audio_gain_db"] if audio_gain_db is None else float(audio_gain_db)
        if not math.isfinite(gain_db):
            raise EncoderError("Audio gain must be finite")
        _check_cancelled(cancel)
        args = [self.tools.tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-n", "-xerror", "-copyts",
                "-threads", "2", "-filter_threads", "1", "-filter_complex_threads", "1",
                "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-noautorotate",
                "-display_rotation:" + str(job["inspection"]["video"].get("index", 0)), "0",
                "-i", job["source_path"]]
        if correcting_audio:
            # Keep the first export's video packets. Audio still comes from
            # input zero, so correction never decodes an earlier AAC export.
            args.extend(["-threads", "2", "-format_whitelist", SOURCE_DEMUXERS,
                         "-protocol_whitelist", "file,pipe", "-noautorotate", "-i", str(video_source)])
        args.extend(["-map", "1:v:0" if correcting_audio else "0:" + str(job["inspection"]["video"].get("index", 0)),
                     "-map", "0:" + str(job["inspection"]["audio"]["index"]) if "index" in job["inspection"]["audio"] else "0:a:0",
                     "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1"])
        if plan["video_encode"] and not correcting_audio:
            args.extend(["-vf", video_filter(job["plan"], preset, job["inspection"]), "-c:v", "libx264", "-preset", "veryfast", "-crf", str(preset.crf),
                         "-threads:v", "2", "-fps_mode:v", "cfr", "-pix_fmt", "yuv420p"])
        else:
            args.extend(["-c:v", "copy"])
            # Preserve the source timestamp quantum when remuxing. A normal
            # 1ms Matroska CFR clock has alternating33/34ms intervals; giving
            # those unchanged packets a finer MP4 clock would misrepresent
            # their quantization as finer-precision timing jitter.
            source_time_base = (video_inspection if correcting_audio else job["inspection"])["video"].get("time_base")
            if correcting_audio and not source_time_base:
                raise EncoderError("Audio correction requires the encoded video's timestamp precision")
            if source_time_base:
                try:
                    track_scale = Fraction(source_time_base).denominator
                except (ValueError, ZeroDivisionError, TypeError):
                    raise EncoderError("Source video timestamp precision is invalid") from None
                if not 1 <= track_scale <= 2147483647:
                    raise EncoderError("Source video timestamp precision cannot be preserved in MP4")
                args.extend(["-video_track_timescale", str(track_scale)])
        if plan["audio_encode"] or audio_gain_db is not None:
            filters = []
            if plan["audio_channel_mix"] == "average_stereo_to_mono":
                filters.append("pan=mono|c0=0.5*c0+0.5*c1")
            elif plan["audio_channel_mix"] == "duplicate_mono_to_stereo":
                filters.append("pan=stereo|c0=c0|c1=c0")
            filters.extend([f"volume={gain_db:.8f}dB", f"aresample={preset.sample_rate}"])
            if tail_samples is not None:
                filters.append(f"apad=whole_len={tail_samples}")
            args.extend(["-af", ",".join(filters), "-c:a", "aac", "-b:a", str(preset.audio_bitrate),
                         "-ar", str(preset.sample_rate), "-ac", str(preset.channels), "-threads:a", "2"])
        else:
            args.extend(["-c:a", "copy"])
        args.extend(["-metadata:s:v:0", "rotate=0", "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(output)])
        # No separate child process group: a terminal interruption can kill the
        # entire owning group, and per-file cancel terminates this exact child.
        proc = self.tools.popen("ffmpeg", args[1:], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
        stderr_chunks = []
        def drain_errors():
            for line in proc.stderr:
                stderr_chunks.append(line)
                if len(stderr_chunks) > 40:
                    del stderr_chunks[:20]
        reader = threading.Thread(target=drain_errors, daemon=True)
        reader.start()
        deadline = time.monotonic() + max(180, plan["duration"] * 30)
        def stop_process():
            if proc.poll() is None:
                try:
                    proc.terminate()
                except ProcessLookupError:
                    pass
        def watch():
            while proc.poll() is None:
                if cancel.wait(0.05) or time.monotonic() > deadline:
                    stop_process()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    break
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        last_saved = 0.0
        progress_floor = max(0.95, job.get("progress", 0.0)) if correcting_audio else 0.0
        progress_message = "Adjusting audio level; preserving encoded video" if correcting_audio else "Exporting"
        try:
            for line in proc.stdout:
                key, _, value = line.strip().partition("=")
                if key == "out_time_us":
                    seconds = _number(value) / 1000000
                    job["progress"] = max(progress_floor, min(0.94, max(0.0, seconds / plan["duration"] * 0.94)))
                    if time.monotonic() - last_saved >= 0.2:
                        self._save(job)
                        self._emit(callback, job, progress_message)
                        last_saved = time.monotonic()
            code = proc.wait(timeout=5)
            if cancel.is_set():
                raise Cancelled()
            if time.monotonic() > deadline:
                raise EncoderError("Export exceeded the bounded processing time")
            reader.join(2)
            if code or any(e.strip() for e in stderr_chunks):
                raise EncoderError("FFmpeg export failed: " + "".join(stderr_chunks)[-2000:].strip())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            watcher.join(2)
            reader.join(2)
            proc.stdout.close()
            proc.stderr.close()

    def _check_output(self, output: Path, job: dict, *, cancel_event: threading.Event | None = None) -> dict:
        preset = Preset.from_dict(job["preset"])
        rate = _fps_fraction(preset.fps)
        info = inspect_media(output, self.tools, cancel_event=cancel_event,
                             _output_frame_allowance=1 / float(rate) + 0.002)
        failures, warnings = [], []
        v, a = info["video"], info["audio"]
        brand = info.get("major_brand", "")
        if "mp4" not in info["container"].split(",") or not (brand.startswith("iso") or brand in ("mp41", "mp42", "avc1", "M4V", "dash")):
            failures.append("The actual container brand is not a supported MP4 delivery brand")
        if v["decoded_geometry"] != [[preset.width, preset.height]] or v["rotation"]:
            failures.append("Decoded geometry or rotation does not match the preset")
        if (v["codec"] != "h264" or v["decoded_pixel_formats"] != ["yuv420p"]
                or v["sample_aspect_ratio"] != "1:1" or v["decoded_sample_aspect_ratios"] != ["1:1"]
                or v["interlaced_frames"]):
            failures.append("Decoded video format is not progressive square-pixel H.264/yuv420p")
        if not _fits_frame_grid(v, rate):
            failures.append("Decoded timestamps do not match the required constant frame rate")
        if abs(v["timestamps_start"]) > 0.002:
            failures.append("Decoded video does not begin at the approved zero origin")
        try:
            expected_count = job["plan"]["expected_frame_count"]
            expected_start = Fraction(job["plan"]["expected_video_start_seconds"])
            expected_end = Fraction(job["plan"]["expected_video_end_seconds"])
            if type(expected_count) is not int or expected_count < 2 or expected_end <= expected_start:
                raise ValueError("Invalid frozen frame count/endpoints")
        except (KeyError, ValueError, TypeError, ZeroDivisionError):
            failures.append("The frozen exact video count/endpoints are unavailable. Reinspect and approve this source under the current policy before a new export.")
        else:
            if v["frame_count"] != expected_count:
                failures.append(f"Decoded video frame count {v['frame_count']} differs from the approved {expected_count}")
            endpoint_tolerance = Fraction(1, 500)
            if (abs(Fraction(v["timestamps_start_exact"]) - expected_start) > endpoint_tolerance
                    or abs(Fraction(v["timeline_end_exact"]) - expected_end) > endpoint_tolerance):
                failures.append("Decoded video endpoints do not match the frozen exact timeline")
        if info["stream_count"] != 2 or info["stream_counts"]["video"] != 1 or info["stream_counts"]["audio"] != 1:
            failures.append("Output does not contain exactly one video and one audio stream")
        if abs(info["duration"] - job["plan"]["duration"]) > 1 / preset.fps + 0.002:
            failures.append("Decoded video duration does not match the approved timeline")
        if (a is None or (a["codec"], a["sample_rate"], a["channels"]) != ("aac", preset.sample_rate, preset.channels)
                or a.get("decoded_sample_rates") != [preset.sample_rate]):
            failures.append("Audio stream configuration does not match the preset")
        if a:
            timing_tolerance = max(1 / preset.fps, 2048 / max(1, a["sample_rate"])) + 0.002
            if abs(a["timestamps_start"] - v["timestamps_start"]) > timing_tolerance:
                failures.append("Decoded audio and video do not begin together")
            if (abs(a["timeline_end"] - v["timeline_end"]) > timing_tolerance
                    or abs(a["decoded_duration"] - info["duration"]) > timing_tolerance
                    or abs(a["decoded_pcm_duration"] - a["decoded_duration"]) > timing_tolerance):
                failures.append("Decoded audio/PCM does not cover the approved video timeline within one video frame or two AAC packets")
            if a["max_timestamp_discontinuity"] > timing_tolerance:
                failures.append("Decoded audio has a timestamp gap or overlap")
        audio_peak_failed = bool(a and a["sample_peak_dbfs"] is not None and a["sample_peak_dbfs"] > preset.max_peak_dbfs + 0.1)
        if audio_peak_failed:
            failures.append(f"Decoded audio peak {a['sample_peak_dbfs']:.2f} dBFS exceeds the ceiling")
        bitrate_evidence = None
        if a:
            requested = preset.audio_bitrate if job["plan"]["audio_encode"] else None
            bitrate_evidence = {"observed_average_bitrate_bps": a["bitrate"],
                "requested_nominal_bitrate_bps": requested, "minimum_nominal_bitrate_bps": 128000,
                "nominal_evidence": "recorded_encoder_target" if requested is not None else "unavailable_for_stream_copy",
                "average_is_not_nominal": True}
            if a["bitrate"] < 128000:
                warnings.append({"code": "aac_average_below_nominal", "severity": "warning",
                    "message": f"AAC averaged {a['bitrate'] / 1000:.1f} kb/s from a requested {preset.audio_bitrate / 1000:g} kb/s target. Low-complexity audio can use fewer bits; no measured 128 kb/s minimum is claimed."})
        if not preset.min_bytes <= info["size_bytes"] <= preset.max_bytes:
            failures.append("Output file size is outside the delivery bounds")
        caption_adjustments = dict(job["adjustments"])
        caption_adjustments.update(caption_offset_ms=0, trim_captions=False)
        caption = caption_plan(output.with_suffix(".srt"), info["duration"], caption_adjustments, preset.require_captions)
        failures.extend(i["message"] for i in caption["issues"] if i["severity"] == "blocker")
        approved_cues = job["plan"]["caption"].get("cues", [])
        if not _same_caption_cues(caption["cues"], approved_cues):
            failures.append("Delivered caption cues differ from the frozen approved plan")
        full_decode = {"ok": False, "strict": True, "mapped_streams": ["0:v:0", "0:a:0?"]}
        try:
            self.tools.capture("ffmpeg", ["-hide_banner", "-loglevel", "error", "-nostdin", "-xerror",
                "-err_detect", "explode", "-threads", "2", "-filter_threads", "1", "-filter_complex_threads", "1",
                "-format_whitelist", SOURCE_DEMUXERS, "-protocol_whitelist", "file,pipe", "-i", str(output),
                "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-threads", "2", "-f", "null", "-"],
                timeout=max(180, info["duration"] * 3), cancel_event=cancel_event)
            full_decode["ok"] = True
        except Cancelled:
            raise
        except EncoderError as exc:
            full_decode["error"] = str(exc)
            failures.append("Strict complete A/V decode failed: " + str(exc))
        if sha256(output, cancel_event=cancel_event) != info["sha256"]:
            failures.append("Output media changed during the complete output check")
        return {"ok": not failures, "checked_at": utc_now(), "observed": info, "captions": caption,
                "full_decode": full_decode,
                "audio_peak_only": audio_peak_failed and len(failures) == 1,
                "failures": failures, "warnings": warnings, "audio_bitrate_evidence": bitrate_evidence,
                "checks": ["decoded_geometry", "every_frame_pixel_aspect", "decoded_timing", "exact_frame_count_and_endpoints",
                           "streams", "decoded_audio_coverage", "strict_complete_av_decode", "sample_peak",
                           "caption_structure_and_reference", "file_size", "media_byte_identity"]}

    def _delivery_fingerprint(self, jobs=None):
        jobs = self.jobs() if jobs is None else jobs
        return hashlib.sha256(canonical(jobs).encode("utf-8")).hexdigest()

    def _delivery_snapshot(self, jobs):
        with self._mutex, self._db() as db:
            row = db.execute("SELECT value FROM metadata WHERE key='delivery_check'").fetchone()
        if row is None or len(row[0]) > 64 * 1024 * 1024:
            return None
        try:
            value = json.loads(row[0])
        except (ValueError, TypeError):
            return None
        if not isinstance(value, dict) or value.get("queue_fingerprint") != self._delivery_fingerprint(jobs):
            return None
        return value

    def _manifest_delivery_fields(self, jobs):
        snapshot = self._delivery_snapshot(jobs)
        public_snapshot = ({key: value for key, value in snapshot.items() if key != "queue_fingerprint"}
                           if snapshot is not None else None)
        return {"items_ok": snapshot["items_ok"] if snapshot else None,
                "folder_ready": snapshot["folder_ready"] if snapshot else None,
                "checked_at": snapshot["checked_at"] if snapshot else None,
                "delivery_check": public_snapshot,
                "readiness_scope": "Filesystem snapshot at checked_at; run a fresh check before handing over a folder."}

    def _delivery_inventory(self, jobs):
        from .delivery_inventory import scan_delivery
        expected = {"manifest.json": "file"}
        retained = set()

        def expect(relative, kind="file"):
            path = Path(relative)
            if path.is_absolute() or ".." in path.parts or not path.parts or "\\" in relative:
                raise EncoderError("Invalid relative delivery path in queue")
            expected[path.as_posix()] = kind
            for parent in path.parents:
                if str(parent) != ".":
                    expected[parent.as_posix()] = "directory"

        for job in jobs:
            for previous in job.get("retained_prior_outputs", []):
                path = Path(previous)
                if not path.is_absolute() and ".." not in path.parts and str(path.parent) != ".":
                    retained.add(path.parent.as_posix())
            if job["status"] != "complete":
                continue
            relative = job["output_relative"]
            expect(relative)
            if job.get("caption_sha256"):
                expect(Path(relative).with_suffix(".srt").as_posix())
            expect((Path(relative).parent / "receipt.json").as_posix())
        receipt_failures = {}
        for job in jobs:
            if job["status"] != "complete":
                continue
            relative = (Path(job["output_relative"]).parent / "receipt.json").as_posix()
            try:
                self._read_committed_receipt(job)
            except (EncoderError, OSError, ValueError, TypeError) as exc:
                receipt_failures[relative] = str(exc)
        # The dated folder snapshot comes after receipt reads, which themselves
        # can take time or race with another local writer.
        inventory = scan_delivery(self.delivery_dir, expected, retained)
        entries = {entry["path"]: entry for entry in inventory["entries"]}
        for relative, reason in receipt_failures.items():
            entry = entries.get(relative)
            if entry is not None and entry["classification"] == "expected":
                entry.update(classification="receipt_mismatch", blocking=True, reason=reason)
                inventory["issues"].append(entry)
        inventory["ready"] = inventory["complete"] and not inventory["issues"]
        return inventory

    def manifest(self) -> dict:
        jobs = self.jobs()
        entries = []
        for job in jobs:
            entries.append({"job_id": job["id"], "source": job["source_relative"],
                "source_sha256": job["inspection"].get("sha256"), "target": job["target"],
                "preset": job["preset"], "status": job["status"], "output": job["output_relative"] if job["status"] == "complete" else None,
                "output_sha256": job.get("output_sha256"), "caption_sha256": job.get("caption_sha256"), "receipt_sha256": job.get("receipt_sha256"),
                "method": job["plan"]["method"], "selected_fixes": job["plan"]["fixes"],
                "accepted_warnings": [i for i in job["plan"]["issues"] if i["severity"] == "warning"] if job.get("approved") else [],
                "caption_sync_status": job["plan"]["caption"].get("sync_status"), "caption_reference": job["adjustments"].get("caption_reference"),
                "verification": job.get("verification"), "error": job.get("error"), "completed_at": job.get("completed_at")})
        return {"schema_version": 1, "application": "Magic Encoder by Magic Hour", "version": __version__,
                "generated_at": utc_now(), "scope": "Local internal delivery contract. No platform upload certification.",
                "all_complete": bool(jobs) and all(j["status"] == "complete" for j in jobs),
                "counts": {s: sum(j["status"] == s for j in jobs) for s in ("pending", "blocked", "inspecting", "running", "checking", "committing", "cancelled", "failed", "complete")},
                "tools": self.tools.versions(), "entries": entries, **self._manifest_delivery_fields(jobs)}

    def _write_manifest(self, *, package_scope=None, excluded_inventory=None):
        path = self.delivery_dir / "manifest.json"
        if path.is_symlink():
            raise EncoderError("Delivery manifest cannot be a symbolic link")
        with self._mutex, self._db() as db:
            hashes = dict(db.execute("SELECT key,value FROM metadata WHERE key IN ('manifest_sha256','manifest_pending_sha256')"))
        accepted_hashes = set(hashes.values())
        if path.exists():
            if path.stat().st_size > 64 * 1024 * 1024:
                raise EncoderError("Delivery manifest exceeds the bounded 64 MiB limit; the existing file was preserved")
            actual = sha256(local_file(path))
            if hashes and actual not in hashes.values():
                raise EncoderError("The delivery manifest changed outside this app. Preserve or move that file before regenerating it; it was not overwritten.")
            if not hashes:
                raise EncoderError("Existing manifest has no ownership acknowledgment in this project; it was not overwritten")
            accepted_hashes.add(actual)
        data = self.manifest()
        if package_scope is not None:
            data.update(package_scope=package_scope, excluded_inventory=excluded_inventory or [])
        serialized = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        if len(serialized) > 64 * 1024 * 1024:
            raise EncoderError("Delivery manifest exceeds the bounded 64 MiB limit; use smaller delivery projects")
        expected = hashlib.sha256(serialized).hexdigest()
        # Persist both possible file states across a crash between the atomic
        # filesystem replacement and its SQLite acknowledgment.
        with self._mutex, self._db() as db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES ('manifest_pending_sha256',?)", (expected,))
        atomic_json(path, data, expected_hashes=accepted_hashes,
                    history_directory=safe_directory(self.state_dir / "manifest-history", create=True))
        with self._mutex, self._db() as db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES ('manifest_sha256',?)", (expected,))
            db.execute("DELETE FROM metadata WHERE key='manifest_pending_sha256'")
        return expected

    @_serialized_queue_operation
    def verify_delivery(self) -> dict:
        return self._verify_delivery()

    def _verify_delivery(self) -> dict:
        results = []
        for job in self.jobs():
            identity = {"job_id": job["id"], "source": job["source_relative"],
                        "target": job["target"], "output": job["output_relative"]}
            if job["status"] != "complete":
                results.append({**identity, "ok": False,
                                "failures": [f"Queue item is {job['status']}"]})
                continue
            result = None
            try:
                output = self._output_path(job)
                if sha256(local_file(output)) != job["output_sha256"]:
                    raise EncoderError("Output media hash changed after commit")
                sidecar = output.with_suffix(".srt")
                if job.get("caption_sha256") and sha256(local_file(sidecar)) != job["caption_sha256"]:
                    raise EncoderError("Output caption hash changed after commit")
                result = self._check_output(output, job)
                if result["observed"].get("sha256") != job["output_sha256"] or sha256(local_file(output)) != job["output_sha256"]:
                    raise EncoderError("Output media hash changed during the fresh check")
                if job.get("caption_sha256") and (
                    result["captions"].get("source_sha256") != job["caption_sha256"] or
                    sha256(local_file(sidecar)) != job["caption_sha256"]):
                    raise EncoderError("Output caption hash changed during the fresh check")
                if not result["ok"]:
                    raise EncoderError("; ".join(result["failures"]))
                correction = (job.get("verification") or {}).get("audio_peak_correction")
                if correction is not None:
                    result["audio_peak_correction"] = correction
                job["verification"] = result
                self._save(job)
                self._record("delivery_rechecked", job["id"])
                results.append({**identity, **result})
            except (EncoderError, OSError) as exc:
                failure = result or {"checked_at": utc_now(), "failures": []}
                failure["ok"] = False
                failure["checked_at"] = utc_now()
                if str(exc) not in failure["failures"]:
                    failure["failures"].append(str(exc))
                job.update(status="failed", error=str(exc), verification=failure)
                self._save(job)
                self._record("delivery_check_failed", job["id"], str(exc))
                results.append({**identity, **failure})
        # A concrete owned manifest must exist before inventory. Its own hash
        # cannot recursively be part of that manifest's inventory snapshot.
        self._write_manifest()
        jobs = self.jobs()
        inventory = self._delivery_inventory(jobs)
        items_ok = bool(results) and all(row["ok"] for row in results)
        folder_ready = items_ok and inventory["ready"]
        snapshot = {"queue_fingerprint": self._delivery_fingerprint(jobs),
                    "checked_at": utc_now(), "items_ok": items_ok,
                    "folder_ready": folder_ready, "inventory": inventory}
        with self._mutex, self._db() as db:
            db.execute("INSERT OR REPLACE INTO metadata VALUES ('delivery_check',?)", (canonical(snapshot),))
        try:
            self._write_manifest()
        except BaseException:
            with self._mutex, self._db() as db:
                db.execute("DELETE FROM metadata WHERE key='delivery_check'")
            raise
        return {"ok": folder_ready, "items_ok": items_ok, "folder_ready": folder_ready,
                "checked_at": snapshot["checked_at"], "results": results, "inventory": inventory}

    @_serialized_queue_operation
    def package_zip(self, *, current_outputs_only=False) -> Path:
        import zipfile
        result = self._verify_delivery()
        if not result["items_ok"]:
            raise EncoderError("Every queue item must have a fresh passing output before a delivery ZIP can be created")
        if not current_outputs_only and not result["folder_ready"]:
            raise EncoderError("The delivery folder contains blocking paths. Review Checked delivery, or explicitly package current verified outputs only.")
        scope = "current_verified_outputs" if current_outputs_only else "whole_delivery_folder"
        manifest_hash = self._write_manifest(package_scope=scope,
            excluded_inventory=result["inventory"]["issues"] if current_outputs_only else [])
        members = {"manifest.json": (self.delivery_dir / "manifest.json", manifest_hash)}
        for job in self.jobs():
            output = self._output_path(job)
            pairs = [(job["output_relative"], output, job["output_sha256"])]
            if job.get("caption_sha256"):
                pairs.append((Path(job["output_relative"]).with_suffix(".srt").as_posix(),
                              output.with_suffix(".srt"), job["caption_sha256"]))
            for relative, path, expected in pairs:
                if relative in members:
                    raise EncoderError("Duplicate delivery archive member")
                members[relative] = (path, expected)
        tmp = self.project_dir / (".delivery-" + uuid.uuid4().hex + ".zip")
        history_directory = safe_directory(self.state_dir / "zip-history", create=True)
        created = False
        try:
            with zipfile.ZipFile(tmp, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                created = True
                for relative, (path, expected) in members.items():
                    if sha256(local_file(path)) != expected:
                        raise EncoderError(f"Delivery member hash changed before packaging: {relative}")
                    archive.write(path, relative)
                    if sha256(local_file(path)) != expected:
                        raise EncoderError(f"Delivery member hash changed while packaging: {relative}")
            with zipfile.ZipFile(tmp) as archive:
                names = archive.namelist()
                if len(names) != len(set(names)) or set(names) != set(members) or archive.testzip() is not None:
                    raise EncoderError("ZIP member set or CRC integrity check failed")
                for relative, (_, expected) in members.items():
                    digest = hashlib.sha256()
                    with archive.open(relative) as stream:
                        for block in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(block)
                    if digest.hexdigest() != expected:
                        raise EncoderError(f"Archived delivery member hash differs from its manifest: {relative}")
            with tmp.open("rb") as stream:
                os.fsync(stream.fileno())
                prepared = os.fstat(stream.fileno())
            archive_hash = sha256(local_file(tmp))
            final_inventory = self._delivery_inventory(self.jobs())
            if canonical(final_inventory) != canonical(result["inventory"]):
                raise EncoderError("Delivery folder changed during packaging. Run a fresh check; the ZIP was not published.")
            from .atomic_manifest import retain_temporary
            saved = retain_temporary(tmp, history_directory)
            if saved is None:
                raise EncoderError("Prepared delivery archive disappeared before publication; no ZIP was published")
            captured = saved.lstat()
            if (captured.st_dev, captured.st_ino) != (prepared.st_dev, prepared.st_ino) or sha256(local_file(saved)) != archive_hash:
                raise EncoderError(f"Prepared delivery archive changed before publication. The captured entry was preserved at {saved}")
            for number in range(1, 10_001):
                output = self.project_dir / ("delivery.zip" if number == 1 else f"delivery-{number}.zip")
                try:
                    os.link(saved, output, follow_symlinks=False)
                    break
                except FileExistsError:
                    continue
            else:
                raise EncoderError("No unused delivery ZIP filename is available")
            fsync_dir(self.project_dir)
            self._record("delivery_zip_created", detail=canonical({"sha256": sha256(output), "scope": scope, "path": output.name}))
            return output
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            raise EncoderError(f"Delivery ZIP could not be created: {exc}") from exc
        finally:
            if created:
                from .atomic_manifest import retain_temporary
                retain_temporary(tmp, history_directory)

    def close(self):
        if self._closed:
            return
        with self._operation():
            # Pending cancellation bypasses the operation guard so it remains
            # responsive. Finish that row/event transaction before releasing
            # project ownership to another process.
            with self._mutex:
                with self._db() as db:
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self._owner.close()
                self._closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def video_filter(plan: dict, preset: Preset | dict, inspection: dict | None = None) -> str:
    """The exact visual transform used by export and the proposed-fix preview.

    Apply -noautorotate and -display_rotation:<selected absolute video index> 0 before the input. The
    original decoded geometry is never inferred from a transformed preview.
    """
    if isinstance(preset, dict):
        preset = Preset.from_dict(preset)
    filters = []
    rotation = plan.get("rotation", 0)
    if rotation == 90:
        filters.append("transpose=cclock")
    elif rotation == 180:
        filters.extend(["hflip", "vflip"])
    elif rotation == 270:
        filters.append("transpose=clock")
    v = (inspection or {}).get("video", plan.get("source_video", {}))
    if v.get("interlaced_frames"):
        filters.append("yadif")
    if v.get("width") and v.get("height"):
        sar = _number(str(v.get("sample_aspect_ratio", "1:1")).replace(":", "/"), 1.0) or 1.0
        aspect = v["width"] * sar / v["height"]
        if rotation % 180:
            aspect = 1 / aspect
        target_aspect = preset.width / preset.height
        # Compute the square-pixel fit directly. Never allocate a huge
        # intermediate frame just to expand anamorphic source pixels.
        if (aspect >= target_aspect) == (preset.fit == "pad"):
            width = preset.width
            raw_height = width / aspect
            height = max(2, (math.floor(raw_height / 2) if preset.fit == "pad" else math.ceil(raw_height / 2)) * 2)
        else:
            height = preset.height
            raw_width = height * aspect
            width = max(2, (math.floor(raw_width / 2) if preset.fit == "pad" else math.ceil(raw_width / 2)) * 2)
        if max(width, height) > 16384 or width * height > 67108864:
            raise EncoderError("This crop would require an excessively large intermediate frame. Choose scale to fit and pad.")
        filters.extend([f"scale={width}:{height}", "setsar=1"])
    else:
        mode = "decrease" if preset.fit == "pad" else "increase"
        filters.append(f"scale={preset.width}:{preset.height}:force_original_aspect_ratio={mode}:force_divisible_by=2")
    filters.append(f"pad={preset.width}:{preset.height}:(ow-iw)/2:(oh-ih)/2:color=black" if preset.fit == "pad"
                   else f"crop={preset.width}:{preset.height}")
    # Keep a bounded rational filter rate. A rounded NTSC decimal can create
    # a near-2^31 MP4 time base that older decoders read with lost/reordered PTS.
    # With accepted rates <=120, this also bounds the numerator to120 million.
    rate = _fps_fraction(preset.fps)
    filters.extend(["setsar=1", f"fps={rate}:eof_action=pass", "format=yuv420p"])
    return ",".join(filters)
