"""GUI and scriptable offline entry point. SPDX-License-Identifier: GPL-3.0-or-later."""
from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path
import signal
import sys
import tempfile

from . import __version__
from .core import (EncoderError, EncoderSession, LocalTools, Preset, _validate_adjustments,
                   default_presets, import_folder, inspect_media, safe_directory)


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), flush=True)


def _resolve_presets(args):
    from .presets import PresetLibrary, load_preset_batch

    selected = args.preset or []
    saved = getattr(args, "saved_preset", None) or []
    if args.preset_file:
        if selected or saved:
            raise EncoderError("Use --preset-file by itself, or select built-in and saved presets")
        presets = load_preset_batch(args.preset_file)
    else:
        if not selected and not saved:
            selected = ["reels", "linkedin"]
        by_id = {preset.id: preset for preset in default_presets()}
        presets = [by_id[name] for name in selected]
        if saved:
            library = PresetLibrary()
            presets.extend(library.get(preset_id) for preset_id in saved)
    if not presets or len(presets) > 16:
        raise EncoderError("Select between one and 16 delivery presets")
    if len({preset.id for preset in presets}) != len(presets):
        raise EncoderError("Use a distinct preset ID for each destination")
    return presets


def _preset_command(args):
    from .presets import PresetLibrary, export_preset_file, load_preset_batch

    library = PresetLibrary(args.directory)
    if args.preset_command == "list":
        _print({"ok": True, "directory": str(library.directory),
                "presets": [preset.to_dict() for preset in library.list()]})
    elif args.preset_command == "import":
        preset = library.import_file(args.input)
        _print({"ok": True, "directory": str(library.directory), "preset": preset.to_dict()})
    elif args.preset_command == "save":
        if args.builtin:
            preset = next(preset for preset in default_presets() if preset.id == args.builtin)
        else:
            batch = load_preset_batch(args.preset_file)
            if len(batch) != 1:
                raise EncoderError("Choose exactly one preset to save as a named copy")
            preset = batch[0]
        preset = library.save_copy(preset, args.name)
        _print({"ok": True, "directory": str(library.directory), "preset": preset.to_dict()})
    else:
        if args.builtin:
            preset = next((preset for preset in default_presets() if preset.id == args.preset_id), None)
            if preset is None:
                raise EncoderError("Choose a known built-in preset ID with --builtin")
        else:
            preset = library.get(args.preset_id)
        path = export_preset_file(args.output, preset)
        _print({"ok": True, "path": str(path), "preset": preset.to_dict()})
    return 0


def _preflight_settings(args):
    """Validate the entire read-only request before creating private state."""
    presets = _resolve_presets(args)
    adjustments = json.loads(args.adjustments.read_text(encoding="utf-8")) if args.adjustments else {}
    if not isinstance(adjustments, dict):
        raise EncoderError("Adjustments must map relative source names to JSON objects")
    validated = {}
    for relative, choices in adjustments.items():
        if (not isinstance(relative, str) or not relative or Path(relative).is_absolute()
                or any(part in (".", "..") for part in relative.split("/"))):
            raise EncoderError("Adjustment names must be relative source paths without dot segments")
        validated[relative] = _validate_adjustments(choices)
    source = safe_directory(args.source)
    paths = import_folder(source)
    if args.accept_clipped:
        for path in paths:
            relative = path.relative_to(source).as_posix()
            validated[relative] = {**validated.get(relative, {}), "accept_clipped": True}
    return source, presets, validated


