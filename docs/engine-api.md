# Engine interface

The GUI and CLI share `magic_encoder.core`. Core never imports Qt.

- `Preset`: frozen dataclass with `id`, `name`, `width`, `height`, `fps`, `duration_seconds` (optional exact target), `min_duration`, `max_duration`, `crf`, `audio_bitrate`, `sample_rate`, `channels`, `max_peak_dbfs`, `fit`, `require_captions`, `min_bytes` and `max_bytes`. Methods `to_dict()` and `from_dict(dict)` validate safe ranges.
- `default_presets() -> list[Preset]`: Reels1080x1920/30 and LinkedIn1080x1350/25. Defaults reflect the pinned four-second campaign but editable duration can be unset for source-preserving3-60sec work.
- `inspect_media(path: Path, tools=None, *, cancel_event=None) -> dict`: decoded frame timing, stream/media facts, audio peak, source SHA256 and inspection policy version. Raises `EncoderError` on unreadable/unsupported/unsafe input, or `Cancelled` on intentional cancellation. Caption discovery and checks happen separately when building the per-file plan.
- `EncoderSession(project_dir: Path, tools=None)`: owns durable queue database and `project_dir/delivery` outputs; project dir cannot be within source tree. Output path traversal/symlinks rejected.
- `import_folder(source_folder: Path, presets: list[Preset], adjustments: dict | None = None, on_event=None) -> list[dict]`: synchronous, call off GUI thread. Imports media recursively, ignores symlinks. `adjustments` maps relative source paths to per-file dictionaries.
- `jobs() -> list[dict]`: snapshots ordered queue rows. Keys `id`, `source_name`, `source_path`, `target`, `preset`, `status`, `progress`, `output`, `plan`, `error`, `inspection`, `adjustments`.
- `update_job(job_id, adjustments) -> dict`: update a pending, blocked, cancelled or failed job and replan. Choices include `caption_offset_ms` (integer), `rotation_override` (0/90/180/270 or None), `accept_clipped`, `trim_captions`, `rotation_confirmed`, `captions_reviewed`, `caption_anchors` and its described `caption_reference`. Approval is cleared; the operator reviews the new plan.
- `update_preset(job_id, preset: Preset) -> dict`: change one queued output's requirements, retaining its job and destination IDs. Replans from saved media observations and current captions, clears approval, and preserves any occupied previous output directory. Complete and active rows cannot be edited.
- `reinspect_job(job_id, on_event=None) -> dict`: force a fresh media inspection and caption discovery into the same editable row, retaining its preset and choices. Publishes complete new facts and plan together, records the old source hash and clears approval. Emits `inspecting`; per-row cancel raises `Cancelled` and retains the prior observations. An interrupted reinspection reopens blocked until explicitly inspected again.
- `approve(job_id=None) -> int`: approve currently ready fix plans, including known warnings. Returns the actual approved count. A manual blocker or stale inspection remains blocked. Job changes and individual approval event records commit together in one SQLite transaction. Completed, active and cancelled rows cannot be approved.
- `run(on_event=None)`: blocking bounded sequential export, event dictionary `job_id`, `status`, `progress`, `message`. Caller owns worker thread. Pending unapproved jobs never export.
- `cancel(job_id)`, `retry(job_id)`, `stop_after_current()`: safe per-job control. Cancellation reaches hashing and real inspection/encoding children. Once an item enters its durable commit section, a late cancel leaves that successful output intact. Retry only failed/cancelled jobs; an occupied prior path is preserved and a fresh path chosen. Completed output is never replaced.
- `manifest() -> dict`: reads queue status, observations, hashes and warnings. `all_complete` describes the queue. `items_ok`, `folder_ready` and `checked_at` describe the last explicit delivery check only while its queue fingerprint matches; otherwise they are null.
- `package_zip(*, current_outputs_only=False) -> Path`: rechecks every current output and the actual delivery folder. Default requires whole-folder readiness. Explicit current-only scope requires all current outputs to pass and records blocking excluded paths. Actual archived member hashes and names are verified before create-only publication to the first unused `delivery.zip`, `delivery-2.zip`, etc.
- `verify_delivery() -> dict`: fresh postflight and complete bounded folder inventory. Returns `items_ok`, `folder_ready`, `ok == folder_ready`, `checked_at`, per-item `results` and `inventory`. A bad current output fails only its row. Unrelated paths or bad receipts block the folder without changing good media's complete status. Originals and preserved foreign artifacts are never rewritten.
- `close()`: release session resources.

Queue-changing operations, fresh verification, packaging and close reserve the same nonblocking operation guard; competing calls raise `EncoderError` instead of waiting in a progress callback. `cancel()` and `stop_after_current()` remain available while the queue runs. Read snapshots with `jobs()`; invoke media work outside the native GUI thread.

CLI/frozen executable:

```
python -m magic_encoder                       # native GUI
python -m magic_encoder inspect FOLDER --json
python -m magic_encoder export --source FOLDER --project NEW_PROJECT --preset reels --preset linkedin --approve-fixes --accept-clipped --adjustments PATH.json
python -m magic_encoder resume --project PROJECT
python -m magic_encoder verify --project PROJECT
python -m magic_encoder package --project PROJECT
python -m magic_encoder package --project PROJECT --current-outputs-only
python -m magic_encoder --version
```

CLI has no interactive hidden permission gates. `--approve-fixes` explicitly selects listed transforms. `--accept-clipped` records retained distortion warning. Missing/invalid captions and unknown semantic drift require an explicit edit/offset/reference rather than an automatic pass. Inspect/export/verify JSON is suitable for internal regression/CI.

Named local presets use `magic_encoder.presets.PresetLibrary` and strict portable JSON. GUI and CLI save independent copies; loading a preset never edits queued snapshots. See [local preset commands and constraints](local-presets.md).

Encoded audio reserves initial headroom and is measured after export. Its fix
preview includes at most 12 dB of additional attenuation over three corrective
attempts. Correction runs only when the decoded audio peak is the sole failed
output check. Each attempt encodes audio from the original source and copies the
first export's video packets. It then repeats all output checks. Any remaining
failure prevents commitment. The final verification and manifest retain measured
peaks and applied gains; fresh delivery verification preserves this execution
history while refreshing its actual output observations. Compatible audio can
still be copied without encoding. Attenuation does not repair source clipping.
