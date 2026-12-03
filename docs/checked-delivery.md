# Checking a folder before handing it over

Import a source folder to inspect each file against the selected requirements.
Preflight separates blockers from warnings and lists the proposed changes.
Review the source and proposed previews, resolve manual choices, then approve
the ready plans. Originals stay in place; compatible media or streams are
copied when the frozen requirements allow it.

After export, **Check exported files again** decodes the actual outputs and
checks the folder's contents. It reports two distinct results:

- `items_ok`: every current queued output passes its actual media, caption and
  committed-byte checks.
- `folder_ready`: those checks pass and the folder contains exactly its current
  media, expected captions, valid receipts and manifest.

Unlisted media, captions, empty directories, symlinks, special entries, damaged
receipts and retained prior output folders block whole-folder handover. The
report lists concrete paths. It does not delete, move or rewrite those files.
A good current output stays complete when the problem is another folder member
or a contradictory receipt. Reopening separately validates committed integrity;
a damaged row can require retry at a fresh path while retaining the old bytes.

The result is dated. Changing the queue invalidates its saved readiness.
Filesystem changes after the displayed time require another check; the
manifest does not promise that outside processes cannot modify a folder.
`all_complete` remains a queue-status field and is not a folder-readiness claim.

**Create delivery ZIP** requires a ready folder. Its menu also offers
**Create ZIP of current verified outputs only…**. That explicit action excludes
blocking folder paths, lists them in `excluded_inventory`, and records
`package_scope: "current_verified_outputs"`. It leaves the folder's readiness
unchanged. The CLI equivalent is:

```sh
python -m magic_encoder package --project PROJECT --current-outputs-only
```

Both actions recheck outputs and include only the exact current media, expected
captions and manifest. The archive's unique names, CRC and every actual member
SHA-256 must agree with the committed identities. Writing through a unique
temporary archive and publishing with a create-only link preserves existing
files and symlinks named `delivery.zip`; later successes use numbered names.
Displaced manifest versions and partial ZIP attempts are retained in the
project's `.magic-encoder/manifest-history` and `zip-history` directories,
outside the delivery folder. Entries are moved into unused history names
atomically; concurrent replacements are preserved. Successful ZIPs share their
stored bytes with their history entry. The app does not prune this history.
An existing manifest requires an ownership hash recorded in the project
database; matching an application name or JSON schema alone does not establish
ownership. A final folder inventory also checks excluded entry identities
before a ZIP is published.

The regression suite exercises real media/SRT/manifest changes during checks
and ZIP writes, partial writes, occupied names, folder links, missing/bad
receipts, preserved retry outputs, scan limits and stale readiness snapshots.
General semantic caption timing still requires an approved timing reference or
human review; a structural pass alone does not establish it.
