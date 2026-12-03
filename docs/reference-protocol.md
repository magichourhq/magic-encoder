# Reference workflows and benchmark protocol

The benchmark uses the six original, rights-cleared four-second campaign clips and same-basename SRTs pinned in [the delivery spec](delivery-spec.md), [spec.json](../fixtures/spec.json) and [truth.json](../fixtures/truth.json). The two destinations are the documented internal Reels and LinkedIn delivery contracts. This exercise does not certify a platform upload or general codec coverage.

## Adobe Media Encoder

The user waived native Adobe access. Adobe informed the familiar source, preset, destination, queue, progress and output arrangement through its official [queue lesson](https://www.adobe.com/learn/media-encoder/web/add-videos-to-render-queue), [export settings reference](https://helpx.adobe.com/media-encoder/desktop/encoding-and-exporting/export-settings-reference.html) and [interface overview](https://helpx.adobe.com/ph_fil/media-encoder/desktop/encoding-quick-start-and-basics/overview-media-encoder-user-interface.html), accessed 2026-12-02.

No native Adobe timing, screenshot, project import or `.epr` compatibility is claimed. This repository contains no Adobe binary, artwork or preset. A later native Adobe benchmark would require an already authorized licensed installation, hand-entered internal delivery contracts, untouched source fixtures, separate empty outputs, actual caption work and the same independent output checker. Encoding-only time must not be compared with checking-and-packaging time.

## Actual Shutter Encoder baseline

The [official download page](https://www.shutterencoder.com/) and [20.5 release](https://github.com/paulpacifico/shutter-encoder/releases/tag/20.5) were inspected on 2026-12-02. The [tagged README](https://raw.githubusercontent.com/paulpacifico/shutter-encoder/20.5/README.md), [license](https://raw.githubusercontent.com/paulpacifico/shutter-encoder/20.5/LICENSE.txt) and [documentation](https://www.shutterencoder.com/documentation/) were retained as the open-source baseline. The upstream app documents batch queues, presets, media inspection, lossless operations, subtitle handling, conforming and ZIP creation. A capability list does not establish compliance with this specific delivery contract. No upstream source was incorporated into Magic Encoder.

The official Linux installer identified itself as amd64. On this ARM64 DevBox, the actual native baseline used the official 20.5 jar, isolated ARM64 Temurin 25.0.5.1 and separate pinned FFmpeg source commit `34ea6f715f243890d77e44dbd8f3e8d8887d4fb1`. This was an isolated experiment, not a vendor-supported ARM64 Shutter distribution. Java, Shutter and the reference tools are not required or bundled by Magic Encoder.

The actual native actions were:

1. Start continuous recording on a task-owned Xvfb/Openbox desktop. Import all six unchanged sources through Browse.
2. Select H.264/MP4, AAC stereo 48 kHz with a 192 kb/s target, scale/pad 1080×1920 and conform to 30 fps. Save a preset and build the native render queue.
3. Export the first six-source queue. Repeat with 1080×1350 and 25 fps using native Conform → Drop.
4. Preserve the generated commands, saved settings, source hashes, actual twelve media outputs, screenshots and continuous footage. Copy the raw original SRTs afterward using explicit local filesystem operations. This was not a native caption-edit or sidecar-copy proof.
5. Independently decode the real outputs and compare geometry, timing, audio, captions and authored orientation/panel landmarks with the pinned contract.

Ctrl+S created a named `.enc` preset. A separate actual Java process selected it through My functions and restored H.264/MP4 and 1080×1920. That limited probe does not establish all seventeen Magic delivery-contract fields. Its settled evidence is [the actual restored-state screenshot](../evidence/shutter-java25-preset-reload/08-native-preset-loaded.png), not the earlier error or black-player screenshots.

The first isolated export attempt produced zero files because system FFmpeg 6.1.1 and the shipping FFmpeg 8.0.1 lack Shutter 20.5's selected `scale:scaler` option. The separate pinned reference build recovered the workflow without rewriting generated commands. An initial LinkedIn Blending attempt required omitted `minterpolate`; the actual native Drop setting then produced the twelve retained media outputs. An absent Java sound device limited source playback under Xvfb. These are recorded environment/setup limitations, not general Shutter product defects.

The selected baseline used two CPUs of affinity and a 512 MiB Java heap. Twelve real outputs were checked. Two passed the selected contract; the others retained incorrect SAR, LinkedIn 102-frame/4.080-second timing, a +1.40 dBFS clipped-source peak, raw caption drift/out-of-bounds cues or the wrong authored orientation. Magic uses explicit reviewed rotation, clipping acceptance and caption anchors; the selected Shutter run retained uncorrected source media and raw sidecars. Neither best-possible settings nor human setup speed was measured. There is no comparative encode-speed claim.

## Recorded Magic Encoder workflow

The [continuous native journey](../evidence/final-native-campaign-v8/native-continuous.mp4) starts before the first GUI and spans two distinct actual processes. The first opens the real complete preset editor and saves a named copy through the card menu. It closes completely. A fresh process selects that saved name through the actual chooser, imports all six sources into twelve destination jobs, shows blockers/warnings and real source/proposed previews, loads the reviewed fixture adjustments through the native picker, shows the −600 ms caption choice, clipping acknowledgment and unchanged-copy plan, approves and exports, runs the actual fresh folder check and creates the actual ZIP.

The recording drives the actual source application through native Qt events in two separate Linux/XCB processes. Frozen-executable/offline acceptance is a separate package check. The [native copy-plan frame](../evidence/final-native-campaign-v8/native-continuous-frames/04-reviewed-copy-plan.png) visibly shows the selected unchanged file and Method: copy.

No preset object, queue row, passing report or encoder output is injected. The [native acceptance receipt](../evidence/final-native-campaign-v8/acceptance.json) reads back the full seventeen-field preset, frozen queue snapshots, actual media/SRT/receipt bytes, compatible whole-file copy and each of the twenty-five ZIP members. The [supervisor receipt](../evidence/final-native-campaign-v8/native-continuous.supervisor.json) records the real process identities, unchanged app and original-file inputs, whole-recording decode and exact owned-process shutdown.

The actual [delivery ZIP](../evidence/final-native-campaign-v8/project/delivery.zip) and [manifest](../evidence/final-native-campaign-v8/project/delivery/manifest.json) are retained with the checked folder.

The [independent campaign result](../evidence/final-native-campaign-v8/independent-campaign-check.json) records twelve Magic passes and two passes from the retained selected Shutter workflow. The [independent campaign checker](../scripts/check_campaign_delivery.py) imports no app code. It reads current media with system FFmpeg/ffprobe 6 and the bundled 8 stack: actual frame geometry and rational PTS, frame count/end, A/V streams and coverage, strict full A/V decode and decoded PCM sample peaks. It separately reads captions against the authored bounds/anchors; known RGB orientation/panel landmarks are decoded with the first tool stack. Its scope is this pinned synthetic campaign, not general perceptual quality, intersample true peak or arbitrary semantic caption alignment.

## Replay and retained cache boundaries

[The portable artifact index](../evidence/final-native-campaign-v8/portable-artifacts.json)
maps copied files relative to the source-kit root (the directory containing
`pyproject.toml`, named `source/` inside the portable kit). Absolute executable,
media and workspace paths inside original measured receipts describe the
recording host; use this relative mapping after relocation.

[reference-benchmark.json](../evidence/reference-benchmark.json) retains exact identities and evidence paths. Original Shutter footage, exported media, presets, jar/resources, source archives and build receipts remain available. Task-owned Shutter/Java/recorder/display processes were closed. The extracted Java 25 tree and installed reference FFmpeg prefix were later retired as verified unused reproducible caches. A remaining `Library/ffmpeg` symlink does not prove a runnable reference installation. The historical replay inputs remain in the original workspace. The portable kit includes the selected footage, exported media and measured receipts, but does not include a runnable Shutter/Java installation or the optional Java/reference-FFmpeg replay archives.

To replay the historical native setup, use a fresh replay checkout and runtime tree so existing receipts and outputs stay intact. Verify and extract `evidence/baseline-runtime/downloads/temurin25-aarch64-jre.tar.gz` against the retained Java receipt. Copy the retained `.build/reference-ffmpeg/ffmpeg-34ea6f715f243890d77e44dbd8f3e8d8887d4fb1.tar.gz` into the same path in that replay checkout. First run [build_media_tools.py](../scripts/build_media_tools.py) there with its verified retained source archives to restore the x264 static dependency under `.build/media/prefix`; that build also creates shipping-tool copies only inside the replay checkout. Then run [build_reference_ffmpeg.py](../scripts/build_reference_ffmpeg.py) to create its separate reference prefix and new build receipt. Restore the recorded Java/tool paths in the fresh runtime tree. Compare the actual resulting source/build configuration and identities with the retained receipt; a new build must record its own hash rather than assume binary reproducibility. Keep the original selected Drop setting and record any changed environment. Do not substitute shipping 8.0.1 or system 6.1.1 for the incompatible `scale:scaler` command. Run [run_shutter_reference.py](../scripts/run_shutter_reference.py) with explicit Java/runtime/output paths. No cache rebuild was needed to reuse the already retained baseline or create the final comparison.
