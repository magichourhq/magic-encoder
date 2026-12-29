# Local delivery presets

Each output card has an edit button with an arrow menu. **Edit import preset**
changes future imports. **Save as preset** saves a named copy under a new
destination ID. **Use saved preset** reviews and selects it in another project
or another process. **Load preset file** reads an explicit portable file without
writing the library. **Export preset file** creates a new portable file.

Changing an import card does not change inspected queue rows or their approvals.
Use **Edit selected requirements** to change a queued row, then review and approve
that row again. The two output cards must use distinct destination IDs.

Portable files use `.magic-preset.json`, format `magic-encoder-preset`, and integer
`schema_version: 1`. They contain all 17 delivery fields, including duration,
geometry, frame rate, H.264 quality, audio rules, captions and size bounds. No
media path, queue approval, per-file correction or executable command is saved.
The app rejects unknown or missing fields, repeated JSON keys, non-finite
numbers, malformed UTF-8, unsupported versions and files larger than 64 KiB.

The local library uses one file per preset ID. Its default Linux location is
`$XDG_DATA_HOME/magic-encoder/presets` when XDG_DATA_HOME is absolute, otherwise
`~/.local/share/magic-encoder/presets`. Set the absolute
`MAGIC_ENCODER_PRESET_DIR` environment variable for a portable location shared by
the GUI and CLI. The app creates this directory only when saving or importing.
It never uses the app bundle, source checkout, current working directory or
destination project as an implicit library.

Names must have 1 to 120 printable characters without surrounding whitespace.
Names that differ only in Unicode normalization or letter case are duplicates.
Import preserves a valid ID; saving a named copy generates a new one. Duplicate
names and IDs are rejected. Existing files, links and unknown library files are
preserved. A corrupt recognized entry is reported instead of silently hidden.

Save and import use validated nonblocking OS locking and atomic create-only
commits. A busy library returns an error so it can be retried. Killing a process
before commit leaves no selectable partial preset; an uncertain hidden stage is
preserved. Existing export files are never replaced. Choose a new filename.
Each writing folder has an append-only `.magic-encoder-preset-history` directory.
Publication leftovers move there atomically without replacing or deleting an
entry, including a concurrent writer's replacement. A successful save usually
retains a hard link to the committed bytes. Failed attempts and interrupted
stages remain recoverable. The app does not prune this history.
Library writes currently require Linux local filesystems with advisory locks,
hard links and atomic no-replace rename. Ubuntu 24.04 ARM64 is the tested platform. Other
operating systems and filesystems are unverified; an unsupported atomic operation
fails explicitly. The extracted runnable bundle can remain read-only.

Run these commands from the installed package directory, or replace
`./MagicEncoder` with `python3 -m magic_encoder` in a configured source checkout:

```sh
./MagicEncoder preset list
./MagicEncoder preset save --builtin reels --name 'Campaign Reels 30'
```

Set `PRESET_ID` to the `preset.id` returned by `preset save`. Set `CAMPAIGN_SOURCE`
to the input folder and `CAMPAIGN_PROJECT` to a new project path. The next block
creates an exchange folder in your home directory, imports the portable file
into a separate preset library, and exports using that library. The original
library already contains the preset ID, so importing there would fail.

```sh
exchange_dir=$(mktemp -d "$HOME/magic-encoder-preset.XXXXXX") &&
  ./MagicEncoder preset export "$PRESET_ID" --output "$exchange_dir/campaign.magic-preset.json" &&
  ./MagicEncoder preset import "$exchange_dir/campaign.magic-preset.json" --directory "$exchange_dir/presets" &&
  MAGIC_ENCODER_PRESET_DIR="$exchange_dir/presets" ./MagicEncoder export \
    --source "$CAMPAIGN_SOURCE" --project "$CAMPAIGN_PROJECT" \
    --saved-preset "$PRESET_ID" --preset linkedin --approve-fixes
```

`preset list` reports full settings and the resolved library directory. Each
library command also accepts an absolute `--directory`. Use `preset export reels
--builtin --output /absolute/reels.magic-preset.json` to export a built-in without
reading the user library. `preset save --preset-file /absolute/settings.json
--name 'New copy'` also accepts one explicit contract.

Both `preflight` and `export` accept repeatable `--saved-preset` and built-in
`--preset` selections. Supplying only saved IDs does not implicitly select the
built-ins. The whole batch is validated before an export project is created.
Select one to 16 distinct destination IDs. `--preset-file` cannot be combined
with either selection flag. Existing raw JSON object/list syntax remains
available through `--preset-file`, with duplicate-key and finite-number checks;
raw objects may inherit constructor defaults. The versioned portable format
requires every field.

These are Magic Encoder contracts. Adobe `.epr`, Adobe project files and Shutter
`.enc` preset files are not supported. Preset reuse does not certify a platform
upload, infer caption meaning or authorize a per-file rotation or clipping fix.
