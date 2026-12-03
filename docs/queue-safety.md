# Queue editing and cancellation

Queue operations reserve one nonblocking operation guard. Import, adjustments,
preset edits, approval, retry, reinspection, fresh delivery verification,
packaging and close reject competing operations promptly. Cancellation uses
the session mutex independently, so a running operation cannot prevent an
operator from cancelling its selected file. Close retains that mutex through
the database checkpoint, owner-lock release and closed-state update.

Selecting an approved pending job and registering its cancellation event happen
under the same mutex. Cancellation can therefore either cancel the pending row
or reach its registered active event. It cannot fall between those actions and
be lost. Once output enters its durable commit section, cancellation leaves that
commit to finish; an earlier successful output remains immutable.

Reinspection keeps the same job ID, preset and explicit choices. It clears
approval before decoding, then publishes the new media facts, caption discovery
and plan together. Cancelling before publication retains the previous facts and
plan and leaves the row cancelled. An interrupted process leaves an inspecting
row that reopens as blocked. Approval or ordinary edits cannot bypass the fresh
inspection requirement. A successful explicit reinspection removes that hold and
still requires a new approval.

Bulk approval writes the selected jobs and their individual approval events in
one SQLite transaction. A mid-batch database error rolls the whole approval back.
Complete and cancelled rows are excluded; a blocked row is eligible only when
its current plan is ready and its inspection policy is current.

## Automated checks

From the repository root, after the development installation:

```bash
.venv/bin/python -m pytest tests/test_phase2_queue_safety.py -q
```

The tests generate original two-second test-pattern and sine-wave media with
system FFmpeg. System ffprobe independently decodes each successful result and
checks 60 frames at 160 by 90 pixels, H.264 video, and stereo 48 kHz AAC audio.
Each case also compares source hashes and modification times, and preserves
earlier successful media, sidecar and receipt hashes and modification times.

| Case | Forced condition | Required result |
| --- | --- | --- |
| Cancel reinspection | Hold a real completed inspection just before publication, then cancel | Old facts and plan retained, approval cleared, no cancelled output, same-row recovery succeeds |
| Verify reservation | Hold a real passing output check | Competing operations reject, project ownership stays held, pending row remains unchanged |
| Package reservation | Hold packaging's nested real output check | Competing operations reject, nested verification finishes, archived media hashes match committed outputs |
| Close reservation | Hold the actual owner file's close | Competing operations reject; a fresh session can reopen after close completes |
| Interrupted reinspection | Kill an owned scenario process group after actual decoding but before publication | Reopen blocks the same row until fresh inspection and approval; earlier output remains unchanged |
| Close during cancellation | Hold cancellation between its actual job update and final event write | Close retains project ownership until cancellation is durable; neither operation fails |
| Cancel during selection | Hold the actual pending snapshot and request cancellation before export starts | Cancellation reaches the selected job; no cancelled output commits; retry succeeds |
| Bulk approval failure | A persistent SQLite trigger aborts the second eligible approval event | All job payloads and event rows match their pre-call snapshots; removing the trigger approves exactly the two eligible rows and creates one event per row |

The bulk case includes real complete, cancelled and blocked rows. It verifies
those excluded rows are unchanged, and exports the two newly approved rows using
their persisted frozen fingerprints.

Set `MAGIC_ENCODER_SAFETY_RECEIPTS` to a new directory to retain compact scenario
receipts and logs. Successful generated media workspaces are removed after their
owned scenario processes finish and output checks pass. Failed workspaces are
retained for reconstruction. A test scenario runs in its own process group with
a deadline so a locking regression cannot indefinitely block the test runner.

## Retained evidence

The final focused run passed all eight cases in 19.85 seconds with the exact
core and test inputs unchanged. Its [receipt](../evidence/phase2-independent-review/verified-eight/receipt.json)
links the exact source hashes, source snapshots, JUnit, log and compact case
receipts. This is a focused queue test result; the repository-wide regression
gate remains separate.

Two additional defects were reproduced and repaired during independent review:

* [Interrupted reinspection before repair](../evidence/phase2-independent-review/interrupted-before/receipt.json):
  reopening left the row inspecting. Approval could be set again, but edits and
  reinspection remained unavailable. The repaired case reopens blocked, retains
  the old observed hash and geometry, and requires fresh inspection.
* [Close versus cancellation before repair](../evidence/phase2-independent-review/close-cancel-before/receipt.json):
  close released ownership while cancellation still had an event to write. A
  second session opened and cancellation then failed with a closed-project error.
  The repaired case retains ownership until the real cancellation event commits.

An isolated [historical-core control](../evidence/phase2-independent-review/pending-selection-before/receipt.json)
also demonstrates the earlier pending-selection race: cancellation returned
before event registration and the selected row still exported. The current
implementation preserves that cancellation. The control uses the retained
pre-phase2 source snapshot and does not modify the shipping application.

The barriers forward to real inspection, output checking or database operations;
they force particular race windows and do not measure how frequently those
windows occur in ordinary use. The interrupted-reinspection case kills an exact
owned **process group after decoding**. It is separate from the phase3 proof that
killing only the application parent safely ends its owned media children. These
small fixtures also make no throughput or native UI responsiveness claim.
