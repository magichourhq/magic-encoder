# Editing and repairing a queued delivery

The sidebar's **Edit import preset** controls set requirements for future imports. Select an unfinished queue row and use **Edit selected requirements** to change that output's saved requirements. Its destination identity stays the same, and its prior approval is cleared. Completed or active rows cannot be edited.

After repairing a local source or SRT sidecar, select its existing row and choose **Reinspect selected source**. This refreshes the media and caption observations in that row, keeps the selected requirements and explicit choices, and requires approval again. The source and proposed previews include the effective requirements and inspected source hash in their cache identity, so a repaired source produces a fresh preview.

**Cancel selected** stays available during source reinspection and output checking. An intentional reinspection cancellation is logged as cancellation, without a modal error or a successful completion message. **Retry selected** returns a cancelled export to the saved queue. Completed outputs are preserved. Closing during reinspection requests cancellation of that exact row, even if the operator selected a different row.

Loading reviewed adjustments validates every choice object, including its merged existing choices, before changing the cached import choices or any queued plan. An invalid later entry therefore cannot partially apply earlier entries. Source file cells expose their complete local source path in the tooltip.

The native action bar remains inside the supported 1060×700 minimum window. A second action row contains requirements and reinspection controls. Both detail pages scroll so their forms cannot force the queue down to one visible row. Actual private-Xvfb captures show three full queue rows at both the 1344×720 client window used on a 1366×768 desktop and the 1060×700 minimum client window. All global controls remain visible. Keyboard scrolling reaches every lower Review choices action; the queue/detail divider can be dragged to enlarge the previews. The sidebar scrolls to its lower actions when the window is short.

## Regression and native evidence

`tests/test_native_queue_replanning.py` uses actual Qt widgets, real FFmpeg media and independent system ffprobe output checks. It covers:

- Exporting an earlier success, changing the other row through the real preset dialog, repairing its media and captions, refreshing that same row and both previews, approving again, and exporting actual 216×270, 25 fps, 50-frame media. The earlier media hash and modification time remain unchanged.
- Cancelling actual 600-second output frame decoding, reaping its exact owned decoder, retrying successfully, and separately cancelling source reinspection without a modal error or a success callback.
- Rejecting invalid loaded choice values while preserving cached choices and every existing queue row.
- Keeping all queue and selected-row action buttons visible inside the 1060×700 window.

Run these checks with the repository environment:

```bash
MAGIC_ENCODER_TEST_PHASE=2 QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest tests/test_native_queue_replanning.py -q
```

The cancellation test creates its own temporary authored 600-second clip. It intentionally performs a full successful retry, so it can take several minutes on a busy machine. It needs local FFmpeg/ffprobe and Linux `/proc` for exact owned-process observations.

`scripts/capture_phase2_native.py` records the actual interaction continuously on a private Xvfb display. It closes only the display, window manager, recorder and application children it created. Use fresh output and workspace paths:

```bash
.venv/bin/python scripts/capture_phase2_native.py \
  --workspace evidence/native-phase2/new-replanning-workspace \
  --output evidence/native-phase2/new-replanning.mp4 \
  --screen 1366x768

.venv/bin/python scripts/capture_phase2_native.py \
  --workspace evidence/native-phase2/new-cancel-workspace \
  --output evidence/native-phase2/new-cancel.mp4 \
  --screen 1366x768 --cancel
```

The recorder saves source snapshots and hashes before the journey. A source change during capture returns exit75 while retaining the actual result and recording, rather than claiming proof for a newer build. Screenshots are authentic native states. Full video decode and visual review are recorded separately from the execution receipt.

These checks establish the observed local queue behavior. They do not establish Adobe preset or project compatibility, platform upload acceptance, or uninterrupted playback on every operating system.


The phase2 evidence index is `evidence/native-phase2/index.json`. The stable-source native recording `replanning-final.mp4` runs for 15.125 seconds and records actual selected-row editing and repair. `checking-cancel-final.mp4` runs for 183.75 seconds and records the full 600 second-source check/cancel/retry/reinspection journey. Its execution receipt measures 0.560 seconds for output-check cancellation and 0.429 seconds for reinspection cancellation on this host. The output-check decoder's exact PID/start identity was observed and reaped, completed media was preserved, and both source identities, including the separately borrowed authored source, stayed unchanged. These are measured local interactions, not cross-machine latency promises.

The video review receipts distinguish full decode, every-frame review around the relevant transitions, and sampled idle/progress intervals. They do not claim real-time playback verification. Historical failed harness receipts remain beside the successful replacement.
