# The four-second delivery campaign

These original, synthetic fixtures form one folder for two delivery destinations:

| Destination | Internal delivery contract |
| --- | --- |
| Reels | 1080 × 1920, square pixels, constant 30 fps |
| LinkedIn | 1080 × 1350, square pixels, constant 25 fps |
| Both | H.264 in MP4, 8-bit yuv420p, AAC stereo at 48 kHz, maximum decoded sample peak −1 dBFS, UTF-8 SRT sidecar with matching basename |

The documented platform sources and the deliberately narrower campaign choices are pinned in the project's delivery-spec documentation. The fixture contract is a campaign choice, not a claim that either platform requires every item above. All clips are four seconds. LinkedIn requires a deliberate aspect-ratio and frame-rate conversion, including the source that can pass unchanged for Reels.

| Source | Authored condition |
| --- | --- |
| `01_wrong_dimensions.mp4` | 1280 × 720 landscape raster instead of either portrait target |
| `02_variable_fps.mp4` | Real 15 fps cadence for the first two seconds, then 30 fps, preserving variable presentation timestamps |
| `03_incorrect_rotation.mp4` | Upright portrait pixel raster with intentionally wrong 90° display-matrix rotation |
| `04_clipped_audio.mp4` | Synthesized sine hard clipped at full scale, then intentionally amplified before AAC encoding. Decoded peaks exceed full scale and the delivery ceiling |
| `05_caption_drift.mp4` | BLUE and GREEN PANEL captions start 0.6 seconds late; the AMBER PANEL cue lies beyond the end of the clip |
| `06_unchanged.mp4` | Meets the Reels media and caption contract. Eligible for a byte-for-byte file copy, subject to fresh application inspection |

Every frame has a white stepped arrow that should point toward the top of the portrait raster. A blue panel appears at 0.5–1.5 seconds, a green panel at 2.0–3.0 seconds, and an amber panel at 3.6–4.0 seconds. Corresponding captions are external sidecars. These authored panel times are the trusted semantic alignment anchors in `truth.json`. The bad-caption source contains both in-bounds semantic errors and a separate out-of-bounds error. Its explicit fixture adjustment is −600 ms followed by an explicit trim at the four-second media boundary; the latter shortens the adjusted amber cue from 3.6–4.2 to 3.6–4.0 seconds.

Timing/bounds checks alone cannot establish whether words match a real clip. The known anchors are specific to these synthetic fixtures. A general source without an oracle needs a human alignment review or an independently supplied trusted timing reference. Rotation metadata likewise cannot prove that arbitrary footage is incorrectly oriented. Lowering the clipped fixture's audio gain can satisfy a peak ceiling; it cannot recover the signal detail lost to hard clipping.

`truth.json` retains the exact generated source and SRT SHA-256 hashes, tool version, stream/container probe, frame count and presentation timestamp delta histogram, decoded sample peak and sample count, intended defects and caption anchors. No raw audio or intermediate media is retained in the receipt. FFmpeg output may differ across versions; current hashes are the receipt for this generated copy.

Regenerate the complete campaign locally:

```sh
python3 scripts/generate_fixtures.py
```

Generate a faster 180 × 320 regression variant into a separate temporary folder:

```sh
python3 scripts/generate_fixtures.py --small --output /tmp/magic-encoder-fixtures/campaign
```

The small profile is for inspection/error tests, not a conforming social-delivery package. `--only 06_unchanged` limits generation to one named fixture and writes a separate partial receipt. Generation uses the installed `ffmpeg` and `ffprobe`, two codec threads, one filter thread, original geometric patterns and synthesized tones. No downloads, network calls, external artwork, fonts, customer media or paid components are involved. Temporary generation files are removed after a successful run or handled exception.

`approved-adjustments.json` is the explicit replay choice for this authored fixture package. Loading it supplies trusted caption anchors for all six files, resets the known wrong display rotation to 0°, accepts retained source clipping distortion, and requests the caption offset and trim described above. It is specific to the known fixtures and does not authorize assumptions about arbitrary footage.

See [LICENSE](LICENSE) and [PROVENANCE.md](PROVENANCE.md) for the fixture rights.