def _preflight(args):
    source, presets, adjustments = _preflight_settings(args)
    tools = LocalTools()
    # The same importer that populates the native queue supplies these plans.
    # Its private database is removed after closing, without approve/run calls.
    with tempfile.TemporaryDirectory(prefix="magic-encoder-preflight-") as private:
        with EncoderSession(Path(private), tools) as session:
            jobs = session.import_folder(source, presets, adjustments)
            files = []
            blockers, warnings = [], []
            for job in jobs:
                plan = job["plan"]
                row = {"source_relative": job["source_relative"], "target": job["target"],
                       "preset": job["preset"], "inspection": job["inspection"], "plan": plan,
                       "matches_without_changes": bool(plan["ready"] and plan["method"] == "copy"
                                                       and not plan["caption"].get("preview"))}
                files.append(row)
                for issue in plan["issues"]:
                    destination = blockers if issue["severity"] == "blocker" else warnings
                    destination.append({"source_relative": row["source_relative"], "target": row["target"], **issue})
            result = {"schema_version": 1, "application": "Magic Encoder by Magic Hour",
                      "version": __version__, "command": "preflight", "source_folder": str(source),
                      "scope": "Technical source check against a local delivery contract. No exports or approvals. No platform upload certification. Caption semantic sync is checked only against supplied timing anchors. Each plan retains its caption sync status, reference coverage and warnings.",
                      "ok": bool(files) and all(row["matches_without_changes"] for row in files),
                      "ready_for_approval": bool(files) and all(row["plan"]["ready"] for row in files),
                      "counts": {"sources": len({row["source_relative"] for row in files}),
                                 "destinations": len(presets), "checks": len(files),
                                 "matches_without_changes": sum(row["matches_without_changes"] for row in files),
                                 "requires_changes": sum(row["plan"]["ready"] and not row["matches_without_changes"] for row in files),
                                 "blocked": sum(not row["plan"]["ready"] for row in files),
                                 "blockers": len(blockers), "warnings": len(warnings)},
                      "blockers": blockers, "warnings": warnings, "files": files, "tools": tools.versions()}
    _print(result)
    return 0 if result["ok"] else 2


