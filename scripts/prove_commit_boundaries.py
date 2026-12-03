#!/usr/bin/env python3
"""Isolated real queue crash barriers. GPL-3.0-or-later.

Copyright 2026 Magic Hour. This file is not imported by the app.
"""
from __future__ import annotations

import argparse
import array
import ctypes
from datetime import datetime, timezone
import fcntl
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import select
import shutil
import signal
import sqlite3
import subprocess
import sys
import termios
import time
import traceback
import uuid

KINDS = ("running-export", "checked-receipt-written", "attempt-marker-removed",
         "committing-saved", "stage-renamed", "complete-saved-before-manifest")
CAPTIONS = b"1\r\n00:00:00,250 --> 00:00:00,750\r\nFIRST TONE\r\n\r\n2\r\n00:00:01,100 --> 00:00:01,800\r\nSECOND TONE\r\n"


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def write_json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def identity(path):
    path = Path(path)
    if path.is_symlink():
        info = path.lstat()
        return {"kind": "symlink", "target": os.readlink(path), "mtime_ns": info.st_mtime_ns}
    if not path.exists():
        return {"kind": "absent"}
    info = path.stat()
    return {"kind": "file", "sha256": sha(path), "size": info.st_size, "mtime_ns": info.st_mtime_ns}


def file_identities(root):
    return {path.relative_to(root).as_posix(): identity(path)
            for path in sorted(Path(root).rglob("*")) if path.is_file() or path.is_symlink()}


def process_identity(pid):
    value = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return {"pid": pid, "state": value[0], "parent_pid": int(value[1]), "start_ticks": value[19],
            "exe": os.readlink(f"/proc/{pid}/exe") if value[0] not in {"Z", "X"} else None,
            "command": [os.fsdecode(part) for part in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if part]}


def read_jobs(project):
    database = Path(project) / ".magic-encoder/queue.sqlite3"
    connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    try:
        return [json.loads(row[0]) for row in connection.execute("SELECT payload FROM jobs ORDER BY position,id")]
    finally:
        connection.close()


def output_for(project, job):
    return Path(project) / "delivery" / job["output_relative"]


def artifacts(project, job):
    media = output_for(project, job)
    return {name: identity(path) for name, path in {
        "media": media, "captions": media.with_suffix(".srt"), "receipt": media.parent / "receipt.json"}.items()}


def frozen(job):
    return {key: job.get(key) for key in ("id", "preset", "inspection", "adjustments", "plan",
                                         "approved", "approval_fingerprint", "approved_at")}


