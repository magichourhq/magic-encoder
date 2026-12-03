#!/usr/bin/env python3
"""Independent checker for the pinned, original six-file delivery campaign.

Standard library only. Does not import Magic Encoder, its planner, its filters,
or its verifier. This narrow fixture oracle is not a general media validator.
Reads media and emits JSON; never writes into the checked delivery or sources.
"""
from __future__ import annotations

import argparse
import array
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time

PINNED_TRUTH_SHA256 = "756d526d46a98537c529a45996d3e5fa75715a13f1978f9417cfb57870d1a7fe"
PINNED_SPEC_SHA256 = "d27dc4d919500458661ce792e4dc06662caae31c448548c74c0e64a5c75f8b1d"
COMMANDS: list[dict] = []


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def plain(path: Path, *, directory: bool = False) -> Path:
    """Reject symlinks in every component, without resolving them first."""
    path = Path(os.path.abspath(path))
    cursor = Path(path.anchor)
    for part in path.parts[1:]:
        cursor /= part
        if cursor.is_symlink():
            raise ValueError(f"Symlink path is not accepted: {cursor}")
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError(f"Missing {'directory' if directory else 'regular file'}: {path}")
    return path


def child(folder: Path, relative: str) -> Path:
    rel = PurePosixPath(relative)
    if rel.is_absolute() or not rel.parts or any(p in (".", "..") for p in rel.parts) or "\\" in relative:
        raise ValueError(f"Unsafe output path: {relative!r}")
    return plain(folder.joinpath(*rel.parts))


def identity(path: Path) -> dict:
    s = path.stat()
    return {"path": str(path), "sha256": digest(path), "size": s.st_size,
            "mtime_ns": s.st_mtime_ns, "mode": s.st_mode, "inode": s.st_ino}


def inventory(root: Path, files: set[str]) -> dict:
    """Exact bounded inventory, never following a directory or file symlink."""
    expected = set(files)
    for relative in files:
        expected.update(str(p) for p in PurePosixPath(relative).parents if str(p) != ".")
    actual, failures = {}, []
    pending = [root]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as scan:
            for entry in scan:
                path = Path(entry.path)
                rel = path.relative_to(root).as_posix()
                s = entry.stat(follow_symlinks=False)
                kind = "symlink" if entry.is_symlink() else "directory" if entry.is_dir(follow_symlinks=False) else "file" if entry.is_file(follow_symlinks=False) else "special"
                actual[rel] = {"kind":kind,"mode":s.st_mode,"size":s.st_size,"mtime_ns":s.st_mtime_ns,"inode":s.st_ino}
                if kind in ("symlink","special"):
                    failures.append(f"unsafe_inventory_entry:{rel}")
                elif kind == "directory":
                    pending.append(path)
                if len(actual) > 500:
                    raise ValueError("Campaign directory exceeds 500 entries")
    failures += [f"unlisted_inventory_entry:{p}" for p in sorted(set(actual)-expected)]
    failures += [f"missing_inventory_entry:{p}" for p in sorted(expected-set(actual))]
    failures += [f"inventory_kind_mismatch:{p}" for p in sorted(set(actual)&expected) if actual[p]["kind"] != ("file" if p in files else "directory")]
    return {"root":str(root),"entries":actual,"failures":failures}


def command(args: list[str], *, timeout: float = 90, max_bytes: int = 16 * 1024 * 1024) -> bytes:
    """Bounded capture for frame metadata and tiny RGB frames, with reaping."""
    started = time.monotonic()
    item = {"argv": args}
    COMMANDS.append(item)
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = p.communicate(timeout=timeout)
    except BaseException:
        p.kill()
        p.communicate()
        raise
    item.update(returncode=p.returncode, elapsed_seconds=round(time.monotonic()-started, 6),
                stdout_bytes=len(out), stderr=err.decode("utf-8", "replace")[-4000:])
    if p.returncode or err.strip():
        raise RuntimeError(f"Tool failed or reported a decode error: {args!r}: {item['stderr']}")
    if len(out) > max_bytes:
        raise RuntimeError("Metadata/frame capture exceeded the campaign bound")
    return out


