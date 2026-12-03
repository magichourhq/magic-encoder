#!/usr/bin/env python3
"""Measure a real larger local queue, with independent decoded-output checks.

The inputs are renamed copies of the six original CC0 synthetic fixtures. This
measures queue bookkeeping and delivery checking at a larger row count. It is
not a codec-speed comparison or a claim about diverse production footage.

Run from the repository with its local Python environment:
    nice -n 10 .venv/bin/python scripts/benchmark_queue_scaling.py

The passing generated media workspace is removed after all owned processes
have exited. A failing workspace and exact tested core snapshot are retained.
"""
from __future__ import annotations

import argparse
import array
from collections import Counter
from dataclasses import replace
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def command(args: list[str], timeout: int = 180) -> bytes:
    result = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"External decoder failed: {args!r}\n"
                             + result.stderr.decode("utf-8", "replace")[-3000:])
    return result.stdout


def captions(path: Path) -> list[dict]:
    result = []
    for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8").strip()):
        lines = block.splitlines()
        assert len(lines) >= 3 and lines[0].isdigit(), f"Malformed caption: {path}"
        match = re.fullmatch(r"(\d+):(\d{2}):(\d{2}),(\d{3}) --> (\d+):(\d{2}):(\d{2}),(\d{3})", lines[1])
        assert match, f"Malformed timestamp: {path}"
        values = [int(value) for value in match.groups()]
        def seconds(v):
            return v[0] * 3600 + v[1] * 60 + v[2] + v[3] / 1000
        start, end = seconds(values[:4]), seconds(values[4:])
        assert 0 <= start < end <= 4.000001, f"Caption bounds: {path}"
        if result:
            assert result[-1]["end"] <= start, f"Caption overlap: {path}"
        result.append({"start": start, "end": end, "text": "\n".join(lines[2:])})
    assert result == [{"start": .5, "end": 1.5, "text": "BLUE PANEL"},
                      {"start": 2.0, "end": 3.0, "text": "GREEN PANEL"},
                      {"start": 3.6, "end": 4.0, "text": "AMBER PANEL"}], path
    return result


def packet_hashes(ffprobe: str, path: Path, stream: str) -> list[str]:
    raw = command([ffprobe, "-v", "error", "-threads", "2", "-select_streams", stream,
                   "-show_packets", "-show_data_hash", "sha256", "-show_entries", "packet=data_hash",
                   "-of", "json", str(path)])
    values = [packet["data_hash"] for packet in json.loads(raw)["packets"]]
    assert values, f"No encoded packet hashes in {path}"
    return values


def independent_check(ffmpeg: str, ffprobe: str, job: dict) -> dict:
    path, preset = Path(job["output"]), job["preset"]
    raw = command([ffprobe, "-v", "error", "-threads", "2", "-show_streams", "-show_format", "-show_frames",
                   "-show_entries", "stream:format:frame=media_type,width,height,pix_fmt,best_effort_timestamp_time,sample_aspect_ratio",
                   "-of", "json", str(path)])
    probe = json.loads(raw)
    assert len(probe["streams"]) == 2, "Output contains unexpected streams"
    video = next(stream for stream in probe["streams"] if stream["codec_type"] == "video")
    audio = next(stream for stream in probe["streams"] if stream["codec_type"] == "audio")
    width, height, fps = preset["width"], preset["height"], preset["fps"]
    assert (video["codec_name"], video["width"], video["height"], video["pix_fmt"]) == ("h264", width, height, "yuv420p")
    assert video.get("sample_aspect_ratio", "1:1") == "1:1"
    assert video.get("field_order", "progressive") == "progressive"
    assert not any(float(side.get("rotation", 0)) for side in video.get("side_data_list", []))
    assert (audio["codec_name"], int(audio["sample_rate"]), audio["channels"]) == ("aac", 48000, 2)
    frames = [frame for frame in probe["frames"] if frame.get("media_type") == "video"]
    assert len(frames) == round(4 * fps), f"Wrong actual frame count: {path}"
    assert {(frame["width"], frame["height"], frame["pix_fmt"]) for frame in frames} == {(width, height, "yuv420p")}
    assert {frame.get("sample_aspect_ratio", "1:1") for frame in frames} == {"1:1"}
    times = [float(frame["best_effort_timestamp_time"]) for frame in frames]
    assert abs(times[0]) < .001
    assert all(abs((second - first) - 1 / fps) < .001 for first, second in zip(times, times[1:]))
    assert abs(float(probe["format"]["duration"]) - 4) <= 1 / fps + .002
    pcm = command([ffmpeg, "-v", "error", "-nostdin", "-threads", "2", "-i", str(path),
                   "-map", "0:a:0", "-ac", "2", "-ar", "48000", "-threads", "2", "-f", "f32le", "pipe:1"])
    samples = array.array("f")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = max(abs(sample) for sample in samples)
    peak_dbfs = 20 * math.log10(peak) if peak else -999
    assert peak_dbfs <= -.9, f"Output exceeds peak limit: {path} {peak_dbfs}"
    assert math.sqrt(sum(sample * sample for sample in samples) / len(samples)) > .05
    assert abs(len(samples) / (2 * 48000) - 4) <= max(1 / fps, 2048 / 48000) + .002
    command([ffmpeg, "-v", "error", "-nostdin", "-threads", "2", "-i", str(path), "-map", "0:v:0",
             "-threads", "2", "-f", "null", "-an", "pipe:1"])
    parsed = captions(path.with_suffix(".srt"))
    copied_streams = []
    for stream, encode_key in (("v:0", "video_encode"), ("a:0", "audio_encode")):
        if not job["plan"][encode_key]:
            assert packet_hashes(ffprobe, Path(job["source_path"]), stream) == packet_hashes(ffprobe, path, stream)
            copied_streams.append(stream)
    output_hash = sha(path)
    if job["plan"]["method"] == "copy":
        assert output_hash == sha(Path(job["source_path"])), "Unchanged copy altered media bytes"
    assert output_hash == job["output_sha256"]
    return {"source": job["source_relative"], "target": job["target"], "method": job["plan"]["method"],
            "output_sha256": output_hash, "caption_sha256": sha(path.with_suffix(".srt")),
            "actual_frames": len(frames), "first_video_pts": times[0], "last_video_pts": times[-1],
            "duration_seconds": float(probe["format"]["duration"]), "decoded_sample_peak_dbfs": peak_dbfs,
            "caption_cues": len(parsed), "verified_copied_streams": copied_streams}