def worker(args):
    sys.path.insert(0, str(args.app_root))
    from magic_encoder import core
    tools = core.LocalTools(ffmpeg=str(args.ffmpeg), ffprobe=str(args.ffprobe))
    session = core.EncoderSession(args.case / "project", tools)
    source = args.case / "sources"
    project = args.case / "project"
    result = {"started_at": utc(), "operation": args.operation, "owner": process_identity(os.getpid()),
              "core_sha256": sha(core.__file__)}
    observed_children = []
    real_popen = core.subprocess.Popen
    real_atomic = core.atomic_json
    real_unlink = Path.unlink
    real_save = session._save
    real_rename = core.os.rename
    interrupted_job = None

    def hold(kind, extra=None):
        assert kind == args.kind
        jobs = session.jobs()
        assert jobs[0]["status"] == "complete", jobs
        assert jobs[1]["id"] == interrupted_job
        stage_paths = [path for path in session.staging_dir.iterdir()
                       if path.name.startswith(interrupted_job + "-")]
        assert len(stage_paths) in (0, 1), stage_paths
        data = {"at": utc(), "kind": kind, "owner": process_identity(os.getpid()),
                "children": observed_children, "jobs": jobs,
                "prior_artifacts": artifacts(project, jobs[0]),
                "current_artifacts": artifacts(project, jobs[1]),
                "originals": file_identities(source),
                "manifest": identity(session.delivery_dir / "manifest.json"),
                "manifest_payload": json.loads((session.delivery_dir / "manifest.json").read_text()),
                "stages": {str(path): file_identities(path) for path in stage_paths}}
        if extra:
            data.update(extra)
        write_json(args.case / "barrier.json", data)
        time.sleep(300)
        raise AssertionError("Outer harness did not kill owner at observed real operation")

    def observed_popen(command, *positional, **keywords):
        process = real_popen(command, *positional, **keywords)
        try:
            child = process_identity(process.pid)
        except (FileNotFoundError, ProcessLookupError):
            child = {"pid": process.pid, "observation": "exited before /proc identity read"}
        observed_children.append(child)
        with (args.case / "children.ndjson").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(child) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        if args.operation != "crash" or args.kind != "running-export" or "-progress" not in command:
            return process
        try:
            # A two-second export can finish before FFmpeg's default progress
            # interval. Pause its exact real process after its MP4 header has
            # actually been written, then resume it. This advances wall time
            # without modifying the command or supplying progress ourselves.
            header_deadline = time.monotonic() + 5
            media = Path(command[-1])
            while time.monotonic() < header_deadline:
                if media.is_file() and media.stat().st_size:
                    os.kill(process.pid, signal.SIGSTOP)
                    child = process_identity(process.pid)
                    stopped_by = time.monotonic() + 2
                    while child["state"] not in {"T", "t"} and time.monotonic() < stopped_by:
                        time.sleep(.001)
                        child = process_identity(process.pid)
                    assert child["state"] in {"T", "t"}, child
                    pause = {"started_at": utc(), "actual_output_size_before_pause": media.stat().st_size,
                             "stopped_identity": child}
                    pause_start = time.monotonic()
                    time.sleep(.7)
                    pause["actual_seconds"] = time.monotonic() - pause_start
                    os.kill(process.pid, signal.SIGCONT)
                    pause["resumed_at"] = utc()
                    break
                if process.poll() is not None:
                    raise AssertionError("Real FFmpeg exited before its actual output-header scheduling barrier")
                time.sleep(.001)
            else:
                raise AssertionError("No actual output header within five seconds")
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                count = int.from_bytes(fcntl.ioctl(process.stdout.fileno(), termios.FIONREAD, b"\0" * 4), sys.byteorder)
                if count:
                    os.kill(process.pid, signal.SIGSTOP)
                    observed = os.read(process.stdout.fileno(), count)
                    child = process_identity(process.pid)
                    stopped_by = time.monotonic() + 2
                    while child["state"] not in {"T", "t"} and time.monotonic() < stopped_by:
                        time.sleep(.001)
                        child = process_identity(process.pid)
                    assert child["state"] in {"T", "t"} and b"progress=continue" in observed and b"progress=end" not in observed, (child, observed)
                    hold("running-export", {"active_child": child, "actual_progress": observed.decode("utf-8", "replace"),
                                            "actual_stdout_bytes": len(observed), "scheduling_pause": pause})
                if process.poll() is not None:
                    raise AssertionError("Real FFmpeg exited before observed progress barrier")
                time.sleep(.001)
            raise AssertionError("No actual FFmpeg progress within thirty seconds")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)

    def is_second():
        jobs = session.jobs()
        return len(jobs) == 2 and jobs[0]["status"] == "complete" and jobs[1]["id"] == interrupted_job

    def observed_atomic(path, value):
        answer = real_atomic(path, value)
        if args.kind == "checked-receipt-written" and Path(path).name == "receipt.json" and is_second():
            assert value["job_id"] == interrupted_job and value["verification"]["ok"]
            assert (Path(path).parent / "attempt.json").is_file()
            hold("checked-receipt-written", {"forwarded_path": str(path), "forwarded_value": value})
        return answer

    def observed_unlink(path, *positional, **keywords):
        answer = real_unlink(path, *positional, **keywords)
        if args.kind == "attempt-marker-removed" and path.name == "attempt.json" and is_second():
            assert not path.exists() and (path.parent / "receipt.json").is_file()
            hold("attempt-marker-removed", {"forwarded_path": str(path)})
        return answer

    def observed_save(job):
        answer = real_save(job)
        if job["id"] == interrupted_job:
            if args.kind == "committing-saved" and job["status"] == "committing":
                assert not output_for(project, job).parent.exists()
                hold("committing-saved", {"forwarded_status": job["status"]})
            if args.kind == "complete-saved-before-manifest" and job["status"] == "complete":
                assert output_for(project, job).is_file()
                hold("complete-saved-before-manifest", {"forwarded_status": job["status"]})
        return answer

    def observed_rename(source_path, destination_path, *positional, **keywords):
        answer = real_rename(source_path, destination_path, *positional, **keywords)
        if args.kind == "stage-renamed" and Path(source_path).parent == session.staging_dir and is_second():
            assert not Path(source_path).exists() and Path(destination_path).is_dir()
            assert session.jobs()[1]["status"] == "committing"
            hold("stage-renamed", {"forwarded_source": str(source_path), "forwarded_destination": str(destination_path)})
        return answer

    try:
        # Log real resume tools too, so a failed/timed-out resume owner cannot
        # leave an unreported adopted child outside the exact cleanup ledger.
        core.subprocess.Popen = observed_popen
        if args.operation == "crash":
            preset = core.Preset(id="boundary", name="Two-second commit boundary fixture", width=640, height=360,
                                 fps=30, duration_seconds=2, min_duration=0, max_duration=3)
            choices = {name: {"captions_reviewed": True} for name in ("00_unchanged.mp4", "01_convert.mp4")}
            jobs = session.import_folder(source, [preset], choices)
            assert len(jobs) == 2 and [job["plan"]["method"] for job in jobs] == ["copy", "transcode"], jobs
            assert session.approve() == 2
            interrupted_job = jobs[1]["id"]
            session._write_manifest()
            result["manifest_before_queue"] = identity(session.delivery_dir / "manifest.json")
            core.atomic_json = observed_atomic
            Path.unlink = observed_unlink
            session._save = observed_save
            core.os.rename = observed_rename
            session.run()
            raise AssertionError("Queue finished without requested real crash barrier")
        elif args.operation == "resume":
            result["reopened_jobs"] = session.jobs()
            result["artifacts_before_resume"] = [artifacts(project, job) for job in session.jobs()]
            result["stages_before_resume"] = sorted(path.name for path in session.staging_dir.iterdir())
            session.run()
            result["jobs"] = session.jobs()
            result["verification"] = session.verify_delivery()
            result["stages_after_resume"] = sorted(path.name for path in session.staging_dir.iterdir())
            assert all(job["status"] == "complete" for job in result["jobs"]), result
            assert result["verification"].get("items_ok", result["verification"]["ok"]), result
        result["originals_after"] = file_identities(source)
        result["finished_at"] = utc()
        write_json(args.case / (args.operation + "-result.json"), result)
    finally:
        session.close()