def pcm(ffmpeg: str, media: Path) -> dict:
    """Consume float32 PCM in bounded chunks. No raw audio is saved to disk."""
    args = [ffmpeg, "-v", "error", "-xerror", "-err_detect", "explode", "-nostdin", "-threads", "2",
            "-noautorotate", "-protocol_whitelist", "file,pipe", "-i", str(media), "-map", "0:a:0", "-vn", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
    item = {"argv": args}
    COMMANDS.append(item)
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    errors = bytearray()
    def drain():
        for b in iter(lambda: p.stderr.read(4096), b""):
            errors.extend(b)
            if len(errors) > 8000:
                del errors[:-8000]
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    timer = threading.Timer(90, p.kill)
    timer.start()
    count, peak, carry = 0, 0.0, b""
    try:
        for data in iter(lambda: p.stdout.read(65536), b""):
            data = carry + data
            whole = len(data) // 4 * 4
            values = array.array("f")
            values.frombytes(data[:whole])
            if sys.byteorder != "little":
                values.byteswap()
            if any(not math.isfinite(v) for v in values):
                raise ValueError("Nonfinite decoded PCM")
            count += len(values)
            if count > 48000 * 2 * 8:
                raise ValueError("Decoded PCM exceeds eight-second campaign bound")
            peak = max(peak, max((abs(v) for v in values), default=0))
            carry = data[whole:]
        p.wait(timeout=5)
        reader.join(timeout=5)
        if p.returncode or errors or carry or not count:
            raise RuntimeError(f"PCM decode failed: {p.returncode}: {errors.decode('utf-8', 'replace')}")
        item.update(returncode=p.returncode, stdout_bytes=count*4, stderr="")
        return {"samples_interleaved": count, "peak": peak,
                "peak_dbfs": 20*math.log10(peak) if peak else None,
                "measurement": "Decoded sample peak, not true peak"}
    finally:
        timer.cancel()
        if p.poll() is None:
            p.kill()
        p.wait()
        p.stdout.close()
        p.stderr.close()
        reader.join(timeout=5)


STAMP = re.compile(r"^(\d{2}):([0-5]\d):([0-5]\d),(\d{3})$")


def millis(text: str) -> int:
    m = STAMP.fullmatch(text)
    if not m:
        raise ValueError(f"Invalid SRT timestamp: {text!r}")
    h, m, s, ms = map(int, m.groups())
    return ((h*60+m)*60+s)*1000+ms


def captions(path: Path, anchors: list[dict], duration: Fraction) -> dict:
    data = path.read_bytes()
    if len(data) > 2*1024*1024:
        raise ValueError("SRT exceeds 2 MiB")
    text = data.decode("utf-8-sig").replace("\r\n", "\n")
    cues, failures = [], []
    for block in re.split(r"\n[ \t]*\n", text.strip()):
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].isdigit() or lines[0] != str(len(cues)+1):
            raise ValueError("SRT must have sequential numbered cues and text")
        times = lines[1].split(" --> ")
        if len(times) != 2:
            raise ValueError("Invalid SRT cue timing line")
        start, end = map(millis, times)
        if start >= end or start < 0 or Fraction(end, 1000) > duration:
            failures.append("caption_out_of_actual_bounds")
        if cues and start < cues[-1]["end_ms"]:
            failures.append("caption_overlap_or_order")
        cues.append({"start_ms": start, "end_ms": end, "text": "\n".join(lines[2:])})
        if re.search(r"<[^>]*>|\{[^}]*\}",cues[-1]["text"]):
            failures.append("caption_not_plain_text")
    if len(cues) != len(anchors):
        failures.append("caption_anchor_count")
    for cue, anchor in zip(cues, anchors):
        if cue["text"] != anchor["text"] or abs(cue["start_ms"]-round(anchor["start"]*1000)) > 80 or abs(cue["end_ms"]-round(anchor["end"]*1000)) > 80:
            failures.append("caption_anchor_drift")
    return {"cues": cues, "failures": sorted(set(failures))}


