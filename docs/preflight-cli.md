# Check a source folder without exporting

`preflight` uses the same inspection and proposed-fix planner as the native queue. It writes a JSON report to stdout. It creates one private temporary project outside the source folder, closes that project's database, and removes the temporary project before returning. It never approves a plan or runs an export. Source media and SRT bytes and modification times stay unchanged.

From the source checkout:

```bash
.venv/bin/python -m magic_encoder preflight --source /absolute/path/campaign --preset reels --preset linkedin > preflight.json
```

Use `magic-encoder preflight` with an installed command or the executable in the portable package. Omit `--preset` to check both built-in destinations. Use `--preset-file /absolute/path/presets.json` for one JSON preset object or a list of one to 16 presets. Every destination needs a distinct `id`. Select either built-in presets or a preset file in a single invocation.

For example, this small internal two-second delivery contract is useful with authored regression media:

```json
{
  "id": "review-portrait",
  "name": "Portrait review delivery",
  "width": 180,
  "height": 320,
  "fps": 30,
  "duration_seconds": 2,
  "min_duration": 1,
  "max_duration": 3,
  "require_captions": true
}
```

Optional `--adjustments /absolute/path/choices.json` has the same per-source format as export. Keys are source-relative paths, including subfolders. The complete preset and adjustment batch is validated before private project creation. These choices only affect the proposed plan:

```json
{
  "clip.mp4": {
    "caption_offset_ms": -600,
    "trim_captions": true,
    "caption_anchors": [
      {"text": "BLUE PANEL", "start": 0.5, "end": 1.5}
    ],
    "caption_reference": "Approved authored BLUE panel timing"
  }
}
```

`--accept-clipped` acknowledges a retained source-clipping warning in the proposed plan. Lowering the peak cannot restore clipped samples. A plan that needs attenuation still counts as a source mismatch.

| Report field | Meaning |
| --- | --- |
| `ok` | At least one file/destination check exists, and every source technically matches without media or caption changes. |
| `ready_for_approval` | Every proposed plan has no blockers. Review and explicit approval are still needed for a later export. |
| `files[].matches_without_changes` | The plan is ready, its media method is `copy`, and its caption preview contains no proposed changes. |
| `files[].plan` | Proposed transformations, blocker/warning issues, and exact caption preview and sync status. |
| `blockers`, `warnings` | Issues with their source-relative path and destination. Counts include each destination check separately. |
| `counts.requires_changes` | Unblocked checks that propose media or caption changes. Blocked checks have their own count. |

Exit status is **0** only when `ok` is true. Status **2** means at least one mismatch, blocker, invalid request or an empty supported-video folder. Redirected JSON remains available for a CI or internal delivery check. A malformed source becomes a blocked row while other readable sources are checked.

For example, a landscape file checked against a portrait contract can have `ready_for_approval: true` and `ok: false`. Its proposed scale/pad operation does not make the existing source compliant. A missing required SRT blocks an otherwise compatible video. A selected caption offset also makes `ok` false even if the media bytes can be copied.

The planner also checks the exact visual filter used by export and the proposed-fix preview. An extreme anamorphic input can require a crop intermediate beyond the bounded frame budget. That plan has the `video_transform_unavailable` blocker before approval and explains how to choose scale to fit and pad. Valid pad and ordinary crop conversions remain available. Saved pending plans from an older inspection policy require reinspection and fresh approval; completed output records stay unchanged.

An `ok: true` result is a **technical source match**, not automatic semantic caption approval. Without supplied timing anchors, `plan.caption.sync_status` remains `unverified` and the semantic-sync warning remains visible. Operator review is labeled `operator_reviewed`; it is not an automatic semantic test. Supplied reference anchors are checked with the same coverage and tolerance rules as the queue. This local contract does not certify platform uploads.

Folder discovery covers regular `.mp4`, `.mov`, `.m4v`, `.mkv` and `.webm` files recursively. Hidden subfolders and symbolic links are ignored under the existing importer rules. An unsupported file is not a successful media check. The temporary project must be outside the source folder; to check a broad folder such as `/tmp`, set `TMPDIR` to a separate real writable folder first.

The report contains source-relative names, presets, real inspection facts and plans. It deliberately omits ephemeral job IDs, approvals and output destinations, because no delivery was created. It uses local FFmpeg/ffprobe and does not import the GUI or require a network connection.

Run the real-media regressions with:

```bash
MAGIC_ENCODER_TEST_PHASE=2 .venv/bin/python -m pytest -q tests/test_preflight_cli.py
```

The tests generate a two-second H.264/AAC fixture locally, run the actual command in subprocesses, observe real decoder and temporary-directory audit events, check source bytes and mtimes, and verify that private work is removed. No encoder or inspection result is mocked.