def _smoke_test():
    from PySide6.QtCore import QTimer
    from .ui import MainWindow, configure_application
    app = configure_application()
    window = MainWindow()
    window.show()
    def complete():
        if not window.isVisible():
            app.exit(1)
            return
        print("Magic Encoder: actual native main window ready", flush=True)
        window.close()
        app.exit(0)
    QTimer.singleShot(250, complete)
    return app.exec()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="magic-encoder", description="Magic Encoder by Magic Hour. Local batch conversion and checked delivery.")
    parser.add_argument("--version", action="version", version=f"Magic Encoder {__version__}")
    parser.add_argument("--smoke-test", action="store_true", help="Open the native runtime briefly, then exit")
    sub = parser.add_subparsers(dest="command")
    inspect = sub.add_parser("inspect", help="Inspect a local source folder without exporting")
    inspect.add_argument("folder", type=Path)
    inspect.add_argument("--json", action="store_true", help="Retained for explicit script readability; output is always JSON")
    preflight = sub.add_parser("preflight", help="Check source compliance and proposed fixes against delivery presets, without exporting")
    preflight.add_argument("--source", type=Path, required=True)
    preflight_presets = preflight.add_mutually_exclusive_group()
    preflight_presets.add_argument("--preset", choices=[p.id for p in default_presets()], action="append")
    preflight_presets.add_argument("--preset-file", type=Path, help="A JSON preset or list of one to 16 distinct delivery presets")
    preflight.add_argument("--saved-preset", action="append", help="A named local preset ID; may be combined with --preset")
    preflight.add_argument("--adjustments", type=Path, help="Explicit per-file proposed fixes and optional approved caption timing anchors")
    preflight.add_argument("--accept-clipped", action="store_true", help="Acknowledge retained clipping warnings in proposed plans; this does not repair lost samples")
    export = sub.add_parser("export", help="Create a new local project and export approved queue items")
    export.add_argument("--source", type=Path, required=True)
    export.add_argument("--project", type=Path, required=True)
    export.add_argument("--preset", choices=[p.id for p in default_presets()], action="append")
    export.add_argument("--preset-file", type=Path, help="A JSON preset or list of presets, instead of the defaults")
    export.add_argument("--saved-preset", action="append", help="A named local preset ID; may be combined with --preset")
    export.add_argument("--adjustments", type=Path, help="Explicit per-file fixes and optional approved caption timing anchors")
    export.add_argument("--approve-fixes", action="store_true", help="Approve the displayed transforms and warnings for every unblocked queue item")
    export.add_argument("--accept-clipped", action="store_true", help="Accept retained source-clipping warnings; this never claims to repair lost samples")
    export.add_argument("--events", action="store_true", help="Write progress events to stderr")
    for name in ("resume", "verify", "package"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--project", type=Path, required=True)
        if name == "package":
            cmd.add_argument("--current-outputs-only", action="store_true",
                help="Explicitly exclude blocking folder paths and list them in the ZIP manifest")
    preset = sub.add_parser("preset", help="Save, list and reuse local Magic Encoder delivery presets")
    preset_commands = preset.add_subparsers(dest="preset_command", required=True)
    listing = preset_commands.add_parser("list", help="List full saved requirements without creating a library")
    importing = preset_commands.add_parser("import", help="Import a versioned Magic Encoder preset without replacing entries")
    importing.add_argument("input", type=Path)
    saving = preset_commands.add_parser("save", help="Save a named copy under a new destination ID")
    saving_source = saving.add_mutually_exclusive_group(required=True)
    saving_source.add_argument("--builtin", choices=[preset.id for preset in default_presets()])
    saving_source.add_argument("--preset-file", type=Path)
    saving.add_argument("--name", required=True)
    exporting = preset_commands.add_parser("export", help="Create a portable Magic Encoder preset file")
    exporting.add_argument("preset_id")
    exporting.add_argument("--builtin", action="store_true", help="Resolve this ID from the built-in presets")
    exporting.add_argument("--output", type=Path, required=True)
    for command in (listing, importing, saving, exporting):
        command.add_argument("--directory", type=Path, help="Absolute local library directory instead of the user default")
    args = parser.parse_args(argv)
    try:
        if args.smoke_test:
            return _smoke_test()
        if args.command is None:
            from .ui import run_gui
            return run_gui()
        if args.command == "preset":
            return _preset_command(args)
        if args.command == "inspect":
            tools = LocalTools()
            results = []
            for path in import_folder(args.folder):
                try:
                    results.append({"source": path.relative_to(args.folder.resolve()).as_posix(), "inspection": inspect_media(path, tools)})
                except (EncoderError, OSError) as exc:
                    results.append({"source": path.relative_to(args.folder.resolve()).as_posix(), "error": str(exc)})
            _print({"tools": tools.versions(), "files": results})
            return 0 if results and all("error" not in row for row in results) else 2
        if args.command == "preflight":
            return _preflight(args)
        export_settings = _preflight_settings(args) if args.command == "export" else None
        with EncoderSession(args.project) as session:
            if args.command == "export":
                source, presets, adjustments = export_settings
                session.import_folder(source, presets, adjustments)
                if args.approve_fixes:
                    session.approve()
                def progress(event):
                    if args.events:
                        print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True)
                session.run(on_event=progress)
                result = session.manifest()
                _print(result)
                return 0 if result["all_complete"] else 2
            if args.command == "resume":
                session.run()
                result = session.manifest()
                _print(result)
                return 0 if result["all_complete"] else 2
            if args.command == "verify":
                result = session.verify_delivery()
                _print(result)
                return 0 if result["ok"] else 2
            if args.command == "package":
                path = session.package_zip(current_outputs_only=args.current_outputs_only)
                _print({"ok": True, "zip": str(path)})
                return 0
    except (EncoderError, OSError, ValueError, TypeError) as exc:
        _print({"ok": False, "error": str(exc)})
        return 2
    except KeyboardInterrupt:
        _print({"ok": False, "error": "Interrupted. Reopen this project to resume pending work."})
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