def pixel_oracle(ffmpeg: str, path: Path, fixture: dict, target: dict, fit: str,
                 cues: list[dict]) -> dict:
    """Authored rectangle positions, independently projected through pad/crop.

    This code samples interior landmarks, not a generated reference image and
    not Magic Encoder's filter. RGB error allows normal YUV420 compression.
    """
    sw, sh = next((s["width"], s["height"]) for s in fixture["ffprobe"]["streams"] if s["codec_type"] == "video")
    tw, th = target["width"], target["height"]
    scale = (min if fit == "pad" else max)(tw/sw, th/sh)
    ox, oy = (tw-sw*scale)/2, (th-sh*scale)/2
    rw, rh = 216, round(th*216/tw)
    def project(x, y):
        return (round((ox+x*sw*scale)*rw/tw), round((oy+y*sh*scale)*rh/th))
    checks, failures = [], []
    anchors = fixture["caption_anchors"]
    sample_times = {(1.0, "BLUE PANEL"), (2.5, "GREEN PANEL"), (3.8, "AMBER PANEL")}
    sample_times.update(((c["start_ms"]+c["end_ms"])/2000, c["text"]) for c in cues)
    for t, expected_panel in sorted(sample_times):
        if not 0 <= t < 4:
            failures.append("pixel_cue_midpoint_out_of_bounds")
            continue
        rgb = command([ffmpeg, "-v", "error", "-nostdin", "-threads", "2", "-noautorotate", "-protocol_whitelist", "file,pipe", "-i", str(path),
                       "-ss", str(t), "-frames:v", "1", "-an", "-filter_threads", "1",
                       "-vf", f"scale={rw}:{rh}:flags=area", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], max_bytes=rw*rh*3)
        if len(rgb) != rw*rh*3:
            failures.append("pixel_frame_missing")
            continue
        def sample(x, y):
            px, py = project(x, y)
            if not 1 <= px < rw-1 or not 1 <= py < rh-1:
                raise ValueError("Authored landmark outside chosen fit; this fixture checker requires visible landmarks")
            return [int(statistics.median(rgb[(yy*rw+xx)*3+c] for yy in range(py-1, py+2) for xx in range(px-1, px+2))) for c in range(3)]
        # Top tip, broad shoulder, shaft, empty space beside shaft, and above tip.
        points = [("tip", .5, .12, (255,255,255)), ("shoulder", .415, .21, (255,255,255)),
                  ("shaft", .5, .4, (255,255,255)), ("beside_shaft", .415, .4, (23,43,77)),
                  ("above_tip", .5, .07, (23,43,77))]
        for name, x, y, expected in points:
            actual = sample(x, y)
            ok = max(abs(a-b) for a,b in zip(actual, expected)) <= 45
            checks.append({"time": t, "landmark": name, "rgb": actual, "ok": ok})
            if not ok:
                failures.append("pixel_upright_arrow")
        expected = {"BLUE PANEL": (29,111,234), "GREEN PANEL": (22,165,106), "AMBER PANEL": (235,172,22)}
        actual = sample(.5, .76)
        exp = expected.get(expected_panel)
        ok = exp is not None and max(abs(a-b) for a,b in zip(actual, exp)) <= 45
        checks.append({"time": t, "landmark": "timed_panel", "expected_panel": expected_panel, "rgb": actual, "ok": ok})
        if not ok:
            failures.append("pixel_timed_panel")
        if fit == "pad" and (abs(ox) > 5 or abs(oy) > 5):
            corner = list(rgb[(2*rw+2)*3:(2*rw+2)*3+3])
            if max(corner) > 25:
                failures.append("pixel_padding_not_black")
    return {"projection": {"fit": fit, "source_raster": [sw,sh], "ideal_scale": scale, "offset": [ox,oy], "sample_raster": [rw,rh]},
            "checks": checks, "failures": sorted(set(failures))}