def owned_media_processes(workspace: Path) -> list[int]:
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            args = (entry / "cmdline").read_bytes().split(b"\0")
            if args and Path(os.fsdecode(args[0])).name in ("ffmpeg", "ffprobe") and any(
                    os.fsencode(workspace) in arg for arg in args):
                found.append(int(entry.name))
        except (OSError, ProcessLookupError):
            pass
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=int, default=32, help="Six-fixture repetitions, from 6 to 128")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence" / "queue-scaling")
    options = parser.parse_args()
    if not 6 <= options.sources <= 128:
        parser.error("Choose 6 to 128 sources for this bounded local benchmark")
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        parser.error("System FFmpeg and ffprobe with lavfi are required to generate and independently check fixtures")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    receipt_dir = options.output.resolve() / f"run-{stamp}-{os.getpid()}"
    receipt_dir.mkdir(parents=True, exist_ok=False)
    workspace = Path(tempfile.mkdtemp(prefix="queue-scaling-work-", dir=receipt_dir))
    marker = workspace / ".magic-encoder-queue-benchmark-owned"
    marker.write_text(str(receipt_dir))
    core_path = ROOT / "magic_encoder" / "core.py"
    frozen = receipt_dir / "tested-core.py"
    shutil.copyfile(core_path, frozen)
    snapshot_hash = sha(frozen)
    spec = importlib.util.spec_from_file_location("magic_encoder._queue_benchmark_core", frozen)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    tools = module.LocalTools(str(ROOT / "vendor/bin/ffmpeg"), str(ROOT / "vendor/bin/ffprobe"))
    receipt = {"schema_version": 1, "started_at": utc(), "status": "running", "requested_sources": options.sources,
               "source_profile": "Renamed repetitions of six original CC0 small synthetic campaign fixtures, 4 seconds each",
               "scope": "Actual larger queue; no comparison with another encoder or production-footage speed claim",
               "host": {"system": platform.platform(), "machine": platform.machine(), "cpu_count": os.cpu_count(),
                        "nice": os.getpriority(os.PRIO_PROCESS, 0), "free_disk_bytes_start": shutil.disk_usage(ROOT).free},
               "constraints": {"codec_threads": 2, "filter_threads": 1, "parallel_export_jobs": 1},
               "script_sha256": sha(Path(__file__)), "core_sha256_tested": snapshot_hash,
               "core_source_changed_during_run": None, "core_snapshot": frozen.name,
               "candidate_tools": tools.versions(), "independent_tools": {
                   "ffmpeg": command([ffmpeg, "-version"]).decode().splitlines()[0],
                   "ffprobe": command([ffprobe, "-version"]).decode().splitlines()[0]},
               "workspace": str(workspace), "timings_seconds": {}, "outputs": []}
    def save():
        (receipt_dir / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    save()
    try:
        started = time.monotonic()
        template = workspace / "template" / "campaign"
        generated = subprocess.run([sys.executable, str(ROOT / "scripts/generate_fixtures.py"), "--small", "--output", str(template),
                                    "--ffmpeg", ffmpeg, "--ffprobe", ffprobe], stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, timeout=180)
        (receipt_dir / "generation.log").write_text(generated.stdout + generated.stderr)
        assert generated.returncode == 0, generated.stderr
        receipt["timings_seconds"]["generate_six_templates"] = time.monotonic() - started
        source_dir = workspace / "originals Ω"
        source_dir.mkdir()
        media = sorted(template.glob("*.mp4"))
        assert len(media) == 6
        base_adjustments = json.loads((template.parent / "approved-adjustments.json").read_text())
        adjustments = {}
        for index in range(options.sources):
            original = media[index % len(media)]
            target = source_dir / f"group {index // 8:02d}" / f"clip {index:03d} Ω {original.stem}.mp4"
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(original, target)
            shutil.copyfile(original.with_suffix(".srt"), target.with_suffix(".srt"))
            adjustments[target.relative_to(source_dir).as_posix()] = base_adjustments[original.name]
        source_before = {path.relative_to(source_dir).as_posix(): {"sha256": sha(path), "mtime_ns": path.stat().st_mtime_ns}
                         for path in source_dir.rglob("*") if path.is_file()}
        presets = [replace(module.default_presets()[0], id="queue-reels", name="Queue benchmark portrait", width=180, height=320),
                   replace(module.default_presets()[1], id="queue-linkedin", name="Queue benchmark feed", width=216, height=270)]
        receipt["presets"] = [preset.to_dict() for preset in presets]
        with module.EncoderSession(workspace / "project", tools=tools) as session:
            started = time.monotonic()
            jobs = session.import_folder(source_dir, presets, adjustments)
            receipt["timings_seconds"]["import_inspect_plan"] = time.monotonic() - started
            assert len(jobs) == options.sources * 2
            assert all(job["status"] == "pending" and job["plan"]["ready"] for job in jobs), "Unexpected preflight blocker"
            started = time.monotonic()
            assert session.approve() == len(jobs)
            receipt["timings_seconds"]["explicit_batch_approval"] = time.monotonic() - started
            events = Counter()
            def event(item):
                events[item.get("status", "unknown")] += 1
            started = time.monotonic()
            session.run(on_event=event)
            receipt["timings_seconds"]["serial_export_including_commit_checks"] = time.monotonic() - started
            jobs = session.jobs()
            assert all(job["status"] == "complete" for job in jobs), json.dumps(jobs, default=str)[-6000:]
            receipt["export_counts"] = dict(Counter(job["status"] for job in jobs))
            receipt["method_counts"] = dict(Counter(job["plan"]["method"] for job in jobs))
            receipt["event_counts"] = dict(events)
            started = time.monotonic()
            fresh = session.verify_delivery()
            receipt["timings_seconds"]["fresh_application_delivery_check"] = time.monotonic() - started
            assert fresh["ok"] and len(fresh["results"]) == len(jobs)
            receipt["fresh_application_check_count"] = len(fresh["results"])
            started = time.monotonic()
            for index, job in enumerate(jobs, 1):
                receipt["outputs"].append(independent_check(ffmpeg, ffprobe, job))
                if index % 8 == 0:
                    print(json.dumps({"at": utc(), "checked_outputs": index, "total": len(jobs)}), flush=True)
                    save()
            receipt["timings_seconds"]["independent_full_decode_stream_packet_audio_caption_check"] = time.monotonic() - started
        source_after = {path.relative_to(source_dir).as_posix(): {"sha256": sha(path), "mtime_ns": path.stat().st_mtime_ns}
                        for path in source_dir.rglob("*") if path.is_file()}
        assert source_after == source_before, "Original content or modification time changed"
        receipt["original_file_count"] = len(source_before)
        receipt["originals_sha256_and_mtime_preserved"] = True
        receipt["unchanged_media_copy_count"] = sum(item["method"] == "copy" for item in receipt["outputs"])
        receipt["independent_check_count"] = len(receipt["outputs"])
        receipt["core_source_changed_during_run"] = sha(core_path) != snapshot_hash
        receipt["core_sha256_on_disk_at_end"] = sha(core_path)
        owned = owned_media_processes(workspace)
        assert not owned, f"Owned media processes still active: {owned}"
        assert marker.read_text() == str(receipt_dir)
        shutil.rmtree(workspace)
        receipt.update(status="passed", ended_at=utc(), generated_workspace_removed=True,
                       free_disk_bytes_end=shutil.disk_usage(ROOT).free)
        save()
        print(json.dumps({"status": "passed", "receipt": str(receipt_dir / "receipt.json"),
                          "source_count": options.sources, "output_count": len(receipt["outputs"]),
                          "timings_seconds": receipt["timings_seconds"]}), flush=True)
        return 0
    except BaseException as exc:
        receipt.update(status="failed", ended_at=utc(), error=str(exc), traceback=traceback.format_exc(),
                       generated_workspace_removed=False, owned_media_processes=owned_media_processes(workspace))
        save()
        print(json.dumps({"status": "failed", "receipt": str(receipt_dir / "receipt.json"), "error": str(exc)}), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
