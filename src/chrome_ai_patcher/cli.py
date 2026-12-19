"""Command-line interface for chrome-ai-patcher."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from chrome_ai_patcher import __version__
from chrome_ai_patcher.autostart import (
    get_autostart_status,
    install_autostart,
    read_last_auto_log,
    remove_autostart,
    run_auto_patch,
)
from chrome_ai_patcher.backup import (
    DEFAULT_BACKUP_ROOT,
    create_backup,
    list_backups,
    restore_backup,
)
from chrome_ai_patcher.chrome_paths import (
    discover_installations,
    find_running_chrome,
    restart_chrome,
    shutdown_chrome_gracefully,
)
from chrome_ai_patcher.patcher import (
    FileChange,
    diagnose_installation,
    patch_local_state,
    patch_profile_preferences,
    patch_v2_seeds,
    recommended_launch_args,
)


def _use_color() -> bool:
    return sys.stdout.isatty() and "NO_COLOR" not in os.environ


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _use_color() else text


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="chrome-ai-patcher",
        description=(
            "Safely enable Gemini in Chrome (Glic) & Chrome AI on Chrome 155+ by "
            "patching Local State and Zstandard-compressed V2 variation seeds."
        ),
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command")

    def add_common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--channel",
            action="append",
            choices=["stable", "beta", "dev", "canary"],
            help="Chrome channel to target (repeatable; default: all detected).",
        )
        sp.add_argument(
            "--user-data-dir",
            type=Path,
            help="Explicit Chrome User Data directory (overrides auto-discovery).",
        )
        sp.add_argument(
            "--country",
            default="us",
            help="2-letter ISO country code to apply (default: us).",
        )
        sp.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    p_doc = sub.add_parser("doctor", aliases=["status"], help="Inspect Chrome AI/seed state.")
    add_common(p_doc)

    p_patch = sub.add_parser("patch", help="Back up and patch Local State + V2 seed files.")
    add_common(p_patch)
    p_patch.add_argument("--dry-run", action="store_true", help="Preview changes without writing.")
    p_patch.add_argument("--no-backup", action="store_true", help="Skip creating a backup.")
    p_patch.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_ROOT)
    p_patch.add_argument("--no-close", action="store_true", help="Do not close Chrome automatically.")
    p_patch.add_argument("--no-restart", action="store_true", help="Do not relaunch Chrome.")
    p_patch.add_argument("--skip-v2-seeds", action="store_true", help="Skip VariationsSeedV2 patching.")
    p_patch.add_argument("--add-missing-seed-fields", action="store_true", help="Append country fields if absent.")
    p_patch.add_argument("--profile-prefs", action="store_true", help="Also patch Glic prefs in profile Preferences.")
    p_patch.add_argument("--labs", action="store_true", help="Also add Glic flags to enabled_labs_experiments.")
    p_patch.add_argument("--launch-args", action="store_true", help="Restart Chrome with US country override flags.")
    p_patch.add_argument("--verify", action="store_true", help="Re-check state briefly after relaunching Chrome.")
    p_patch.add_argument(
        "--auto",
        action="store_true",
        help="Silent background mode: patch only if needed and only when Chrome is not running.",
    )

    p_res = sub.add_parser("restore", help="Restore a verified SHA-256 backup snapshot.")
    p_res.add_argument("snapshot", nargs="?", default=None, help="Backup ID or path (default: latest).")
    p_res.add_argument("--channel", action="append", choices=["stable", "beta", "dev", "canary", "custom"])
    p_res.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_ROOT)
    p_res.add_argument("--dry-run", action="store_true")
    p_res.add_argument("--no-close", action="store_true")
    p_res.add_argument("--no-restart", action="store_true")
    p_res.add_argument("--json", action="store_true")

    p_bak = sub.add_parser("backups", help="List saved backup snapshots.")
    p_bak.add_argument("--backup-dir", type=Path, default=DEFAULT_BACKUP_ROOT)
    p_bak.add_argument("--json", action="store_true")

    sub.add_parser("gui", help="Launch the user-friendly desktop app.")

    p_auto = sub.add_parser("autostart", help="Manage silent automatic patching on OS login.")
    p_auto.add_argument("action", choices=["install", "status", "remove"])
    p_auto.add_argument("--country", default="us")
    p_auto.add_argument("--profile-prefs", action="store_true")
    p_auto.add_argument("--labs", action="store_true")
    p_auto.add_argument("--json", action="store_true")

    p_sc = sub.add_parser("shortcut", help="Create a Desktop shortcut for Chrome (AI Mode).")
    p_sc.add_argument("--channel", default="stable", choices=["stable", "beta", "dev", "canary"])
    p_sc.add_argument("--country", default="us")
    p_sc.add_argument("--dir", type=Path, default=None, help="Target directory (default: Desktop).")
    p_sc.add_argument("--json", action="store_true")
    return p


def _print_change(ch: FileChange) -> None:
    colors = {
        "patched": "32",
        "dry-run": "36",
        "unchanged": "90",
        "skipped": "33",
        "error": "31",
    }
    badge = _c(colors.get(ch.status, "0"), f"[{ch.status.upper()}]")
    print(f"  {badge} {ch.file}")
    for line in ch.details:
        print(f"      - {line}")


def _cmd_doctor(args: argparse.Namespace) -> int:
    installs = discover_installations(args.channel, args.user_data_dir)
    if not installs:
        print("No Chrome installations detected.", file=sys.stderr)
        return 1
    running_count = len(find_running_chrome())
    diags = [diagnose_installation(inst, target_country=args.country) for inst in installs]

    if args.json:
        print(
            json.dumps(
                {
                    "running_chrome_processes": running_count,
                    "installations": [asdict(d) for d in diags],
                },
                indent=2,
            )
        )
        return 0

    print(_c("1;36", f"chrome-ai-patcher v{__version__} — Doctor Report"))
    print(f"Running Chrome processes: {running_count}\n")
    for d in diags:
        ver = d.version or "unknown"
        print(_c("1", f"=== {d.channel.upper()} (Chrome {ver}) ==="))
        print(f"  Path: {d.user_data_dir}")
        print(f"  Local State: variations_country={d.variations_country!r}, permanent={d.permanent_country!r}")
        print(
            f"  Safe Seed LS: session={d.safe_seed_session_country!r}, "
            f"permanent={d.safe_seed_permanent_country!r}"
        )
        if d.crash_streak is not None:
            print(f"  Variations crash streak: {d.crash_streak}")
        if d.glic_flags:
            glic_str = ", ".join(f"{k.split('.')[-2]}={v}" for k, v in d.glic_flags.items())
            print(f"  Glic eligibility: {glic_str}")
        for seed_name, meta in d.v2_seeds.items():
            if not meta.get("present"):
                print(f"  {seed_name}: absent")
            elif "error" in meta:
                print(f"  {seed_name}: {_c('31', meta['error'])}")
            else:
                print(
                    f"  {seed_name}: session={meta.get('session_country_code')!r}, "
                    f"permanent={meta.get('permanent_country_code')!r}, "
                    f"milestone={meta.get('milestone')}, "
                    f"proto={meta.get('protobuf_bytes')}B (zstd={meta.get('compressed_bytes')}B)"
                )
        if d.warnings:
            print(_c("33", "  Diagnostics:"))
            for w in d.warnings:
                print(f"    ! {w}")
        else:
            print(_c("32", "  Diagnostics: all checks look good."))
        print()
    return 0


def _cmd_backups(args: argparse.Namespace) -> int:
    snaps = list_backups(args.backup_dir)
    if args.json:
        print(json.dumps(snaps, indent=2))
        return 0
    if not snaps:
        print(f"No backups found in {args.backup_dir}")
        return 0
    print(_c("1;36", f"Backups in {args.backup_dir}:"))
    for s in snaps:
        print(f"  {s['id']}  ({s['file_count']} files)  created={s['created_utc']}")
    return 0


def _cmd_patch(args: argparse.Namespace) -> int:
    country = args.country.strip().lower()
    if len(country) != 2 or not country.isascii() or not country.isalpha():
        print(f"Error: --country must be a 2-letter ISO code, got {args.country!r}", file=sys.stderr)
        return 2

    if args.auto:
        res = run_auto_patch(
            channels=args.channel,
            custom_user_data_dir=args.user_data_dir,
            country=country,
            backup_root=args.backup_dir,
            profile_prefs=args.profile_prefs,
            labs=args.labs,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        return 0

    installs = discover_installations(args.channel, args.user_data_dir)
    if not installs:
        print("No Chrome installations detected.", file=sys.stderr)
        return 1

    stopped_exes: list[str] = []
    if not args.dry_run and not args.no_close:
        running = find_running_chrome()
        if running:
            if not args.json:
                print(f"Closing {len(running)} running Chrome process(es) gracefully...")
            stopped_exes = shutdown_chrome_gracefully()
            if find_running_chrome():
                print("Error: Chrome is still running; close it manually and retry.", file=sys.stderr)
                return 1
    elif not args.dry_run and find_running_chrome():
        print("Warning: Chrome is running (--no-close set); changes may be overwritten.", file=sys.stderr)

    backup_path: str | None = None
    if not args.dry_run and not args.no_backup:
        snap_dir, entries = create_backup(
            installs,
            backup_root=args.backup_dir,
            include_profile_prefs=args.profile_prefs,
        )
        backup_path = str(snap_dir)
        if not args.json:
            print(_c("36", f"Backup saved ({len(entries)} files): {snap_dir}"))

    results: dict[str, list[dict[str, Any]]] = {}
    had_error = False
    for inst in installs:
        ch_changes: list[FileChange] = []
        if not args.skip_v2_seeds:
            ch_changes.extend(
                patch_v2_seeds(
                    inst,
                    country=country,
                    add_missing=args.add_missing_seed_fields,
                    dry_run=args.dry_run,
                )
            )
        ch_changes.append(
            patch_local_state(
                inst,
                country=country,
                include_labs=args.labs,
                dry_run=args.dry_run,
            )
        )
        if args.profile_prefs:
            ch_changes.extend(patch_profile_preferences(inst, dry_run=args.dry_run))
        if any(c.status == "error" for c in ch_changes):
            had_error = True
        results[inst.channel] = [asdict(c) for c in ch_changes]
        if not args.json:
            ver = inst.last_version or "unknown"
            print(_c("1", f"\n=== {inst.channel.upper()} (Chrome {ver}) ==="))
            for change in ch_changes:
                _print_change(change)

    launch_args = recommended_launch_args(country) if args.launch_args else []
    if not args.dry_run and not args.no_restart and stopped_exes:
        if not args.json:
            extra = f" with args: {' '.join(launch_args)}" if launch_args else ""
            print(_c("32", f"\nRestarting Chrome{extra}..."))
        restart_chrome(stopped_exes, extra_args=launch_args)
        if args.verify:
            time.sleep(5.0)
            if not args.json:
                print(_c("36", "\nPost-restart verification:"))
                for inst in installs:
                    d = diagnose_installation(inst, target_country=country)
                    elig = all(v is True for v in d.glic_flags.values()) if d.glic_flags else False
                    print(f"  {inst.channel}: is_glic_eligible_all={elig}, warnings={len(d.warnings)}")

    if args.json:
        print(
            json.dumps(
                {
                    "dry_run": args.dry_run,
                    "backup": backup_path,
                    "restarted": stopped_exes if (not args.dry_run and not args.no_restart) else [],
                    "launch_args": launch_args,
                    "results": results,
                },
                indent=2,
            )
        )
    return 1 if had_error else 0


def _cmd_restore(args: argparse.Namespace) -> int:
    stopped_exes: list[str] = []
    if not args.dry_run and not args.no_close and find_running_chrome():
        if not args.json:
            print("Closing Chrome gracefully before restoring backup...")
        stopped_exes = shutdown_chrome_gracefully()
        if find_running_chrome():
            print("Error: Chrome is still running; close it manually and retry.", file=sys.stderr)
            return 1

    snap_dir, items = restore_backup(
        args.snapshot,
        backup_root=args.backup_dir,
        channels=args.channel,
        dry_run=args.dry_run,
    )
    if not args.dry_run and not args.no_restart and stopped_exes:
        restart_chrome(stopped_exes)

    if args.json:
        print(json.dumps({"snapshot": str(snap_dir), "restored": items}, indent=2))
    else:
        print(_c("32", f"Snapshot {snap_dir.name}: {len(items)} file(s) processed."))
        for it in items:
            print(f"  [{it['status'].upper()}] {it['channel']}/{it['file']} -> {it['target']}")
    return 0


def _cmd_autostart(args: argparse.Namespace) -> int:
    if args.action == "install":
        st = install_autostart(
            country=args.country.strip().lower(),
            profile_prefs=args.profile_prefs,
            labs=args.labs,
        )
    elif args.action == "remove":
        st = remove_autostart()
    else:
        st = get_autostart_status()

    last_log = read_last_auto_log()
    if args.json:
        print(json.dumps({**asdict(st), "last_log": last_log}, indent=2))
        return 0
    state = _c("32", "ENABLED") if st.enabled else _c("33", "DISABLED")
    print(f"Autostart ({st.platform}): {state}")
    print(f"  Location: {st.location}")
    if st.command:
        print(f"  Command:  {st.command}")
    if last_log:
        print(f"  Last log: {last_log}")
    return 0


def _cmd_shortcut(args: argparse.Namespace) -> int:
    from chrome_ai_patcher.shortcuts import create_chrome_ai_shortcut

    path = create_chrome_ai_shortcut(
        channel=args.channel,
        country=args.country.strip().lower(),
        target_dir=args.dir,
    )
    if args.json:
        print(json.dumps({"shortcut": str(path)}, indent=2))
    else:
        print(_c("32", f"Desktop shortcut created: {path}"))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        if getattr(sys, "frozen", False):
            from chrome_ai_patcher.gui import launch_gui
            return launch_gui()
        parser.print_help()
        return 0
    try:
        if args.command == "gui":
            from chrome_ai_patcher.gui import launch_gui
            return launch_gui()
        if args.command in ("doctor", "status"):
            return _cmd_doctor(args)
        if args.command == "patch":
            return _cmd_patch(args)
        if args.command == "restore":
            return _cmd_restore(args)
        if args.command == "backups":
            return _cmd_backups(args)
        if args.command == "autostart":
            return _cmd_autostart(args)
        if args.command == "shortcut":
            return _cmd_shortcut(args)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0
