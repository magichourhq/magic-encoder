#!/usr/bin/env python3
"""Regenerate the original, synthetic Magic Encoder delivery campaign.

No downloads or third-party footage. Requires only Python 3 and ffmpeg/ffprobe.
All media generation is bounded to two codec threads and one filter thread.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
IDS = (
    "01_wrong_dimensions", "02_variable_fps", "03_incorrect_rotation",
    "04_clipped_audio", "05_caption_drift", "06_unchanged",
)


def run(args: list[str], *, binary: bool = False) -> str | bytes:
    result = subprocess.run(args, check=False, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {args!r}\n"
                           + result.stderr.decode("utf-8", "replace")[-8000:])
    return result.stdout if binary else result.stdout.decode("utf-8", "replace")


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def timestamp(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, rest = divmod(millis, 3600000)
    minutes, rest = divmod(rest, 60000)
    secs, millis = divmod(rest, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02},{millis:03}"


def srt(cues: list[tuple[float, float, str]]) -> str:
    return "\n\n".join(f"{index}\n{timestamp(start)} --> {timestamp(end)}\n{text}"
                       for index, (start, end, text) in enumerate(cues, 1)) + "\n"


def pattern(width: int, height: int, duration: float) -> str:
    # An upright white arrow and timed colored panels provide a semantic oracle.
    # The stepped arrow uses generated rectangles, with no font or image assets.
    filters = [f"color=c=0x172B4D:s={width}x{height}:r=30:d={duration}"]
    for x, y, w, h in ((.46, .20, .08, .32), (.40, .18, .20, .06),
                       (.43, .14, .14, .06), (.46, .10, .08, .06)):
        filters.append(f"drawbox=x=iw*{x}:y=ih*{y}:w=iw*{w}:h=ih*{h}:color=white:t=fill")
    filters += [
        "drawbox=x=iw*.1:y=ih*.65:w=iw*.8:h=ih*.22:color=0x1D6FEA:t=fill:enable='gte(t,0.5)*lt(t,1.5)'",
        "drawbox=x=iw*.1:y=ih*.65:w=iw*.8:h=ih*.22:color=0x16A56A:t=fill:enable='gte(t,2.0)*lt(t,3.0)'",
        "drawbox=x=iw*.1:y=ih*.65:w=iw*.8:h=ih*.22:color=0xEBAC16:t=fill:enable='gte(t,3.6)*lt(t,4.0)'",
    ]
    return ",".join(filters)


def encode(ffmpeg: str, dest: Path, width: int, height: int, duration: float,
           *, vfr: bool = False, clipped: bool = False) -> None:
    video = pattern(width, height, duration)
    if vfr:
        # Retain every other source frame before t=2, then every frame. Actual
        # presentation timestamps alternate between 1/15s and 1/30s segments.
        video += ",select='if(lt(t,2),not(mod(n,2)),1)'"
    audio = (f"aevalsrc='clip(1.8*sin(2*PI*440*t),-1,1)':s=48000:d={duration}"
             if clipped else f"sine=frequency=440:sample_rate=48000:duration={duration}")
    # Preserve an unmistakable over-range decoded fixture after lossy AAC's
    # ringing/attenuation. The authored hard-limited waveform remains distorted.
    audio_filter = "volume=1.15,pan=stereo|c0=c0|c1=c0" if clipped else "volume=2,pan=stereo|c0=c0|c1=c0"
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-filter_threads", "1", "-filter_complex_threads", "1",
            "-f", "lavfi", "-i", video, "-f", "lavfi", "-i", audio,
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "23", "-pix_fmt", "yuv420p", "-threads:v", "2",
            "-c:a", "aac", "-b:a", "192k", "-threads:a", "2", "-ar", "48000",
            "-af", audio_filter, "-fps_mode", "vfr" if vfr else "cfr",
            "-t", str(duration), "-movflags", "+faststart", "-map_metadata", "-1", str(dest)]
    run(args)


def inspect(ffmpeg: str, ffprobe: str, path: Path) -> dict:
    probe = json.loads(run([ffprobe, "-v", "error", "-show_format", "-show_streams",
                            "-of", "json", str(path)]))
    # Save small media summaries, never raw frame/audio exports.
    frames = json.loads(run([ffprobe, "-v", "error", "-select_streams", "v:0",
                             "-show_frames", "-show_entries", "frame=best_effort_timestamp_time",
                             "-of", "json", str(path)]))["frames"]
    times = [float(f["best_effort_timestamp_time"]) for f in frames
             if "best_effort_timestamp_time" in f]
    deltas = [round(b - a, 6) for a, b in zip(times, times[1:])]
    # Quantize to microseconds for the fixture receipt only. The app must inspect
    # its own inputs rather than treating this receipt as a universal detector.
    delta_histogram = {f"{delta:.6f}": deltas.count(delta) for delta in sorted(set(deltas))}
    pcm = run([ffmpeg, "-v", "error", "-nostdin", "-threads", "2", "-i", str(path),
               "-map", "0:a:0", "-ac", "2", "-ar", "48000", "-f", "f32le", "pipe:1"], binary=True)
    samples = array.array("f")
    samples.frombytes(pcm)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = max(abs(value) for value in samples)
    return {
        "ffprobe": probe,
        "video_timing": {"frame_count": len(times), "first_pts": times[0], "last_pts": times[-1],
                         "positive_delta_seconds_histogram": delta_histogram,
                         "variable_cadence": bool(deltas and max(deltas) - min(deltas) > .002)},
        "decoded_audio": {"sample_peak": peak, "sample_peak_dbfs": 20 * math.log10(peak) if peak else None,
                          "samples_at_or_above_0_999": sum(abs(v) >= .999 for v in samples),
                          "sample_count": len(samples)},
    }


def validate_fixture(fixture_id: str, media: dict, width: int, height: int) -> None:
    video = next(stream for stream in media["ffprobe"]["streams"] if stream["codec_type"] == "video")
    audio = next(stream for stream in media["ffprobe"]["streams"] if stream["codec_type"] == "audio")
    if (video["width"], video["height"]) != (width, height):
        raise RuntimeError(f"Unexpected source geometry: {fixture_id}")
    if (audio["codec_name"], audio["sample_rate"], audio["channels"]) != ("aac", "48000", 2):
        raise RuntimeError(f"Unexpected source audio streams: {fixture_id}")
    rotation = next((side["rotation"] for side in video.get("side_data_list", []) if "rotation" in side), 0)
    if abs(rotation) != (90 if fixture_id == IDS[2] else 0):
        raise RuntimeError(f"Fixture display matrix does not match authored rotation: {fixture_id}")
    if media["video_timing"]["variable_cadence"] != (fixture_id == IDS[1]):
        raise RuntimeError(f"Fixture presentation timestamps do not match authored cadence: {fixture_id}")
    peak = media["decoded_audio"]["sample_peak_dbfs"]
    if (peak > -1) != (fixture_id == IDS[3]):
        raise RuntimeError(f"Fixture decoded peak does not match authored audio condition: {fixture_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Campaign output folder; default fixtures/campaign")
    parser.add_argument("--small", action="store_true", help="180x320 synthetic regression variant; requires --output")
    parser.add_argument("--only", choices=IDS, action="append", help="Generate selected fixture(s) only")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    options = parser.parse_args()
    if options.small and options.output is None:
        parser.error("--small requires an explicit --output so delivery fixtures are not overwritten")
    for name in (options.ffmpeg, options.ffprobe):
        if shutil.which(name) is None:
            parser.error(f"Required local program not found: {name}")
    output = (options.output or ROOT / "fixtures" / "campaign").resolve()
    output.mkdir(parents=True, exist_ok=True)
    width, height = (180, 320) if options.small else (1080, 1920)
    duration = 4.0
    selected = options.only or list(IDS)
    anchors = [{"id": "blue_panel", "start": .5, "end": 1.5, "text": "BLUE PANEL"},
               {"id": "green_panel", "start": 2.0, "end": 3.0, "text": "GREEN PANEL"},
               {"id": "amber_panel", "start": 3.6, "end": 4.0, "text": "AMBER PANEL"}]
    valid_cues = [(a["start"], a["end"], a["text"]) for a in anchors]
    defect_map = {
        IDS[0]: ["wrong_dimensions"],
        IDS[1]: ["variable_frame_rate"],
        IDS[2]: ["incorrect_rotation_metadata"],
        IDS[3]: ["clipped_source_audio", "audio_peak_above_delivery_limit"],
        IDS[4]: ["semantic_caption_drift", "caption_out_of_bounds"],
        IDS[5]: [],
    }
    fixtures = []
    commands_version = run([options.ffmpeg, "-version"]).splitlines()[0]
    with tempfile.TemporaryDirectory(prefix=".fixture-generation-", dir=output.parent) as work:
        for fixture_id in selected:
            dest = output / f"{fixture_id}.mp4"
            source_width, source_height = ((320, 180) if options.small else (1280, 720)) if fixture_id == IDS[0] else (width, height)
            staged = Path(work) / dest.name
            encode(options.ffmpeg, staged, source_width, source_height, duration,
                   vfr=fixture_id == IDS[1], clipped=fixture_id == IDS[3])
            if fixture_id == IDS[2]:
                rotated = Path(work) / "rotation-remux.mp4"
                run([options.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                     "-display_rotation:v:0", "90", "-i", str(staged), "-map", "0", "-c", "copy",
                     "-movflags", "+faststart", str(rotated)])
                rotated.replace(staged)
            staged.replace(dest)
            cues = valid_cues if fixture_id != IDS[4] else [(1.1, 2.1, "BLUE PANEL"), (2.6, 3.6, "GREEN PANEL"),
                                                           (4.2, 4.8, "AMBER PANEL")]
            caption = dest.with_suffix(".srt")
            caption.write_text(srt(cues), encoding="utf-8", newline="\n")
            media = inspect(options.ffmpeg, options.ffprobe, dest)
            validate_fixture(fixture_id, media, source_width, source_height)
            fixtures.append({"id": fixture_id, "source": dest.name, "captions": caption.name,
                             "source_sha256": sha(dest), "captions_sha256": sha(caption),
                             "size_bytes": dest.stat().st_size, "duration_seconds": duration,
                             "expected_defects": defect_map[fixture_id], "caption_anchors": anchors,
                             "caption_anchor_tolerance_seconds": .08,
                             "semantic_oracle": "Known original synthetic panel timing from this generator. Not inferred by caption timestamp checks.",
                             "reels_unchanged_candidate": fixture_id == IDS[5] and not options.small,
                             "intended_visual_orientation": "White stepped arrow points toward the top of the portrait pixel raster.",
                             **media})
            print(f"Generated and inspected {dest.name}", flush=True)
    receipt = {
        "schema_version": 1, "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "profile": "small-regression" if options.small else "delivery-campaign",
        "generator": "scripts/generate_fixtures.py", "generator_sha256": sha(Path(__file__)),
        "ffmpeg_version": commands_version, "license": "CC0-1.0", "source_assets": "None. Original synthetic rectangles and sine waves.",
        "duration_seconds": duration,
        "generation_dimensions": {"portrait": [width, height], "wrong_dimensions": [320, 180] if options.small else [1280, 720]},
        "target_contract": {
            "reels": {"width": 1080, "height": 1920, "fps": 30},
            "linkedin": {"width": 1080, "height": 1350, "fps": 25},
            "shared": {"container": "mp4", "video_codec": "h264", "pixel_format": "yuv420p", "audio_codec": "aac",
                       "audio_sample_rate": 48000, "audio_channels": 2, "max_sample_peak_dbfs": -1.0,
                       "captions": "UTF-8 SRT sidecar, matching basename, within clip, semantic oracle tolerance 0.08s"}},
        "fixtures": fixtures,
        "limits": ["Fixtures exercise this narrow contract, not all valid platform formats.",
                   "Hard clipping is intentionally generated before AAC encoding. Lowering peaks cannot restore clipped detail.",
                   "The rotation defect is known from authored truth; rotation metadata alone cannot prove a source is incorrectly oriented.",
                   "Semantic caption drift requires trusted timing anchors or human review; bounds alone cannot prove alignment.",
                   "Regenerated file hashes can differ across FFmpeg versions or encoder builds."]}
    # Partial runs remain separate receipts and never replace the complete truth.
    truth = output.parent / ("truth.json" if not options.only else "truth-partial.json")
    truth.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    adjustments = {}
    for fixture in fixtures:
        values = {"caption_anchors": fixture["caption_anchors"],
                  "caption_reference": "Original synthetic panel timing from fixtures/truth.json"}
        if fixture["id"] == IDS[2]:
            values["rotation_override"] = 0
        elif fixture["id"] == IDS[3]:
            values["accept_clipped"] = True
        elif fixture["id"] == IDS[4]:
            values.update({"caption_offset_ms": -600, "trim_captions": True})
        adjustments[fixture["source"]] = values
    adjustment_file = output.parent / ("approved-adjustments.json" if not options.only else "approved-adjustments-partial.json")
    adjustment_file.write_text(json.dumps(adjustments, indent=2) + "\n", encoding="utf-8")
    print(f"Receipt: {truth}", flush=True)


if __name__ == "__main__":
    main()