def inspect(tools: tuple[str,str], media: Path, target: dict) -> dict:
    ffmpeg, ffprobe = tools
    metadata = json.loads(command([ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe", "-show_streams", "-show_format", "-show_frames",
        "-show_entries", "stream=index,codec_type,codec_name,width,height,pix_fmt,sample_aspect_ratio,field_order,time_base,start_pts,duration_ts,sample_rate,channels,bit_rate:stream_tags=rotate:stream_side_data=rotation:format=format_name,duration:frame=media_type,best_effort_timestamp,pkt_duration,duration,width,height,pix_fmt,sample_aspect_ratio,interlaced_frame,nb_samples,channels", "-of", "json", str(media)]))
    streams = metadata["streams"]
    failures = []
    video = [s for s in streams if s["codec_type"] == "video"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    if len(streams) != 2 or len(video) != 1 or len(audio) != 1:
        return {"failures": ["exactly_one_video_one_audio_required"], "streams": streams}
    v, a = video[0], audio[0]
    if v["codec_name"] != "h264" or a["codec_name"] != "aac" or (int(a["sample_rate"]), a["channels"]) != (48000,2):
        failures.append("delivery_stream_codecs_or_audio_format")
    if "mp4" not in metadata["format"]["format_name"].split(",") or media.suffix.lower() != ".mp4":
        failures.append("mp4_container")
    rotation = float(v.get("tags", {}).get("rotate", 0))
    for side in v.get("side_data_list", []):
        rotation += float(side.get("rotation", 0))
    if rotation % 360:
        failures.append("rotation_metadata")
    vf = [f for f in metadata["frames"] if f["media_type"] == "video"]
    af = [f for f in metadata["frames"] if f["media_type"] == "audio"]
    fps = Fraction(str(target["fps"]))
    vtb, atb = Fraction(v["time_base"]), Fraction(a["time_base"])
    expected_count = int(Fraction(4)*fps)
    pts = [int(f["best_effort_timestamp"])*vtb for f in vf]
    if len(pts) != expected_count:
        failures.append("exact_authored_frame_count")
    if not pts or abs(pts[0]) > Fraction(1,500):
        failures.append("video_origin")
    errors = [abs((p-pts[0])-Fraction(i,1)/fps) for i,p in enumerate(pts)] if pts else []
    if any(b <= a for a,b in zip(pts,pts[1:])) or any(e > vtb for e in errors):
        failures.append("integer_pts_target_grid")
    if (v["width"],v["height"],v["pix_fmt"],v.get("sample_aspect_ratio")) != (target["width"],target["height"],"yuv420p","1:1"):
        failures.append("header_geometry_pixel_format_sar")
    if any((f.get("width"),f.get("height"),f.get("pix_fmt"),f.get("sample_aspect_ratio"),f.get("interlaced_frame")) != (target["width"],target["height"],"yuv420p","1:1",0) for f in vf):
        failures.append("every_frame_geometry_sar_progressive")
    durations = [int(f.get("duration",f.get("pkt_duration",0)))*vtb for f in vf]
    if any(d <= 0 or abs(d-Fraction(1,1)/fps) > vtb for d in durations):
        failures.append("actual_frame_duration")
    video_end = pts[-1]+durations[-1] if pts else Fraction(0)
    if abs(video_end-Fraction(4)) > vtb:
        failures.append("actual_video_end")
    ap = [int(f["best_effort_timestamp"])*atb for f in af]
    lengths = [Fraction(int(f["nb_samples"]),48000) for f in af]
    if any(f.get("channels") != 2 for f in af):
        failures.append("every_audio_frame_channels")
    if not ap or abs(ap[0]) > Fraction(1,500):
        failures.append("audio_origin")
    gaps = [b-(a+d) for a,b,d in zip(ap, ap[1:], lengths)]
    if any(abs(g) > atb for g in gaps):
        failures.append("decoded_audio_internal_gap_or_overlap")
    audio_end = ap[-1]+lengths[-1] if ap else Fraction(0)
    if audio_end < Fraction(4)-atb or audio_end > Fraction(4)+Fraction(1024,48000):
        failures.append("decoded_audio_coverage")
    command([ffmpeg, "-v", "error", "-xerror", "-err_detect", "explode", "-nostdin", "-threads", "2", "-noautorotate", "-protocol_whitelist", "file,pipe", "-i", str(media),
             "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], max_bytes=0)
    sound = pcm(ffmpeg, media)
    if sound["samples_interleaved"] != sum(int(f["nb_samples"])*2 for f in af):
        failures.append("pcm_vs_decoded_audio_frame_sample_count")
    if sound["peak_dbfs"] is not None and sound["peak_dbfs"] > -.9:
        failures.append("decoded_sample_peak_above_minus_0_9_dbfs")
    return {"failures": sorted(set(failures)), "frame_count": len(vf), "expected_frame_count": expected_count,
            "video_time_base": str(vtb), "first_video_pts": str(pts[0]) if pts else None,
            "last_video_pts": str(pts[-1]) if pts else None, "video_end": str(video_end),
            "last_video_frame_duration": str(durations[-1]) if durations else None,
            "max_grid_error": str(max(errors)) if errors else None,
            "audio_frames": len(af), "audio_first_pts": str(ap[0]) if ap else None, "audio_end": str(audio_end),
            "max_abs_audio_gap": str(max(map(abs,gaps),default=0)), "pcm": sound,
            "streams": streams}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--truth", type=Path, required=True)
    p.add_argument("--spec", type=Path, help="Default: spec.json next to --truth")
    p.add_argument("--sources", type=Path, required=True)
    p.add_argument("--magic-manifest", type=Path)
    p.add_argument("--shutter-reels", type=Path)
    p.add_argument("--shutter-linkedin", type=Path)
    p.add_argument("--ffmpeg", default="/usr/bin/ffmpeg")
    p.add_argument("--ffprobe", default="/usr/bin/ffprobe")
    p.add_argument("--second-ffmpeg")
    p.add_argument("--second-ffprobe")
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    started = datetime.now(timezone.utc).isoformat()
    truth_path, sources = plain(args.truth), plain(args.sources, directory=True)
    spec_path = plain(args.spec or truth_path.with_name("spec.json"))
    if digest(spec_path) != PINNED_SPEC_SHA256:
        p.error("This oracle accepts only the pinned canonical spec.json")
    delivery_spec = json.loads(spec_path.read_text())
    if digest(truth_path) != PINNED_TRUTH_SHA256:
        p.error("This oracle accepts only the pinned canonical truth.json")
    truth = json.loads(truth_path.read_text())
    fixtures = {f["source"]: f for f in truth["fixtures"]}
    targets = {k:v for k,v in truth["target_contract"].items() if k != "shared"}
    toolsets = [(args.ffmpeg,args.ffprobe)]
    if bool(args.second_ffmpeg) != bool(args.second_ffprobe):
        p.error("Both second-tool options are required together")
    if args.second_ffmpeg:
        toolsets.append((args.second_ffmpeg,args.second_ffprobe))
    tools = [{"ffmpeg": identity(plain(Path(m))), "ffprobe": identity(plain(Path(q))),
              "ffmpeg_version": command([m,"-version"]).decode().splitlines()[0],
              "ffprobe_version": command([q,"-version"]).decode().splitlines()[0]} for m,q in toolsets]
    items, inputs, setup_failures = [], [truth_path, spec_path, Path(__file__).absolute()], []
    inputs.extend(plain(Path(path)) for pair in toolsets for path in pair)
    checked_folders = [sources]
    inventory_specs = [(sources,{name for f in fixtures.values() for name in (f["source"],f["captions"])})]
    for f in fixtures.values():
        media, srt = child(sources,f["source"]), child(sources,f["captions"])
        inputs.extend([media,srt])
        if digest(media) != f["source_sha256"] or digest(srt) != f["captions_sha256"]:
            raise ValueError(f"Canonical source identity changed: {media}")
    if args.magic_manifest:
        manifest = plain(args.magic_manifest)
        checked_folders.append(manifest.parent)
        inputs.append(manifest)
        doc = json.loads(manifest.read_text())
        seen = set()
        expected_files = {manifest.name}
        for entry in doc["entries"]:
            preset = entry["preset"]
            if preset.get("fit") not in ("pad", "crop"):
                setup_failures.append("manifest_unknown_fit")
                continue
            matched = [k for k,t in targets.items() if (preset["width"],preset["height"],Fraction(str(preset["fps"]))) == (t["width"],t["height"],Fraction(str(t["fps"]))) ]
            if len(matched) != 1 or entry["source"] not in fixtures:
                setup_failures.append("manifest_unknown_source_or_target_contract")
                continue
            key = (entry["source"],matched[0])
            if key in seen:
                setup_failures.append("manifest_duplicate_source_target")
            seen.add(key)
            media = child(manifest.parent, entry["output"])
            expected_files.update([entry["output"],str(PurePosixPath(entry["output"]).with_suffix(".srt")),str(PurePosixPath(entry["output"]).parent/"receipt.json")])
            receipt = media.parent/"receipt.json"
            if receipt.is_file() and not receipt.is_symlink():
                inputs.append(plain(receipt))
            items.append({"workflow":"magic", "target":matched[0], "source":entry["source"], "media":media,
                          "caption":plain(media.with_suffix(".srt")), "fit":preset["fit"], "entry":entry})
        if seen != {(s,t) for s in fixtures for t in targets}:
            setup_failures.append("manifest_missing_campaign_pairs")
        inventory_specs.append((manifest.parent,expected_files))
    if bool(args.shutter_reels) != bool(args.shutter_linkedin):
        p.error("Both Shutter destination directories are required together")
    if args.shutter_reels:
        for target, folder in [("reels",args.shutter_reels),("linkedin",args.shutter_linkedin)]:
            folder = plain(folder,directory=True)
            checked_folders.append(folder)
            inventory_specs.append((folder,{name for f in fixtures.values() for name in (f["source"],f["captions"])}))
            for source, f in fixtures.items():
                media = child(folder,source)
                items.append({"workflow":"shutter", "target":target,"source":source,"media":media,
                              "caption":child(folder,f["captions"]),"fit":"pad", "entry":None})
    if not items:
        p.error("Select Magic and/or both Shutter destinations")
    for item in items:
        inputs.extend([item["media"],item["caption"]])
    inputs = sorted(set(inputs))
    report_path = Path(os.path.abspath(args.report))
    if report_path.is_symlink() or report_path.exists():
        p.error("Report must be a new, nonsymlink evidence file")
    if any(report_path.is_relative_to(folder) for folder in checked_folders) or report_path in inputs:
        p.error("Report must be outside all checked delivery/source folders")
    # Check existing report ancestors too, so mkdir cannot follow a symlink.
    existing = report_path.parent
    while not existing.exists():
        existing = existing.parent
    plain(existing,directory=True)
    before = [identity(path) for path in inputs]
    inventory_before = [inventory(root,files) for root,files in inventory_specs]
    setup_failures.extend(f"inventory:{failure}" for result in inventory_before for failure in result["failures"])
    results = []
    for item in items:
        failures, measurements = [], []
        fixture = fixtures[item["source"]]
        target = targets[item["target"]]
        destination = next(d for d in delivery_spec["destinations"] if d["id"] == item["target"])
        record = {k:v for k,v in item.items() if k not in ("entry","media","caption")}
        record.update(media=str(item["media"]), caption=str(item["caption"]), media_sha256=digest(item["media"]), caption_sha256=digest(item["caption"]))
        if not destination["min_size_bytes"] <= item["media"].stat().st_size <= destination["max_size_bytes"]:
            failures.append("destination_file_size_bounds")
        if item["entry"]:
            entry = item["entry"]
            if record["media_sha256"] != entry.get("output_sha256") or record["caption_sha256"] != entry.get("caption_sha256") or entry.get("source_sha256") != fixture["source_sha256"]:
                failures.append("manifest_byte_identity")
            if entry.get("status") != "complete":
                failures.append("manifest_entry_not_complete")
            if entry["preset"].get("audio_bitrate") != delivery_spec["audio"]["target_bitrate_bps"]:
                failures.append("manifest_nominal_audio_target")
            try:
                receipt_path = plain(item["media"].parent/"receipt.json")
                if receipt_path.stat().st_size > 2*1024*1024:
                    raise ValueError("Receipt exceeds 2 MiB")
                receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
                if any(receipt.get(k) != v for k,v in {"job_id":entry["job_id"],"source_sha256":fixture["source_sha256"],
                       "output_sha256":record["media_sha256"],"caption_sha256":record["caption_sha256"]}.items()):
                    failures.append("receipt_byte_identity")
                if entry.get("receipt_sha256") is not None and entry["receipt_sha256"] != digest(receipt_path):
                    failures.append("manifest_receipt_byte_identity")
            except Exception as error:
                failures.append(f"receipt_invalid:{type(error).__name__}:{error}")
        if item["target"] == "reels" and fixture["reels_unchanged_candidate"] and item["workflow"] == "magic" and record["media_sha256"] != fixture["source_sha256"]:
            failures.append("compatible_reels_media_was_not_unchanged")
        try:
            cap = captions(item["caption"],fixture["caption_anchors"],Fraction(4))
            failures.extend(cap["failures"])
            record["captions"] = cap
            for tool_index, toolset in enumerate(toolsets):
                checked = inspect(toolset,item["media"],target)
                # Caption bounds use the actual decoded video end, not headers.
                if "video_end" in checked:
                    cap_actual = captions(item["caption"],fixture["caption_anchors"],Fraction(checked["video_end"]))
                    failures.extend(cap_actual["failures"])
                checked["toolset"] = tool_index
                failures.extend(checked["failures"])
                measurements.append(checked)
            pixels = pixel_oracle(toolsets[0][0], item["media"],fixture,target,item["fit"],cap["cues"])
            failures.extend(pixels["failures"])
            record["pixels"] = pixels
        except Exception as error:
            failures.append(f"checker_error:{type(error).__name__}:{error}")
        record.update(ok=not failures, failures=sorted(set(failures)), measurements=measurements)
        results.append(record)
        print(f"{item['workflow']} {item['target']} {item['source']}: {'PASS' if record['ok'] else 'FAIL'} {record['failures']}",flush=True)
    after = [identity(path) for path in inputs]
    inventory_after = [inventory(root,files) for root,files in inventory_specs]
    unchanged = before == after and inventory_before == inventory_after
    summary = {w:{"total":sum(r["workflow"]==w for r in results),"passed":sum(r["workflow"]==w and r["ok"] for r in results)} for w in sorted({r["workflow"] for r in results})}
    report = {"schema_version":1,"purpose":"Independent canonical campaign delivery oracle",
              "started_at_utc":started,"finished_at_utc":datetime.now(timezone.utc).isoformat(),
              "argv":sys.argv,"checker_sha256":digest(Path(__file__)),"truth_sha256":digest(truth_path),"spec_sha256":digest(spec_path),"tools":tools,
              "setup_failures":setup_failures,"results":results,"summary":summary,"inputs_unchanged":unchanged,
              "input_identities_before":before,"input_identities_after":after,"commands":COMMANDS,
              "inventory_before":inventory_before,"inventory_after":inventory_after,
              "limitations":["Only the pinned original six-file, four-second synthetic campaign.",
                 "RGB landmarks test authored orientation and panel timing; this is not a general perceptual quality score.",
                 "Sample peak, not intersample true peak. AAC terminal padding of up to 1024 samples is allowed.",
                 "Shutter receives unchanged copied captions and its selected saved settings; Magic uses approved correction choices. No speed comparison."]}
    report_path.parent.mkdir(parents=True,exist_ok=True)
    with report_path.open("x",encoding="utf-8") as output:
        output.write(json.dumps(report,indent=2)+"\n")
    print(json.dumps({"summary":summary,"setup_failures":setup_failures,"inputs_unchanged":unchanged,"report":str(args.report)}))
    return 0 if unchanged and not setup_failures and all(r["ok"] for r in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
