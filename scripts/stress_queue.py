#!/usr/bin/env python3
"""Deterministic, generative real-queue regression and resource soak.

No downloads, sockets, customer media, mocks, or unlimited media processes.
Every case creates original synthetic media with at most two codec threads.
Passing workspaces are removed after sessions and child processes finish.
The first unexpected failing workspace is retained with its exact seed.
"""
from __future__ import annotations

import argparse
import array
from collections import Counter
from datetime import datetime, timezone
from fractions import Fraction
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import random
import resource
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from magic_encoder import core  # noqa: E402

STOP = threading.Event()
COLORS = {"BLUE PANEL": (29, 111, 234), "GREEN PANEL": (22, 165, 106), "AMBER PANEL": (235, 172, 22)}


def utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def call(args, *, timeout=120, binary=False):
    result = subprocess.run([str(a) for a in args], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    if result.returncode or result.stderr.strip():
        raise RuntimeError(f"Command diagnostics ({result.returncode}): {args!r}\n"
                           + result.stderr.decode(errors="replace")[-2500:])
    return result.stdout if binary else result.stdout.decode()


def json_probe(tools, path, *options):
    return json.loads(call([tools.tool("ffprobe"), "-v", "error", "-threads", "2", *options, "-of", "json", path]))


def stamp(seconds):
    millis = round(seconds * 1000)
    hours, millis = divmod(millis, 3600000)
    minutes, millis = divmod(millis, 60000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def srt_text(cues):
    return "\n\n".join(f"{i}\n{stamp(c['start'])} --> {stamp(c['end'])}\n{c['text']}"
                       for i, c in enumerate(cues, 1)) + "\n"


def read_srt(path):
    def seconds(text):
        h, m, tail = text.strip().replace(",", ".").split(":")
        return int(h) * 3600 + int(m) * 60 + float(tail)
    result = []
    for block in path.read_text(encoding="utf-8-sig").strip().split("\n\n"):
        lines = block.splitlines()
        before, after = lines[1].split(" --> ")
        result.append({"start": seconds(before), "end": seconds(after), "text": "\n".join(lines[2:])})
    return result


def metrics():
    rss = None
    statm = Path("/proc/self/statm")
    if statm.exists():
        rss = int(statm.read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    return {"rss_bytes": rss, "max_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "child_max_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
            "fd_count": len(list(Path("/proc/self/fd").iterdir())) if Path("/proc/self/fd").is_dir() else None,
            "thread_count": threading.active_count()}


def process_rows():
    rows = []
    if not Path("/proc").is_dir():
        return rows
    for path in Path("/proc").iterdir():
        if not path.name.isdigit():
            continue
        try:
            fields = (path / "stat").read_text().rsplit(")", 1)[1].split()
            rows.append({"pid": int(path.name), "ppid": int(fields[1]), "state": fields[0],
                         "command": (path / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")})
        except (OSError, IndexError):
            continue
    return rows


def descendants():
    rows = process_rows()
    owned, seen = [], {os.getpid()}
    while True:
        added = [r for r in rows if r["ppid"] in seen and r["pid"] not in seen]
        if not added:
            return owned
        owned.extend(added)
        seen.update(r["pid"] for r in added)


def encoder_pids(project):
    # A crash can reparent a surviving child, so ancestry alone is insufficient.
    # This exact unique task project path proves the process's workspace role.
    found = []
    for row in process_rows():
        try:
            args = (Path("/proc") / str(row["pid"]) / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if args and Path(os.fsdecode(args[0])).name in ("ffmpeg", "ffmpeg.exe") and any(
                os.fsencode(project) in arg for arg in args) and any(
                flag in args for flag in (b"-c:v", b"-codec:v", b"-vcodec")):
            found.append(row["pid"])
    return found


def profile_for(seed, phase):
    rng = random.Random(seed)
    mode = "normal"
    if phase >= 3 and seed % 11 == 0:
        mode = "crash"
    elif phase >= 2 and seed % 7 == 0:
        mode = "cancel"
    special = "copy" if seed % 13 == 0 else ("mov_remux" if seed % 13 == 1 else None)
    if mode != "normal":
        special = None
    source_count = 2 if mode != "normal" else (1 if special else rng.randint(1, 3))
    files = []
    for number in range(source_count):
        width, height = rng.choice([(160, 90), (128, 128), (180, 320), (216, 270), (320, 180)])
        fps = rng.choice([15, 24, 25, 30, 50, 60])
        vfr = phase >= 2 and rng.random() < .2 and special is None
        if vfr:
            fps = rng.choice([30, 50, 60])
        frames = rng.randint(fps * 3, fps * 6)
        duration = frames / fps
        extension = rng.choice(["mp4", "mov", "mkv"])
        sar = rng.choice(["1/1", "4/3", "2/1", "1/2"]) if phase >= 2 and special is None else "1/1"
        rotation = rng.choice([0, 90, 180, 270]) if phase >= 2 and special is None and extension != "mkv" else 0
        clipped = phase >= 2 and rng.random() < .12 and special is None
        channels, rate = rng.choice([1, 2]), rng.choice([32000, 44100, 48000])
        audio_codec = rng.choice(["aac", "pcm_s16le"]) if extension != "mp4" else "aac"
        if special:
            extension = "mp4" if special == "copy" else "mov"
            vfr, sar, rotation, clipped = False, "1/1", 0, False
            channels, rate, audio_codec = 2, 48000, "aac"
        end = duration if seed % 5 == 0 else duration - .08
        anchors = [{"start": round(duration * .15, 3), "end": round(duration * .35, 3), "text": "BLUE PANEL"},
                   {"start": round(duration * .55, 3), "end": round(duration * .80, 3), "text": "GREEN PANEL"},
                   {"start": round(duration - .4, 3), "end": round(end, 3), "text": "AMBER PANEL"}]
        offset = rng.choice([0, 400, 600]) if phase >= 2 and special is None else 0
        names = ["campaign", "campaign with spaces", "-leading-hyphen", "campaign Ω 🎬", "clip [v2] ; literal"]
        filename = f"{number:02}_{rng.choice(names)}.{extension}"
        relative = "nested assets Ω/" + filename if rng.random() < .35 else filename
        files.append({"name": filename, "relative": relative, "width": width, "height": height, "fps": fps, "frames": frames,
                      "duration": duration, "vfr": vfr, "sar": sar, "rotation": rotation,
                      "audio_channels": channels, "audio_rate": rate, "audio_codec": audio_codec,
                      "clipped": clipped, "caption_offset_ms": offset, "anchors": anchors,
                      "background": [rng.randint(25, 65) for _ in range(3)], "tone_hz": rng.choice([220, 330, 440, 550, 880])})
    presets = []
    count = 1 if special or mode != "normal" else rng.randint(1, 2)
    for number in range(count):
        width, height = rng.choice([(180, 320), (216, 270), (256, 144), (160, 160)])
        fps = rng.choice([24, 25, 30, "30000/1001"] if phase >= 2 else [24, 25, 30])
        if special:
            width, height, fps = files[0]["width"], files[0]["height"], files[0]["fps"]
        if mode != "normal":
            width, height, fps = 540, 960, 30  # Long enough to observe a real encode before cancel/crash.
        presets.append(core.Preset(id=f"stress-{number}", name=f"Seed {seed} destination {number}",
            width=width, height=height, fps=fps, duration_seconds=None, min_duration=2.5, max_duration=7,
            crf=rng.choice([18, 20, 23, 28]), fit=rng.choice(["pad", "crop"]) if phase == 2 else "pad",
            channels=2 if phase == 1 or special else rng.choice([1, 2]),
            sample_rate=48000 if phase == 1 or special else rng.choice([32000, 44100, 48000]),
            max_peak_dbfs=-1.0 if special else rng.choice([-1.0, -3.0, -6.0]), max_bytes=20000000).to_dict())
    return {"schema_version": 1, "seed": seed, "phase": phase, "mode": mode, "special": special,
            "sources": files, "presets": presets, "rights": "Original synthetic rectangles and tones. CC0-1.0.",
            "fault_after_export": ("media" if seed % 2 else "captions") if phase >= 3 and seed % 17 == 0 else None}


def generate_sources(work, profile, tools):
    folder = work / "source originals Ω"
    folder.mkdir()
    adjustments = {}
    for item in profile["sources"]:
        destination = folder / item["relative"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        background = "0x" + "".join(f"{value:02X}" for value in item["background"])
        video = [f"color=c={background}:s={item['width']}x{item['height']}:r={item['fps']}:d={item['duration']:.10f}",
                 "drawbox=x=iw*.46:y=ih*.1:w=iw*.08:h=ih*.4:color=white:t=fill"]
        for anchor in item["anchors"]:
            color = "0x" + "".join(f"{value:02X}" for value in COLORS[anchor["text"]])
            video.append(f"drawbox=x=iw*.1:y=ih*.65:w=iw*.8:h=ih*.22:color={color}:t=fill:enable='gte(t,{anchor['start']})*lt(t,{anchor['end']})'")
        video.append("setsar=" + item["sar"])
        if item["vfr"]:
            video.append(f"select='if(lt(t,{item['duration']/2:.10f}),not(mod(n,2)),1)'")
        audio = (f"aevalsrc='clip(1.8*sin(2*PI*{item['tone_hz']}*t),-1,1)':s={item['audio_rate']}:d={item['duration']:.10f}"
                 if item["clipped"] else f"sine=frequency={item['tone_hz']}:sample_rate={item['audio_rate']}:duration={item['duration']:.10f}")
        af = "volume=1.15" if item["clipped"] else "volume=2"
        if item["audio_channels"] == 2:
            af += ",pan=stereo|c0=c0|c1=c0"
        args = [tools.tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-threads", "2", "-filter_threads", "1",
                "-filter_complex_threads", "1", "-f", "lavfi", "-i", ",".join(video), "-f", "lavfi", "-i", audio,
                "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-threads:v", "2", "-preset", "veryfast",
                "-crf", "23", "-pix_fmt", "yuv420p", "-frames:v", str(item["frames"]), "-fps_mode", "vfr" if item["vfr"] else "cfr",
                "-c:a", item["audio_codec"], "-threads:a", "2", "-ar", str(item["audio_rate"]), "-ac", str(item["audio_channels"]), "-af", af]
        if item["audio_codec"] == "aac":
            args += ["-b:a", "192k"]
        args += ["-t", f"{item['duration']:.10f}", "-map_metadata", "-1"]
        if destination.suffix in (".mp4", ".mov"):
            args += ["-movflags", "+faststart"]
        call([*args, destination])
        if item["rotation"]:
            rotated = work / ("rotated" + destination.suffix)
            call([tools.tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-display_rotation:v:0", str(item["rotation"]),
                  "-i", destination, "-map", "0", "-c", "copy", rotated])
            rotated.replace(destination)
        cues = []
        for index, anchor in enumerate(item["anchors"]):
            cue = dict(anchor)
            cue["start"] += item["caption_offset_ms"] / 1000
            cue["end"] += item["caption_offset_ms"] / 1000
            if item["caption_offset_ms"] and index == 2:
                cue["end"] += .2
            cues.append(cue)
        destination.with_suffix(".srt").write_text(srt_text(cues), encoding="utf-8")
        adj = {"caption_anchors": item["anchors"], "caption_reference": f"Synthetic color-panel generator, deterministic seed {profile['seed']}"}
        if item["rotation"]:
            adj["rotation_override"] = 0
        if item["clipped"]:
            adj["accept_clipped"] = True
        if item["caption_offset_ms"]:
            adj.update(caption_offset_ms=-item["caption_offset_ms"], trim_captions=True)
        adjustments[item["relative"]] = adj
    (work / "adjustments.json").write_text(json.dumps(adjustments, indent=2) + "\n")
    return folder, adjustments


def input_snapshot(folder):
    return {str(p.relative_to(folder)): {"sha256": digest(p), "mtime_ns": p.stat().st_mtime_ns, "size": p.stat().st_size}
            for p in folder.rglob("*") if p.is_file()}


def packet_digest(tools, path, stream):
    data = json_probe(tools, path, "-select_streams", stream, "-show_packets", "-show_data_hash", "sha256",
                      "-show_entries", "packet=data_hash").get("packets", [])
    hashes = [p["data_hash"] for p in data]
    check(hashes, f"No encoded packets for {path.name} {stream}")
    return {"count": len(hashes), "digest": hashlib.sha256(json.dumps(hashes).encode()).hexdigest()}


def rgb_frame(tools, path, at):
    # Keep full small destination geometry so independently calculated padding
    # and panel coordinates do not inherit a second scale's rounding.
    probe = json_probe(tools, path, "-select_streams", "v:0", "-show_entries", "stream=width,height")["streams"][0]
    raw = call([tools.tool("ffmpeg"), "-v", "error", "-nostdin", "-threads", "2", "-filter_threads", "1",
                "-ss", f"{at:.6f}", "-i", path, "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], binary=True)
    check(len(raw) == probe["width"] * probe["height"] * 3, "RGB output frame is incomplete")
    return probe["width"], probe["height"], raw


def verify_job(tools, job, source_item, phase):
    output, preset = Path(job["output"]), job["preset"]
    probe = json_probe(tools, output, "-show_streams", "-show_format", "-show_frames", "-show_entries",
        "stream:format:frame=media_type,width,height,sample_aspect_ratio,best_effort_timestamp_time,interlaced_frame")
    videos = [s for s in probe["streams"] if s["codec_type"] == "video"]
    audios = [s for s in probe["streams"] if s["codec_type"] == "audio"]
    check(len(probe["streams"]) == 2 and len(videos) == len(audios) == 1, "Unexpected delivered streams")
    v, a = videos[0], audios[0]
    check((v["codec_name"], v["pix_fmt"], v["width"], v["height"]) ==
          ("h264", "yuv420p", preset["width"], preset["height"]), "Incorrect actual output video")
    check(v.get("sample_aspect_ratio", "1:1") == "1:1", "Output pixels are not square")
    check(all(float(s.get("rotation", 0)) == 0 for s in v.get("side_data_list", [])), "Output retains display rotation")
    brand = probe["format"].get("tags", {}).get("major_brand", "").strip()
    check(brand and brand != "qt", "Output is still QuickTime MOV rather than an MP4-brand file")
    check((a["codec_name"], int(a["sample_rate"]), a["channels"]) ==
          ("aac", preset["sample_rate"], preset["channels"]), "Incorrect actual output audio")
    frames = [f for f in probe["frames"] if f.get("media_type") == "video"]
    check({(f["width"], f["height"]) for f in frames} == {(preset["width"], preset["height"])}, "Decoded geometry varies")
    check(all(not f.get("interlaced_frame") and f.get("sample_aspect_ratio", "1:1") == "1:1" for f in frames), "Decoded pixel/scan properties vary")
    times = [float(f["best_effort_timestamp_time"]) for f in frames]
    step = 1 / preset["fps"]
    check(all(abs((b - a_) - step) < .001 for a_, b in zip(times, times[1:])), "Actual decoded cadence is not the preset CFR")
    check(abs(len(frames) / preset["fps"] - job["plan"]["duration"]) <= step + .003, "Actual output duration changed too far")
    check(preset["min_bytes"] <= output.stat().st_size <= preset["max_bytes"], "Actual output file size violates preset")
    check(abs(float(v.get("start_time", 0)) - float(a.get("start_time", 0))) <= step + 1024 / preset["sample_rate"] + .003,
          "Audio and video start times drift apart")
    pcm = call([tools.tool("ffmpeg"), "-v", "error", "-nostdin", "-threads", "2", "-i", output,
                "-map", "0:a:0", "-f", "f32le", "pipe:1"], binary=True)
    samples = array.array("f"); samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = max(abs(s) for s in samples)
    check(peak > .001 and 20 * math.log10(peak) <= preset["max_peak_dbfs"] + .1, "Actual decoded audio peak violates preset or is muted")
    cues = read_srt(output.with_suffix(".srt"))
    check(len(cues) == len(source_item["anchors"]), "Output lost or added captions")
    for cue, anchor in zip(cues, source_item["anchors"]):
        # Both the authored truth and SRT are millisecond timestamps. Compare
        # their integer units so an exact80ms boundary (4.140-4.060) does not
        # become an unintended failure through binary floating-point error.
        error_ms = max(abs(round(cue[k] * 1000) - round(anchor[k] * 1000)) for k in ("start", "end"))
        check(cue["text"] == anchor["text"] and error_ms <= 80,
              "Output captions differ from authored timing truth")
        check(0 <= cue["start"] < cue["end"] <= len(frames) / preset["fps"] + .001, "Actual caption is outside actual output video")
    result = {"job_id": job["id"], "method": job["plan"]["method"], "frames": len(frames), "duration": len(frames) / preset["fps"],
              "bytes": output.stat().st_size, "sha256": digest(output), "caption_sha256": digest(output.with_suffix(".srt")),
              "sample_peak_dbfs": 20 * math.log10(peak), "major_brand": brand}
    source = Path(job["source_path"])
    if job["plan"]["method"] == "copy":
        check(digest(source) == result["sha256"], "Claimed unchanged copy changed bytes")
    for stream, field in (("v:0", "video_encode"), ("a:0", "audio_encode")):
        if not job["plan"][field]:
            original, delivered = packet_digest(tools, source, stream), packet_digest(tools, output, stream)
            check(original == delivered, f"Claimed compatible {stream} stream copy changed encoded packets")
            result["stream_copy_" + stream] = delivered
    if phase >= 3:
        sar = float(Fraction(source_item["sar"]))
        dar = source_item["width"] * sar / source_item["height"]
        width, height = preset["width"], preset["height"]
        content_w = width if dar >= width / height else max(2, int(height * dar) // 2 * 2)
        content_h = height if dar < width / height else max(2, int(width / dar) // 2 * 2)
        x = width // 2
        y = min(height - 1, max(0, round((height - content_h) / 2 + content_h * .76)))
        events = []
        for anchor in source_item["anchors"]:
            at = (anchor["start"] + anchor["end"]) / 2
            w, h, rgb = rgb_frame(tools, output, at)
            offset = (y * w + x) * 3
            observed = list(rgb[offset:offset + 3])
            check(max(abs(a_ - b) for a_, b in zip(observed, COLORS[anchor["text"]])) <= 25,
                  f"Actual output pixels do not show {anchor['text']} at its delivered caption time {at:.3f}")
            events.append({"at": at, "text": anchor["text"], "rgb": observed, "point": [x, y]})
        result["decoded_color_events"] = events
    return result


def run_cancel(session, project):
    """Cancel at a real FFmpeg progress event, then retry the same queue row.

    The callback confirms that the encoder emitted progress. It deliberately
    makes no claim that the child is still running when cancellation arrives;
    the native long-running cancellation proof covers that separate contract.
    """
    def snapshot(paths):
        return {str(path): {"sha256": digest(path), "mtime_ns": path.stat().st_mtime_ns,
                            "size": path.stat().st_size}
                for path in sorted(set(paths))}

    originals = []
    for job in session.jobs():
        originals.append(Path(job["source_path"]))
        if job.get("caption_path"):
            originals.append(Path(job["caption_path"]))
    original_files = snapshot(originals)

    def first_only(event):
        if event["status"] == "complete":
            session.stop_after_current()
    session.run(on_event=first_only)
    completed = [j for j in session.jobs() if j["status"] == "complete"]
    check(completed, "Cancel case did not finish a first immutable output")
    retained_paths = []
    for job in completed:
        output = Path(job["output"])
        retained_paths.extend((output, output.parent / "receipt.json"))
        if job.get("caption_sha256"):
            retained_paths.append(output.with_suffix(".srt"))
    retained_files = snapshot(retained_paths)
    trigger = None

    def cancel_on_export_progress(event):
        nonlocal trigger
        if trigger is None and event["status"] == "running" and event["message"] == "Exporting":
            trigger = {**event, "observed_at": utc(), "method": "real_ffmpeg_progress_callback"}
            session.cancel(event["job_id"])

    session.run(on_event=cancel_on_export_progress)
    check(trigger is not None, "No real FFmpeg export progress event was observed")
    cancelled = next(j for j in session.jobs() if j["id"] == trigger["job_id"])
    check(cancelled["status"] == "cancelled", "Progress-triggered job was not cancelled")
    check(not Path(cancelled["output"]).parent.exists(), "Cancelled attempt committed an output directory")
    check(not list(session.staging_dir.glob(cancelled["id"] + "-*")), "Cancelled attempt retained owned staging files")
    check(snapshot(retained_paths) == retained_files, "Cancel changed completed media, captions, or receipt")
    check(snapshot(originals) == original_files, "Cancel changed original media or captions")
    session.retry(cancelled["id"])
    session.run()
    retried = next(j for j in session.jobs() if j["id"] == cancelled["id"])
    check(retried["status"] == "complete", "Retry did not complete the cancelled queue row")
    check(snapshot(retained_paths) == retained_files, "Retry changed completed media, captions, or receipt")
    check(snapshot(originals) == original_files, "Retry changed original media or captions")
    return {"cancelled_job_id": cancelled["id"], "completed_outputs_preserved": len(completed),
            "trigger": trigger, "original_files": original_files, "retained_files": retained_files,
            "cancelled_attempt_committed": False, "cancelled_staging_removed": True,
            "retry_status": retried["status"], "retry_attempt": retried["attempt"]}

def run_crash(project, folder, profile, adjustments):
    # A global /proc scan can outlast the entire second encode. Hold the real
    # child at its own observed progress boundary, then use that exact identity.
    # The global scan remains a post-death leak audit, never a scheduling gate.
    script = """import array,fcntl,hashlib,json,os,signal,sys,termios,time
from pathlib import Path
from magic_encoder import core
from magic_encoder.core import EncoderSession,Preset
def info(pid):
    fields=Path(f'/proc/{pid}/stat').read_text().rsplit(')',1)[1].split()
    return {'pid':pid,'state':fields[0],'parent_pid':int(fields[1]),'start_ticks':fields[19]}
def wait_stopped(process):
    deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        observed=info(process.pid)
        if observed['state'] in {'T','t'}:return observed
        if process.poll() is not None:break
        time.sleep(.001)
    raise AssertionError('Actual FFmpeg did not remain stopped at its observed progress boundary')
s=EncoderSession(Path(sys.argv[1]));barrier=Path(sys.argv[1]).parent/'crash-observed.json'
s.import_folder(Path(sys.argv[2]),[Preset.from_dict(p) for p in json.loads(sys.argv[3])],json.loads(sys.argv[4]))
actual_popen=core.subprocess.Popen
def observed_popen(command,*args,**kwargs):
    process=actual_popen(command,*args,**kwargs)
    if '-progress' not in command or not any(job['status']=='complete' for job in s.jobs()):return process
    descriptor=os.pidfd_open(process.pid)
    try:
        header_deadline=time.monotonic()+10;media=Path(command[-1])
        while time.monotonic()<header_deadline:
            if process.poll() is not None:raise AssertionError('FFmpeg exited before its actual header barrier')
            if media.is_file() and media.stat().st_size:
                signal.pidfd_send_signal(descriptor,signal.SIGSTOP);header_child=wait_stopped(process)
                header_size=media.stat().st_size;paused_at=time.monotonic();time.sleep(.7)
                pause_seconds=time.monotonic()-paused_at
                signal.pidfd_send_signal(descriptor,signal.SIGCONT);break
            time.sleep(.001)
        else:raise AssertionError('No actual FFmpeg output header')
        deadline=time.monotonic()+30;observed=b''
        while time.monotonic()<deadline:
            available=array.array('i',[0]);fcntl.ioctl(process.stdout.fileno(),termios.FIONREAD,available,True)
            if available[0]:
                signal.pidfd_send_signal(descriptor,signal.SIGSTOP);child=wait_stopped(process)
                observed+=os.read(process.stdout.fileno(),available[0])
                if b'progress=end' in observed:raise AssertionError('FFmpeg completed before interruption boundary')
                if b'progress=continue' in observed:
                    rows=s.jobs();assert rows[0]['status']=='complete' and rows[1]['status']=='running'
                    data={'owner':info(os.getpid()),'child':child,'command':command,'jobs':rows,
                          'actual_progress':observed.decode('utf-8','replace'),'actual_header_size':header_size,
                          'header_stopped_identity':header_child,'actual_header_pause_seconds':pause_seconds,
                          'ffmpeg_sha256':hashlib.sha256(Path(command[0]).read_bytes()).hexdigest()}
                    temporary=barrier.with_suffix('.tmp')
                    with temporary.open('x',encoding='utf-8') as stream:
                        json.dump(data,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
                    os.replace(temporary,barrier);time.sleep(300)
                    raise AssertionError('Outer observer did not interrupt held actual encoder')
                signal.pidfd_send_signal(descriptor,signal.SIGCONT)
            if process.poll() is not None:raise AssertionError('FFmpeg exited before actual progress was observed')
            time.sleep(.001)
        raise AssertionError('No actual FFmpeg progress within30seconds')
    finally:
        if process.poll() is None:signal.pidfd_send_signal(descriptor,signal.SIGKILL)
        process.wait(timeout=5);os.close(descriptor)
core.subprocess.Popen=observed_popen
s.approve();s.run();s.close()
"""
    runner = subprocess.Popen([sys.executable, "-c", script, str(project), str(folder), json.dumps(profile["presets"]), json.dumps(adjustments)],
                              cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    retained = {}
    child_descriptor = None
    originals = input_snapshot(folder)
    barrier_path = project.parent / "crash-observed.json"

    def snapshot(paths):
        return {str(path): {"sha256": digest(path), "mtime_ns": path.stat().st_mtime_ns, "size": path.stat().st_size}
                for path in sorted(set(paths))}

    try:
        deadline = time.monotonic() + 60
        while runner.poll() is None and time.monotonic() < deadline:
            if barrier_path.is_file():
                break
            time.sleep(.01)
        check(barrier_path.is_file(), "No actual held FFmpeg progress barrier before SIGKILL")
        barrier = json.loads(barrier_path.read_text())
        check(barrier["owner"]["pid"] == runner.pid, "Crash barrier belongs to another owner")
        child = barrier["child"]
        fields = Path(f"/proc/{child['pid']}/stat").read_text().rsplit(")", 1)[1].split()
        check(fields[19] == child["start_ticks"] and fields[0] in {"T", "t"} and int(fields[1]) == runner.pid,
              "Observed encoder identity changed before SIGKILL")
        child_descriptor = os.pidfd_open(child["pid"])
        signal.pidfd_send_signal(child_descriptor, 0)
        for receipt in (project / "delivery").rglob("receipt.json"):
            data = json.loads(receipt.read_text())
            for media in receipt.parent.glob("*.mp4"):
                check(digest(media) == data["output_sha256"], "Committed media differs before interruption")
                retained[str(media)] = data["output_sha256"]
        check(retained, "No genuine committed output before held second encode")
        retained_paths = [Path(path) for path in retained]
        retained_paths.extend(path.with_suffix(".srt") for path in list(retained_paths))
        retained_paths.extend(Path(path).parent / "receipt.json" for path in retained)
        retained_files = snapshot(retained_paths)
        os.killpg(runner.pid, signal.SIGKILL)
        runner.communicate(timeout=10)
        check(select.select([child_descriptor], [], [], 5)[0], "Held encoder did not exit after owned group SIGKILL")
        deadline = time.monotonic() + 10
        remaining = encoder_pids(project)
        while remaining and time.monotonic() < deadline:
            time.sleep(.01)
            remaining = encoder_pids(project)
        check(not remaining, "SIGKILL left an encode process alive")
        with core.EncoderSession(project) as session:
            recovered = [j["id"] for j in session.jobs() if j["status"] == "pending"]
            check(recovered, "Interrupted work was not recovered as pending")
            session.run()
        for path, expected in retained.items():
            check(digest(Path(path)) == expected, "Crash recovery changed a completed output")
        check(snapshot(retained_paths) == retained_files, "Crash recovery changed committed media/captions/receipt bytes or modification times")
        check(input_snapshot(folder) == originals, "Crash recovery changed source bytes or modification times")
        return {"real_sigkill": True, "recovered_pending_job_ids": recovered, "completed_outputs_preserved": len(retained),
                "actual_barrier": barrier, "retained_files": retained_files, "original_files": originals,
                "signal_scope": "Owned process group; separate owner-only proof establishes orphan protection",
                "cached_child_pidfd_exited": True}
    finally:
        if runner.poll() is None:
            os.killpg(runner.pid, signal.SIGKILL)
        stdout, stderr = runner.communicate(timeout=10)
        if child_descriptor is not None:
            os.close(child_descriptor)
        if runner.returncode not in (0, -signal.SIGKILL):
            raise RuntimeError("Crash runner failed: " + stderr.decode(errors="replace")[-2000:])


def run_case(work, profile, tools, independent_tools):
    # The shipping runtime deliberately excludes lavfi. The test generator
    # uses the separate installed system tool, and candidate exports still
    # exercise the exact bundled runtime selected by the application.
    folder, adjustments = generate_sources(work, profile, independent_tools)
    before = input_snapshot(folder)
    project = work / "project"
    control = {}
    if profile["mode"] == "crash":
        control = run_crash(project, folder, profile, adjustments)
    else:
        with core.EncoderSession(project, tools) as session:
            session.import_folder(folder, [core.Preset.from_dict(p) for p in profile["presets"]], adjustments)
            session.approve()
            if profile["mode"] == "cancel":
                control = run_cancel(session, project)
            else:
                session.run()
    # Reopen every project. Session ownership and durable queue are exercised
    # for ordinary cases too, rather than only at the one crash demonstration.
    with core.EncoderSession(project, tools) as session:
        jobs = session.jobs()
        check(len(jobs) == len(profile["sources"]) * len(profile["presets"]), "Durable queue lost or duplicated jobs")
        check(all(j["status"] == "complete" for j in jobs), "Queue contains incomplete jobs: " + json.dumps(
            [{"source": j["source_name"], "status": j["status"], "error": j.get("error")} for j in jobs]))
        source_map = {item["name"]: item for item in profile["sources"]}
        outputs = [verify_job(independent_tools, j, source_map[j["source_name"]], profile["phase"]) for j in jobs]
        if profile["phase"] >= 3:
            verified = session.verify_delivery()
            check(verified["ok"], "Fresh delivery verification failed")
            manifest = session.manifest()
            entries = {e["job_id"]: e for e in manifest["entries"]}
            check(set(entries) == {j["id"] for j in jobs}, "Manifest has missing or duplicate jobs")
            for job, observed in zip(jobs, outputs):
                entry = entries[job["id"]]
                check(entry["output_sha256"] == observed["sha256"] and entry["caption_sha256"] == observed["caption_sha256"],
                      "Manifest does not describe actual output bytes")
            if profile["seed"] % 3 == 0:
                package = session.package_zip()
                with zipfile.ZipFile(package) as archive:
                    check(archive.testzip() is None, "Delivery ZIP failed CRC verification")
                    for job, observed in zip(jobs, outputs):
                        check(hashlib.sha256(archive.read(job["output_relative"])).hexdigest() == observed["sha256"], "ZIP media changed bytes")
                        check(hashlib.sha256(archive.read(str(Path(job["output_relative"]).with_suffix(".srt")))).hexdigest() == observed["caption_sha256"], "ZIP captions changed bytes")
                control["zip_verified"] = True
            if profile["fault_after_export"]:
                victim = Path(jobs[0]["output"])
                if profile["fault_after_export"] == "captions":
                    victim = victim.with_suffix(".srt")
                with victim.open("ab") as target:
                    target.write(b"\nINTENTIONAL POST-COMMIT TEST MUTATION\n")
                check(not session.verify_delivery()["ok"], "Changed committed output was accepted by fresh verification")
                try:
                    session.package_zip()
                except core.EncoderError:
                    pass
                else:
                    raise AssertionError("ZIP accepted a deliberately changed committed output")
                control["intentional_mutation_rejected"] = profile["fault_after_export"]
    check(input_snapshot(folder) == before, "Application changed an original's bytes, modification time, or size")
    return {"sources": len(profile["sources"]), "outputs": outputs, "control": control,
            "workspace_bytes": sum(p.stat().st_size for p in work.rglob("*") if p.is_file())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--seed", type=int, default=202612020000)
    parser.add_argument("--cases", type=int, default=0, help="Maximum cases; zero means use --until-epoch")
    parser.add_argument("--until-epoch", type=float, help="Stop starting cases after this UTC Unix epoch")
    parser.add_argument("--output", type=Path, default=ROOT / "evidence" / "stress")
    parser.add_argument("--keep-going", action="store_true", help="Continue unique seeds after failures; final status still fails")
    parser.add_argument("--progress-every", type=int, default=10)
    args = parser.parse_args()
    if args.cases < 0 or (not args.cases and args.until_epoch is None) or args.progress_every < 1:
        parser.error("Use a positive --cases or an --until-epoch, and a positive --progress-every")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-{os.getpid()}"
    run_dir = args.output / ("run-" + run_id)
    run_dir.mkdir()
    work_root = run_dir / "work"
    work_root.mkdir()
    tools = core.LocalTools()
    generator_ffmpeg, independent_ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not generator_ffmpeg or not independent_ffprobe:
        parser.error("The development stress runner requires system ffmpeg with lavfi and system ffprobe. The app itself does not.")
    independent_tools = core.LocalTools(ffmpeg=generator_ffmpeg, ffprobe=independent_ffprobe)
    source_paths = {"core": Path(core.__file__), "script": Path(__file__)}
    source_paths.update({"app_" + path.stem: path for path in sorted((ROOT / "magic_encoder").glob("*.py"))
                         if path.name != "core.py"})
    source_bytes = {name: path.read_bytes() for name, path in source_paths.items()}
    source_hashes = {name: hashlib.sha256(data).hexdigest() for name, data in source_bytes.items()}
    snapshot_dir = args.output / "tested-sources"
    snapshot_dir.mkdir(exist_ok=True)
    snapshots = {}
    for name, data in source_bytes.items():
        snapshot = snapshot_dir / (source_hashes[name] + ".py")
        try:
            with snapshot.open("xb") as target:
                target.write(data)
        except FileExistsError:
            check(digest(snapshot) == source_hashes[name], "Tested source snapshot hash mismatch")
        snapshots[name] = str(snapshot.relative_to(args.output))
    baseline = metrics()
    summary = {"schema_version": 1, "run_id": run_id, "started_at": utc(), "phase": args.phase,
               "first_seed": args.seed, "next_seed": args.seed, "until_epoch": args.until_epoch,
               "source_sha256": source_hashes, "source_snapshots": snapshots,
               "application_sources_complete": True, "candidate_tools": tools.versions(),
               "generator_and_independent_verifier_tools": independent_tools.versions(), "baseline_resources": baseline,
               "cases_passed": 0, "cases_failed": 0, "coverage": {}, "resource_samples": []}
    started = time.monotonic()
    coverage = Counter()
    def save_summary():
        summary["elapsed_seconds"] = time.monotonic() - started
        summary["updated_at"] = utc()
        temporary = run_dir / "summary.json.tmp"
        temporary.write_text(json.dumps(summary, indent=2) + "\n")
        temporary.replace(run_dir / "summary.json")
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda signum, frame: STOP.set())
    print(json.dumps({"event": "started", "run_dir": str(run_dir), "phase": args.phase, "seed": args.seed}), flush=True)
    index, reason = 0, "case_limit"
    with (run_dir / "receipts.jsonl").open("a", encoding="utf-8") as receipts:
        while not args.cases or index < args.cases:
            if STOP.is_set():
                reason = "stop_requested"; break
            if args.until_epoch is not None and time.time() >= args.until_epoch:
                reason = "deadline"; break
            if any(digest(path) != source_hashes[name] for name, path in source_paths.items()):
                reason = "source_changed_restart_required"; break
            seed = args.seed + index
            profile = profile_for(seed, args.phase)
            work = work_root / f"case-{seed}"
            work.mkdir()
            (work / "profile.json").write_text(json.dumps(profile, indent=2) + "\n")
            receipt = {"seed": seed, "phase": args.phase, "started_at": utc(), "mode": profile["mode"],
                       "profile": profile, "source_sha256": source_hashes}
            case_started = time.monotonic()
            passed = False
            try:
                receipt["observations"] = run_case(work, profile, tools, independent_tools)
                gc.collect()
                time.sleep(.05)
                remaining = descendants()
                escaped_encoders = encoder_pids(work / "project")
                check(not remaining and not escaped_encoders,
                      "Task-owned child process leak: " + json.dumps({"descendants": remaining, "encoders": escaped_encoders})[:1000])
                current = metrics()
                check(current["rss_bytes"] is None or current["rss_bytes"] < 512 * 1024 * 1024, "Parent RSS exceeded 512 MiB for small media")
                check(current["fd_count"] is None or current["fd_count"] <= baseline["fd_count"] + 12, "File descriptor leak trend exceeded baseline +12")
                receipt.update(outcome="pass", resources=current)
                summary["cases_passed"] += 1
                passed = True
            except BaseException as error:
                receipt.update(outcome="fail", error=repr(error), traceback=traceback.format_exc()[-6000:], resources=metrics())
                summary["cases_failed"] += 1
                # Kill only descendants proven to belong to this test process.
                leaked = descendants()
                known = {child["pid"] for child in leaked}
                rows = {row["pid"]: row for row in process_rows()}
                for pid in encoder_pids(work / "project"):
                    if pid not in known and pid in rows:
                        leaked.append(rows[pid])
                for child in reversed(leaked):
                    if child["state"] != "Z":
                        try:
                            os.kill(child["pid"], signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                cleanup_deadline = time.monotonic() + 2
                while encoder_pids(work / "project") and time.monotonic() < cleanup_deadline:
                    time.sleep(.01)
                for child in leaked:
                    try:
                        os.waitpid(child["pid"], os.WNOHANG)
                    except (ChildProcessError, ProcessLookupError):
                        pass
                receipt["failed_process_cleanup"] = [{"pid": p["pid"], "state": p["state"]} for p in leaked]
                first_failure = args.output / "first-failure"
                retained_failure = first_failure
                if first_failure.exists() or first_failure.is_symlink():
                    receipt["first_failure_already_retained"] = str(first_failure)
                    retained_failure = args.output / f"failure-{seed}-{run_id}"
                # Keep every unexpected case with its exact media and source.
                # Later runs must not discard a new failure merely because
                # the earlier first-failure reconstruction is still retained.
                for name, data in source_bytes.items():
                    (work / (name + "-under-test.py")).write_bytes(data)
                (work / "failure.json").write_text(json.dumps(receipt, indent=2) + "\n")
                shutil.move(str(work), retained_failure)
                receipt["retained_workspace"] = str(retained_failure)
            finally:
                receipt.update(finished_at=utc(), elapsed_seconds=time.monotonic() - case_started)
                for item in profile["sources"]:
                    for key in ("sar", "rotation", "vfr", "audio_channels", "audio_rate", "audio_codec"):
                        coverage[f"{key}:{item[key]}"] += 1
                    coverage[f"input_geometry:{item['width']}x{item['height']}"] += 1
                    coverage[f"input_fps:{item['fps']}"] += 1
                    coverage[f"input_container:{Path(item['name']).suffix}"] += 1
                    coverage[f"caption_offset_ms:{item['caption_offset_ms']}"] += 1
                for preset in profile["presets"]:
                    coverage[f"output_geometry:{preset['width']}x{preset['height']}"] += 1
                    coverage[f"output_fps:{preset['fps']}"] += 1
                    coverage[f"fit:{preset['fit']}"] += 1
                coverage["mode:" + profile["mode"]] += 1
                if profile["special"]:
                    coverage["special:" + profile["special"]] += 1
                receipt["workspace_removed"] = False
                # All commands have returned and session contexts have closed.
                # Never remove a workspace while a task-owned child still uses it.
                if work.exists() and not descendants() and not encoder_pids(work / "project"):
                    shutil.rmtree(work)
                    receipt["workspace_removed"] = True
                if receipt.get("retained_workspace"):
                    (Path(receipt["retained_workspace"]) / "failure.json").write_text(json.dumps(receipt, indent=2) + "\n")
                receipts.write(json.dumps(receipt, ensure_ascii=False) + "\n")
                receipts.flush(); os.fsync(receipts.fileno())
                index += 1
                summary["next_seed"] = args.seed + index
                summary["coverage"] = dict(coverage)
                if index % 10 == 0 or not passed:
                    summary["resource_samples"].append({"case": index, **metrics()})
                save_summary()
                if index % args.progress_every == 0 or not passed:
                    print(json.dumps({"event": "progress", "cases": index, "passed": summary["cases_passed"], "failed": summary["cases_failed"],
                                      "next_seed": summary["next_seed"], "last_elapsed_seconds": receipt["elapsed_seconds"], "resources": receipt["resources"]}), flush=True)
            if not passed and not args.keep_going:
                reason = "unexpected_failure"; break
    summary.update(finished_at=utc(), stopped_reason=reason, final_resources=metrics())
    save_summary()
    if not any(work_root.iterdir()):
        work_root.rmdir()
    print(json.dumps({"event": "finished", "summary": str(run_dir / "summary.json"), "reason": reason,
                      "passed": summary["cases_passed"], "failed": summary["cases_failed"], "next_seed": summary["next_seed"]}), flush=True)
    return 1 if summary["cases_failed"] else (75 if reason == "source_changed_restart_required" else 0)


if __name__ == "__main__":
    raise SystemExit(main())
