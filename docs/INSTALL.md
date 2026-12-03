# Install Magic Encoder by Magic Hour

Binary target: Ubuntu 24.04 on ARM64 (`uname -m` returns `aarch64`). No account, activation, system installation or internet connection is required. The archive includes the Python/Qt runtime, local FFmpeg/ffprobe and its owned-process launcher. A desktop session with X11 or XWayland is needed for the GUI. Windows, macOS and x86-64 builds and workflows have not been verified. The included source and rebuilding guide cover development.

1. Copy `magic-encoder-0.1.0-linux-aarch64.tar.gz` to the offline machine.
2. Extract it into a folder that does not already contain another extracted copy, check its included file hashes, and start the app:

```sh
tar -xzf magic-encoder-0.1.0-linux-aarch64.tar.gz
cd magic-encoder-0.1.0-linux-aarch64
sha256sum --status -c SHA256SUMS
./MagicEncoder
```

Keep the whole extracted folder together. Do not move only the executable. It can run from your home directory or a removable drive that permits executing files. Paths may contain spaces and Unicode. The app folder can remain read-only; projects and saved presets use separate writable locations. Originals remain in their source folder. Choose a separate project/destination folder when importing.

For the included demo, first choose a new destination project, keep both delivery presets enabled, and load `fixtures/approved-adjustments.json` using **Load reviewed adjustments…**. Then use **Import folder…** to select `fixtures/campaign`. Import starts its inspection immediately. Select queue rows to inspect blockers, warnings and proposed output. Review the choices, click **Approve all ready plans**, then **Start queue**. In **Checked delivery**, use **Check exported files again** and **Create delivery ZIP**. The manifest retains warnings, including the fixture's pre-existing audio distortion.

The same executable provides the inspection and automation interface:

```sh
./MagicEncoder --version
./MagicEncoder inspect fixtures/campaign --json
./MagicEncoder export --source fixtures/campaign --project "$HOME/magic-encoder-demo" --preset reels --preset linkedin --approve-fixes --adjustments fixtures/approved-adjustments.json
./MagicEncoder verify --project "$HOME/magic-encoder-demo"
./MagicEncoder package --project "$HOME/magic-encoder-demo"
```

Use a new project path for a fresh demo. Use `./MagicEncoder --help` and `./MagicEncoder export --help` for the exact installed commands. The fixture adjustments file is an explicit instruction to correct known synthetic rotation/caption offsets and acknowledge retained clipping. Volume reduction cannot recover clipped peaks. Apply this file only to the supplied fixtures.

Each preset card's arrow menu can save a named copy, reuse it in a fresh process,
or load/export a Magic Encoder preset file. The default Linux library is
`~/.local/share/magic-encoder/presets`, or the absolute `XDG_DATA_HOME` location.
Use an absolute `MAGIC_ENCODER_PRESET_DIR` for an explicit portable library.
Saving or loading a card leaves existing reviewed queue rows unchanged. See
[local presets](local-presets.md) for the full format and CLI.

The fresh checker reports current output checks separately from folder readiness.
Unexpected files, links, damaged receipts and retained prior attempts can block
the folder even when the current media passes. The default ZIP requires a clean
folder. Its arrow menu can explicitly package current verified outputs only;
the ZIP manifest records this scope and excluded paths. Originals and earlier
delivery archives are preserved. A later ZIP gets a new filename.

The GUI's **Stop after file** finishes the active output and saves pending work. Select an output to use **Cancel selected** or **Retry selected**. Reopen its project with **Resume…**, then start the queue; successful outputs remain in place. The CLI resumes already approved pending work with:

```sh
./MagicEncoder resume --project "$HOME/magic-encoder-demo"
```

Blocked or unapproved items need review in the GUI. Closing the app and reopening the same project uses its saved queue; do not delete its database or staging folders to retry a file.

If a desktop session selects Wayland automatically, start the bundled X11 backend with `QT_QPA_PLATFORM=xcb ./MagicEncoder`. This build deliberately excludes network, web-engine, QML and remote-display plugins. `QT_QPA_PLATFORM=offscreen ./MagicEncoder --smoke-test` checks Qt startup without a display.

The `source/` folder contains the application, automated regression suite and build scripts. `source/docs/REBUILD.md` explains source setup; the portable runtime itself needs no Python installation, compiler or pip command. `corresponding-source/` contains the exact retained FFmpeg/x264/Qt/PySide and LGPL runtime source archives, including Ubuntu patches. `licenses/` and `NOTICE.md` identify component terms. Qt shared libraries in `_internal/` remain replaceable; the source and build scripts permit rebuilding a modified application. Do not replace libraries with a different architecture or incompatible Qt version.

Packaged evidence is a build-time snapshot. The final archive hash, offline
acceptance, later output checks and completed twelve-hour clock are delivered
beside the unchanged runtime archive. Historical receipts keep their original
workspace paths and do not imply every diagnostic workspace is included.

Remove the extracted folder to uninstall. Preserve your separate projects and delivery packages. No service, startup job or system configuration is installed.