def command(arguments, timeout=90):
    result = subprocess.run(arguments, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    if result.returncode or result.stderr.strip():
        raise AssertionError(f"Real external command failed: {arguments!r}\n{result.stderr.decode('utf-8', 'replace')[-2500:]}")
    return result.stdout


def generate_sources(args, run):
    folder = run / "source-template"
    folder.mkdir()
    commands = []
    for stem, geometry in (("00_unchanged", "640x360"), ("01_convert", "320x180")):
        destination = folder / (stem + ".mp4")
        arguments = [str(args.generator), "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
                     "-f", "lavfi", "-i", f"testsrc2=size={geometry}:rate=30:duration=2",
                     "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
                     "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20",
                     "-pix_fmt", "yuv420p", "-threads:v", "2", "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
                     "-threads:a", "2", "-t", "2", "-map_metadata", "-1", "-movflags", "+faststart", str(destination)]
        command(arguments)
        destination.with_suffix(".srt").write_bytes(CAPTIONS)
        commands.append(arguments)
    write_json(folder / "PROVENANCE.json", {"license": "CC0-1.0", "creator": "Magic Hour",
               "assets": "Original FFmpeg lavfi test pattern and synthetic sine tone; no external media",
               "duration_seconds": 2, "commands": commands, "generator": identity(args.generator),
               "captions_sha256": hashlib.sha256(CAPTIONS).hexdigest()})
    return folder


def independent_checks(args, jobs, project):
    results = []
    for job in jobs:
        path = output_for(project, job)
        probe = json.loads(command([str(args.ffprobe), "-v", "error", "-threads", "2", "-show_streams", "-show_format", "-show_frames",
                                  "-show_entries", "stream:format:frame=media_type,width,height,pix_fmt,best_effort_timestamp_time,sample_aspect_ratio",
                                  "-of", "json", str(path)]))
        streams = probe["streams"]
        assert len(streams) == 2
        video = next(stream for stream in streams if stream["codec_type"] == "video")
        audio = next(stream for stream in streams if stream["codec_type"] == "audio")
        assert (video["codec_name"], video["width"], video["height"], video["pix_fmt"]) == ("h264", 640, 360, "yuv420p")
        assert video.get("sample_aspect_ratio", "1:1") == "1:1" and video.get("field_order", "progressive") == "progressive"
        assert not any(float(side.get("rotation", 0)) for side in video.get("side_data_list", []))
        assert (audio["codec_name"], int(audio["sample_rate"]), audio["channels"]) == ("aac", 48000, 2)
        frames = [frame for frame in probe["frames"] if frame.get("media_type") == "video"]
        assert len(frames) == 60
        assert {(frame["width"], frame["height"], frame["pix_fmt"], frame.get("sample_aspect_ratio", "1:1")) for frame in frames} == {(640, 360, "yuv420p", "1:1")}
        times = [Fraction(frame["best_effort_timestamp_time"]) for frame in frames]
        assert abs(times[0]) <= Fraction(1, 1000000)
        assert all(abs((b - a) - Fraction(1, 30)) < Fraction(1, 1000000) for a, b in zip(times, times[1:]))
        assert abs(float(probe["format"]["duration"]) - 2) <= 1 / 30 + .002
        pcm = command([str(args.ffmpeg), "-v", "error", "-nostdin", "-xerror", "-err_detect", "explode", "-threads", "2",
                       "-i", str(path), "-map", "0:a:0", "-ac", "2", "-ar", "48000", "-threads", "2", "-f", "f32le", "pipe:1"])
        samples = array.array("f")
        samples.frombytes(pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        assert samples and all(math.isfinite(sample) for sample in samples)
        peak = max(abs(sample) for sample in samples)
        peak_db = 20 * math.log10(peak) if peak else -999
        assert -.9 >= peak_db >= -40 and math.sqrt(sum(sample * sample for sample in samples) / len(samples)) > .01
        assert abs(len(samples) / 96000 - 2) <= max(1 / 30, 2048 / 48000) + .002
        command([str(args.ffmpeg), "-v", "error", "-nostdin", "-xerror", "-err_detect", "explode", "-threads", "2", "-i", str(path),
                 "-map", "0:v:0", "-map", "0:a:0", "-threads", "2", "-f", "null", "pipe:1"])
        assert path.with_suffix(".srt").read_bytes() == CAPTIONS
        copied_streams = []
        for stream, encode_key in (("v:0", "video_encode"), ("a:0", "audio_encode")):
            if job["plan"][encode_key]:
                continue
            def hashes(media):
                value = json.loads(command([str(args.ffprobe), "-v", "error", "-select_streams", stream, "-show_packets",
                                           "-show_data_hash", "sha256", "-show_entries", "packet=data_hash", "-of", "json", str(media)]))
                return [packet["data_hash"] for packet in value["packets"]]
            assert hashes(path) == hashes(Path(job["source_path"]))
            copied_streams.append(stream)
        assert sha(path) == job["output_sha256"]
        if job["plan"]["method"] == "copy":
            assert sha(path) == sha(job["source_path"])
        results.append({"job_id": job["id"], "geometry": [640, 360], "actual_video_frames": len(frames),
                        "video_pts_start": str(times[0]), "video_pts_end": str(times[-1]),
                        "decoded_audio_samples_per_channel": len(samples) // 2, "sample_peak_dbfs": peak_db,
                        "strict_full_av_decode": True, "caption_cues": 2, "caption_exact_bytes": True,
                        "verified_stream_copy_packets": copied_streams, "output_sha256": sha(path)})
    return results


def launch_worker(args, case, operation, kind):
    arguments = [sys.executable, str(Path(__file__).resolve()), "--worker", "--app-root", str(args.snapshot),
                 "--case", str(case), "--operation", operation, "--kind", kind,
                 "--ffmpeg", str(args.ffmpeg), "--ffprobe", str(args.ffprobe)]
    with (case / (operation + ".stdout.log")).open("xb") as out, (case / (operation + ".stderr.log")).open("xb") as err:
        return subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=out, stderr=err, close_fds=True)


def wait_barrier(path, process, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            return json.loads(path.read_text())
        if process.poll() is not None:
            raise AssertionError(f"Owner exited {process.returncode} before barrier; see {path.parent}")
        time.sleep(.01)
    raise AssertionError(f"No requested actual barrier within {timeout} seconds")


def reap_exact(pid, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            waited, status = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return "already_reaped_or_not_child"
        if waited:
            return os.waitstatus_to_exitcode(status)
        time.sleep(.005)
    return "still_running"


def open_exact(identity_value):
    descriptor = None
    try:
        before = process_identity(identity_value["pid"])
        if before["start_ticks"] != identity_value.get("start_ticks"):
            return None
        descriptor = os.pidfd_open(before["pid"])
        after = process_identity(before["pid"])
        if after["start_ticks"] != before["start_ticks"]:
            os.close(descriptor)
            return None
        return descriptor
    except (FileNotFoundError, ProcessLookupError):
        if descriptor is not None:
            os.close(descriptor)
        return None


def audit_owned_identities(run):
    observations = []
    for case in sorted(run.iterdir()):
        if not case.is_dir() or not (case / "barrier.json").is_file():
            continue
        barrier = json.loads((case / "barrier.json").read_text())
        children = [json.loads(line) for line in (case / "children.ndjson").read_text().splitlines()]
        expected = [barrier["owner"], *children]
        resumed_result = case / "resume-result.json"
        if resumed_result.is_file():
            expected.append(json.loads(resumed_result.read_text())["owner"])
        for previous in expected:
            try:
                actual = process_identity(previous["pid"])
                same = actual["start_ticks"] == previous.get("start_ticks")
                observation = {"case": case.name, "pid": previous["pid"], "start_ticks": previous.get("start_ticks"),
                               "same_process_present": same, "numeric_pid_now": actual}
            except (FileNotFoundError, ProcessLookupError):
                observation = {"case": case.name, "pid": previous["pid"], "start_ticks": previous.get("start_ticks"),
                               "same_process_present": False, "numeric_pid_now": "absent"}
            assert not observation["same_process_present"], observation
            observations.append(observation)
    return observations


def crash_case(args, run, kind, template):
    case = run / kind
    case.mkdir()
    shutil.copytree(template, case / "sources", copy_function=shutil.copy2)
    originals = file_identities(case / "sources")
    process = launch_worker(args, case, "crash", kind)
    owner_fd = os.pidfd_open(process.pid)
    child_fds = []
    result = {"kind": kind, "started_at": utc()}
    try:
        barrier = wait_barrier(case / "barrier.json", process)
        assert process_identity(process.pid)["start_ticks"] == barrier["owner"]["start_ticks"]
        result["barrier"] = barrier
        project = case / "project"
        jobs = read_jobs(project)
        result["read_only_sqlite_at_barrier"] = jobs
        expected_status = {"running-export": "running", "checked-receipt-written": "checking",
                           "attempt-marker-removed": "checking", "committing-saved": "committing",
                           "stage-renamed": "committing", "complete-saved-before-manifest": "complete"}[kind]
        assert [job["status"] for job in jobs] == ["complete", expected_status]
        for child in barrier["children"]:
            descriptor = open_exact(child)
            if descriptor is not None:
                child_fds.append((child, descriptor))
        if kind == "running-export":
            assert len(child_fds) == 1 and child_fds[0][0]["pid"] == barrier["active_child"]["pid"]
        killed_at = time.monotonic()
        signal.pidfd_send_signal(owner_fd, signal.SIGKILL)
        assert process.wait(timeout=5) == -signal.SIGKILL
        result["owner_wait_exit"] = process.returncode
        result["owner_kill_seconds"] = time.monotonic() - killed_at
        result["children_after_parent_only_kill"] = []
        for child, descriptor in child_fds:
            exited = bool(select.select([descriptor], [], [], .5)[0])
            observation = {"child": child, "exited_without_cleanup_signal": exited,
                           "harness_cleanup_signal_required": not exited}
            if not exited:
                observation["surviving_identity"] = process_identity(child["pid"])
                signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            observation["adopted_wait_exit"] = reap_exact(child["pid"])
            assert observation["adopted_wait_exit"] != "still_running"
            result["children_after_parent_only_kill"].append(observation)
        staging = project / ".magic-encoder/staging"
        interrupted = jobs[1]
        foreign = staging / (interrupted["id"] + "-" + "a" * 32)
        foreign.mkdir()
        write_json(foreign / "attempt.json", {"job_id": "foreign-job", "source_sha256": interrupted["inspection"]["sha256"]})
        (foreign / "sentinel.txt").write_text("Foreign stage remains exact\n")
        detached = case / "detached-stage-target"
        detached.mkdir()
        (detached / "sentinel.txt").write_text("Symlink target remains exact\n")
        symbolic = staging / (interrupted["id"] + "-" + "b" * 32)
        symbolic.symlink_to(detached, target_is_directory=True)
        protected = {"foreign": file_identities(foreign), "detached": file_identities(detached), "symbolic": identity(symbolic)}
        resumed = launch_worker(args, case, "resume", kind)
        try:
            assert resumed.wait(timeout=90) == 0, f"Resume failed; see {case}"
        finally:
            if resumed.poll() is None:
                resumed.kill()
                resumed.wait(timeout=5)
        resumed_data = json.loads((case / "resume-result.json").read_text())
        result["resume"] = resumed_data
        expected_reopened = "complete" if kind in {"stage-renamed", "complete-saved-before-manifest"} else "pending"
        assert [job["status"] for job in resumed_data["reopened_jobs"]] == ["complete", expected_reopened]
        result["originals_preserved"] = originals == file_identities(case / "sources")
        result["prior_artifacts_preserved"] = barrier["prior_artifacts"] == artifacts(project, resumed_data["jobs"][0])
        result["frozen_interrupted_preserved"] = frozen(jobs[1]) == frozen(resumed_data["reopened_jobs"][1])
        result["foreign_staging_preserved"] = protected == {"foreign": file_identities(foreign), "detached": file_identities(detached), "symbolic": identity(symbolic)}
        result["committed_current_artifacts_preserved"] = (expected_reopened != "complete" or barrier["current_artifacts"] == artifacts(project, resumed_data["jobs"][1]))
        result["old_stages_after_resume"] = {path: Path(path).exists() for path in barrier["stages"]}
        assert all(result[key] for key in ("originals_preserved", "prior_artifacts_preserved", "frozen_interrupted_preserved",
                                          "foreign_staging_preserved", "committed_current_artifacts_preserved"))
        result["independent_checks"] = independent_checks(args, resumed_data["jobs"], project)
        if args.expect_fixed:
            assert all(item["exited_without_cleanup_signal"] for item in result["children_after_parent_only_kill"]), "Real media child survived owner-only SIGKILL"
            assert not any(result["old_stages_after_resume"].values()), "Owned old checked stage remains after retry"
        result["result"] = "completed"
        result["finished_at"] = utc()
        write_json(case / "receipt.json", result)
        return result
    except BaseException as error:
        result.update(result="probe_failed", error=repr(error), traceback=traceback.format_exc(), finished_at=utc())
        write_json(case / "receipt.json", result)
        raise
    finally:
        if process.poll() is None:
            signal.pidfd_send_signal(owner_fd, signal.SIGKILL)
            process.wait(timeout=5)
        for child, descriptor in child_fds:
            if not select.select([descriptor], [], [], 0)[0]:
                signal.pidfd_send_signal(descriptor, signal.SIGKILL)
            reap_exact(child["pid"])
            os.close(descriptor)
        # Failure before barrier can still report exact created children.
        children_log = case / "children.ndjson"
        if children_log.exists():
            for line in children_log.read_text().splitlines():
                child = json.loads(line)
                descriptor = open_exact(child)
                if descriptor is not None:
                    if not select.select([descriptor], [], [], 0)[0]:
                        signal.pidfd_send_signal(descriptor, signal.SIGKILL)
                    reap_exact(child["pid"])
                    os.close(descriptor)
        os.close(owner_fd)


def main(args):
    assert sys.platform.startswith("linux") and hasattr(os, "pidfd_open")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "PR_SET_CHILD_SUBREAPER")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    run = args.output / ("run-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + str(os.getpid()))
    run.mkdir()
    args.snapshot = run / "app-snapshot"
    (args.snapshot / "magic_encoder").mkdir(parents=True)
    for path in (args.app_root / "magic_encoder").glob("*.py"):
        shutil.copy2(path, args.snapshot / "magic_encoder" / path.name)
    launcher = args.app_root / "vendor/bin/magic-encoder-owned-tool"
    if launcher.is_file():
        (args.snapshot / "vendor/bin").mkdir(parents=True)
        shutil.copy2(launcher, args.snapshot / "vendor/bin" / launcher.name)
    shutil.copy2(__file__, run / "probe-recipe.py")
    before = {str(path): sha(path) for path in sorted((args.app_root / "magic_encoder").glob("*.py"))}
    receipt = {"started_at": utc(), "run": str(run), "expect_fixed": args.expect_fixed,
               "driver_sha256": sha(__file__), "isolated_subreaper_pid": os.getpid(),
               "shipping_inputs_before": before, "launcher": identity(launcher),
               "encoder": identity(args.ffmpeg), "probe": identity(args.ffprobe), "generator": identity(args.generator),
               "claim": "Real observed commit operations, independently decoded resumed outputs and exact owned process cleanup"}
    try:
        if args.expect_fixed and not launcher.is_file():
            raise AssertionError("Fixed-mode proof requires actual compiled helper; no fallback")
        template = generate_sources(args, run)
        receipt["source_template"] = file_identities(template)
        receipt["cases"] = []
        for kind in KINDS:
            result = crash_case(args, run, kind, template)
            receipt["cases"].append({"kind": kind, "receipt": str(run / kind / "receipt.json"),
                                      "sha256": sha(run / kind / "receipt.json"), "result": result["result"],
                                      "old_stages_after_resume": result["old_stages_after_resume"],
                                      "children_after_parent_only_kill": result["children_after_parent_only_kill"]})
            print(json.dumps({"at": utc(), "kind": kind, "result": result["result"]}), flush=True)
        receipt["final_owned_identity_audit"] = audit_owned_identities(run)
        receipt["result"] = "completed"
        return_code = 0
    except BaseException as error:
        receipt.update(result="probe_failed", error=repr(error), traceback=traceback.format_exc())
        return_code = 1
    receipt["shipping_inputs_after"] = {path: sha(path) for path in before}
    receipt["shipping_inputs_unchanged"] = before == receipt["shipping_inputs_after"]
    receipt["snapshot_inputs"] = {str(path.relative_to(args.snapshot)): sha(path) for path in sorted(args.snapshot.rglob("*.py"))}
    receipt["finished_at"] = utc()
    write_json(run / "receipt.json", receipt)
    print(json.dumps({"result": receipt["result"], "receipt": str(run / "receipt.json"), "error": receipt.get("error")}))
    return return_code


if __name__ == "__main__":
    root = next(p for p in Path(__file__).resolve().parents if (p / "pyproject.toml").is_file())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=root / "evidence/commit-boundaries")
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--app-root", type=Path, default=root)
    parser.add_argument("--ffmpeg", type=Path, default=(root / "vendor/bin/ffmpeg") if (root / "vendor/bin/ffmpeg").is_file() else Path(shutil.which("ffmpeg") or "/usr/bin/ffmpeg"))
    parser.add_argument("--ffprobe", type=Path, default=(root / "vendor/bin/ffprobe") if (root / "vendor/bin/ffprobe").is_file() else Path(shutil.which("ffprobe") or "/usr/bin/ffprobe"))
    parser.add_argument("--generator", type=Path, default=Path(shutil.which("ffmpeg") or "/usr/bin/ffmpeg"))
    parser.add_argument("--expect-fixed", action="store_true")
    parser.add_argument("--case", type=Path)
    parser.add_argument("--operation", choices=("crash", "resume"))
    parser.add_argument("--kind", choices=KINDS)
    options = parser.parse_args()
    if options.worker:
        worker(options)
    else:
        raise SystemExit(main(options))
