# Actual 600-second source boundary

The actual 600-second boundary passed on the tested core `9e9f006db0e9c1704915ae3434ebdb2bd46e978da60de0ddf85cdbad6a597a79`. This is a small-raster duration/resource check, not a claim that 600 seconds of every supported resolution or codec has been benchmarked.

The original CC0 fixture recipe makes 64×64 constant-blue H.264 at exactly 30 fps, low-level deterministic noise encoded as stereo 48 kHz AAC at a requested 192 kb/s, and captions covering the first and final seconds. Actual decoded video contains 18,000 frames and ends at 600.000 seconds. The AAC is below the delivery peak ceiling. No raw audio was saved to disk.

Two versions were imported and exported in one real queue:

| Source | Actual result | Independent output proof |
| --- | --- | --- |
| MP4, video and audio headers both 600.000 s | Completed using unchanged media byte copy | Output SHA-256 equals the original; all 18,000 decoded frames and video packets checked; decoded audio contains 28,800,000 samples per channel |
| The same H.264/AAC essence in Matroska, preserving video start 0 and AAC priming at -0.021 s | Completed with H.264 stream copy and AAC re-encoding | All 18,000 video packet payloads match the source in order; every decoded video/audio timestamp checked; output audio has 28,800,016 samples per channel, including encoder rounding |

Matroska does not report the AAC `bit_rate` field in this fixture. The current conservative policy therefore cannot establish its nominal bitrate and re-encodes only audio to the approved target. Its queue method is `transcode`. Full audio/video remux was not demonstrated. This is an intentional policy limitation, not a failed export.

Both outputs have every decoded video frame at 64×64 with SAR 1:1. Their video timelines end at 600.000 seconds. The independent Matroska-derived output audio ends at 600.000166 seconds, while the unchanged MP4 audio ends at 600.000000333 seconds. Audio frame coverage, priming allowance, timestamp continuity and actual PCM sample counts passed. Independent PCM peaks were 0.114938 and 0.112813, both below -1 dBFS. The independent checker used the system FFmpeg/ffprobe 6.1.1 stack, while the app used bundled 8.0.1.

A separate actual 600.1-second video contains 18,003 frames in its header. Import rejected it after the real header probe, before any video-frame or PCM scan. The observed rejection took 0.062 seconds on this busy host. This does not claim an elapsed-time guarantee.

Resource observations use a 100 ms `/proc` sampler for the test Python process and its child processes. Full app inspection took 16.94 seconds for MP4 and 20.41 seconds for Matroska. The two-output import/export operation took 68.04 seconds. Peak sampled process-tree RSS was 76.78 MB in the app proof and 94.27 MB in independent checking. Shared pages can be counted twice and short peaks can be missed. These are observed samples, not enforced memory limits. Media processes were serial, used two codec threads and one filter thread, and ran at niceness 10. Original media/caption SHA-256 values and mtimes were preserved.

The [first receipt](../evidence/duration-limits/run-20261202T1053Z/receipt.json) retains an incorrect strict test expectation that Matroska must use full remux. Both jobs had already completed when that assertion failed. Its original bytes, exact [driver](../evidence/duration-limits/run-20261202T1053Z/tested-driver.py) and [core](../evidence/duration-limits/run-20261202T1053Z/tested-core.py) remain available. The separate [corrected verification](../evidence/duration-limits/run-20261202T1053Z/corrected-verification.json) passed all actual-output checks. It records the first receipt hash and verifies that it was not rewritten.

The standalone [generation/inspection driver](../evidence/duration-limits/prove_duration_limits.py) preserves the original strict exploration. It therefore exits 1 on the documented Matroska policy. The [independent checker](../evidence/duration-limits/check_outputs.py) records the conservative policy and verifies real retained outputs. The commands below reproduce that exact exploratory proof; the first command's assertion failure is expected, and the second command must pass:

```bash
nice -n 10 .venv/bin/python evidence/duration-limits/prove_duration_limits.py \
  --output evidence/duration-limits/new-boundary-run
nice -n 10 .venv/bin/python evidence/duration-limits/check_outputs.py \
  --receipt evidence/duration-limits/new-boundary-run/receipt.json
```

Use a new output folder per proof so earlier receipts remain intact. FFmpeg with the `lavfi` generator is required for fixture generation; the shipped restricted FFmpeg intentionally has no synthetic-source input device. The recipe and hashes are the retained reconstruction inputs for the temporary diagnostic media.

The current diagnostic workspace `/tmp/magic-encoder-duration-limit-zrs8g80u` is held for the parent agent's phase 2 cancellation-during-inspection test. Its source is `sources/exact600.mp4`; `sources/exact600.mkv` has the same video essence. Both generation and independent checker processes have exited. The [reuse hold](../evidence/duration-limits/run-20261202T1053Z/workspace-reuse-hold.json) records ownership and the fresh task-media process check. Parent owns the remaining consumer and eventual cleanup. No diagnostic files were deleted.

## Approved final-picture hold after export

Phase 3 also tested a real 600-second source converted to 30000/1001 FPS at
16×16 pixels. Both bundled FFmpeg 8.0.1 and system FFmpeg 6.1.1 exported
17,983 pictures. The exact decoded video end was `18000983/30000`, or
600.0327667 seconds. That extension is shorter than one target picture and
matches the frozen exact source-EOF count. Both independent ffprobe versions
checked every picture's geometry, sample aspect and target timing grid.
Complete strict A/V decoding and actual audio coverage/peak checks passed.
Original media and caption hashes and modification times were preserved.

This allowance applies only inside output checking and is bounded by the
approved target period. Default source inspection still rejected each extended
output as a new source beyond 600 seconds. It does not relax the public source
limit or accept arbitrary longer exports. The [two-stack receipt](../evidence/phase3-timing-implementation/terminal-hold-20261202T1645Z/receipt.json)
and [timing verification index](../evidence/phase3-timing-implementation/verification.json)
retain the measured facts, exact source identities and independent checks.
