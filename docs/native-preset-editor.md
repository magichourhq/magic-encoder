# Native delivery preset editor

The native editor exposes the complete editable delivery contract. The destination
ID stays fixed. The form includes dimensions, constant frame rate, optional exact
duration, minimum and maximum duration, H.264 quality, AAC target, sample rate,
mono or stereo channels, sample-peak ceiling, pad or crop, caption requirement,
and minimum and maximum file size in bytes.

The byte controls accept the engine's full range through 100,000,000,000 bytes.
The AAC target displays three decimal places in kb/s, preserving each whole bit
per second. Duration and peak controls display six decimal places. Existing
values beyond that display precision remain unchanged when the corresponding
control is unchanged, including a rename-only edit. Save validates the complete
candidate with the same `Preset` constructor used by the CLI. Invalid duration
or size bounds display the real native warning and keep the dialog editable.

The footer lists only fixed stream requirements. Sample rate and channel count
are visible editable fields, so a mono 32 kHz preset is represented accurately.
The form scrolls vertically; Save and Cancel stay outside the scrolling region.

Nine automated tests exercise actual Qt controls. They cover a rename preserving
a fractional frame rate, a 192123-bit AAC target, a -1.2345 dBFS ceiling, unset
exact duration, high-precision duration bounds, mono 32 kHz and file sizes above
32-bit limits. Other cases preserve zero and high-precision exact durations,
edit every contract field, recover from actual native modal validation warnings,
and reach the final controls through the native scrollbar. The original frozen
`Preset` remains unchanged after accepted and rejected edits.

The nine tests passed under XCB at 1366×768 and 1060×700. The current dialog was
also exercised with the existing real import/export and 64-row preview lifecycle
tests: eleven native tests passed together. The receipt distinguishes the final
capture metadata revision from that combined run.

Reproduce the contract checks from the repository root:

```sh
.venv/bin/python -m pytest -q tests/test_native_preset_editor.py
```

Capture the real native dialog on a bounded task-owned display:

```sh
env QT_QPA_PLATFORM=xcb \
  MAGIC_ENCODER_PRESET_EDITOR_EVIDENCE=evidence/native-preset-editor/xcb-1366x768 \
  xvfb-run -a -s '-screen 0 1366x768x24 -nolisten tcp' \
  .venv/bin/python -m pytest -q tests/test_native_preset_editor.py
```

The inspected images are current Qt renders. They are not a historical before
comparison. Exact source hashes, saved contracts, screenshot hashes and viewport
sizes are in `evidence/native-preset-editor/validation.json` and the two native
capture receipts beneath that directory.
