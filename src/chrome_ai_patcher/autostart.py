"""Cross-platform native OS autostart and silent auto-patch guard."""
from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from chrome_ai_patcher.backup import DEFAULT_BACKUP_ROOT, create_backup
from chrome_ai_patcher.chrome_paths import discover_installations, find_running_chrome
from chrome_ai_patcher.patcher import (
    InstallDiagnosis,
    diagnose_installation,
    patch_local_state,
    patch_profile_preferences,
    patch_v2_seeds,
)

APP_DIR = Path.home() / ".chrome-ai-patcher"
AUTO_LOG_PATH = APP_DIR / "auto-patch.log"
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_VALUE_NAME = "ChromeAIPatcher"
MACOS_LABEL = "com.dasmanka.chrome-ai-patcher"
MACOS_PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{MACOS_LABEL}.plist"
LINUX_DESKTOP_PATH = Path.home() / ".config" / "autostart" / "chrome-ai-patcher.desktop"


@dataclass(frozen=True)
class AutostartStatus:
    enabled: bool
    platform: str
    location: str
    command: str | None


def build_autostart_command(
    *,
    country: str = "us",
    profile_prefs: bool = False,
    labs: bool = False,
) -> list[str]:
    """Return the argv list executed silently at user login."""
    if getattr(sys, "frozen", False):
        base = [str(Path(sys.executable).resolve())]
    else:
        exe = Path(sys.executable).resolve()
        if sys.platform.startswith("win32"):
            pythonw = exe.with_name("pythonw.exe")
            if pythonw.is_file():
                exe = pythonw
        base = [str(exe), "-m", "chrome_ai_patcher"]
    cmd = [*base, "patch", "--auto", "--country", country]
    if profile_prefs:
        cmd.append("--profile-prefs")
    if labs:
        cmd.append("--labs")
    return cmd


def _format_win_cmdline(argv: list[str]) -> str:
    return subprocess.list2cmdline(argv)


def _append_auto_log(message: str) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines: list[str] = []
    if AUTO_LOG_PATH.is_file():
        lines = AUTO_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[-49:]
    lines.append(f"[{stamp}] {message}")
    AUTO_LOG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_last_auto_log() -> str | None:
    if not AUTO_LOG_PATH.is_file():
        return None
    lines = [ln.strip() for ln in AUTO_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    return lines[-1] if lines else None


def get_autostart_status(
    *,
    macos_plist: Path = MACOS_PLIST_PATH,
    linux_desktop: Path = LINUX_DESKTOP_PATH,
) -> AutostartStatus:
    if sys.platform.startswith("win32"):
        import winreg  # type: ignore[import-not-found]
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, WIN_VALUE_NAME)
                return AutostartStatus(True, "win32", f"HKCU\\{WIN_RUN_KEY}\\{WIN_VALUE_NAME}", str(val))
        except FileNotFoundError:
            return AutostartStatus(False, "win32", f"HKCU\\{WIN_RUN_KEY}\\{WIN_VALUE_NAME}", None)

    if sys.platform.startswith("darwin"):
        if macos_plist.is_file():
            try:
                data = plistlib.loads(macos_plist.read_bytes())
                args = data.get("ProgramArguments", [])
                return AutostartStatus(True, "darwin", str(macos_plist), " ".join(args))
            except Exception:
                return AutostartStatus(True, "darwin", str(macos_plist), None)
        return AutostartStatus(False, "darwin", str(macos_plist), None)

    if linux_desktop.is_file():
        cmd = None
        for line in linux_desktop.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Exec="):
                cmd = line[5:].strip()
                break
        return AutostartStatus(True, sys.platform, str(linux_desktop), cmd)
    return AutostartStatus(False, sys.platform, str(linux_desktop), None)


def install_autostart(
    *,
    country: str = "us",
    profile_prefs: bool = False,
    labs: bool = False,
    macos_plist: Path = MACOS_PLIST_PATH,
    linux_desktop: Path = LINUX_DESKTOP_PATH,
) -> AutostartStatus:
    argv = build_autostart_command(country=country, profile_prefs=profile_prefs, labs=labs)

    if sys.platform.startswith("win32"):
        import winreg  # type: ignore[import-not-found]
        cmdline = _format_win_cmdline(argv)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as key:
            winreg.SetValueEx(key, WIN_VALUE_NAME, 0, winreg.REG_SZ, cmdline)
        return AutostartStatus(True, "win32", f"HKCU\\{WIN_RUN_KEY}\\{WIN_VALUE_NAME}", cmdline)

    if sys.platform.startswith("darwin"):
        macos_plist.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "Label": MACOS_LABEL,
            "ProgramArguments": argv,
            "RunAtLoad": True,
            "StartInterval": 21600,
            "StandardOutPath": str(APP_DIR / "launchd.out.log"),
            "StandardErrorPath": str(APP_DIR / "launchd.err.log"),
        }
        macos_plist.write_bytes(plistlib.dumps(payload))
        return AutostartStatus(True, "darwin", str(macos_plist), " ".join(argv))

    linux_desktop.parent.mkdir(parents=True, exist_ok=True)
    exec_line = shlex.join(argv)
    desktop_entry = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Chrome AI Patcher (Auto-Patch)\n"
        "Comment=Keep Chrome AI / Gemini enabled automatically after browser updates\n"
        f"Exec={exec_line}\n"
        "Hidden=false\n"
        "NoDisplay=true\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    linux_desktop.write_text(desktop_entry, encoding="utf-8")
    return AutostartStatus(True, sys.platform, str(linux_desktop), exec_line)


def remove_autostart(
    *,
    macos_plist: Path = MACOS_PLIST_PATH,
    linux_desktop: Path = LINUX_DESKTOP_PATH,
) -> AutostartStatus:
    if sys.platform.startswith("win32"):
        import winreg  # type: ignore[import-not-found]
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, WIN_VALUE_NAME)
        except FileNotFoundError:
            pass
        return AutostartStatus(False, "win32", f"HKCU\\{WIN_RUN_KEY}\\{WIN_VALUE_NAME}", None)

    if sys.platform.startswith("darwin"):
        macos_plist.unlink(missing_ok=True)
        return AutostartStatus(False, "darwin", str(macos_plist), None)

    linux_desktop.unlink(missing_ok=True)
    return AutostartStatus(False, sys.platform, str(linux_desktop), None)


def needs_patch(diag: InstallDiagnosis, target_country: str = "us") -> bool:
    """Return True if Local State or V2 seed country/eligibility needs patching."""
    if not diag.local_state_exists:
        return False
    if diag.variations_country != target_country:
        return True
    if not (
        isinstance(diag.permanent_country, list)
        and len(diag.permanent_country) >= 2
        and diag.permanent_country[1] == target_country
    ):
        return True
    if any(v is not True for v in diag.glic_flags.values()):
        return True
    for val in (diag.safe_seed_session_country, diag.safe_seed_permanent_country):
        if val is not None and val != target_country:
            return True
    for meta in diag.v2_seeds.values():
        if not meta.get("present") or "error" in meta:
            continue
        for fld in ("session_country_code", "permanent_country_code"):
            val = meta.get(fld)
            if val is not None and val != target_country:
                return True
    return False


def run_auto_patch(
    *,
    channels: list[str] | None = None,
    custom_user_data_dir: Path | None = None,
    country: str = "us",
    backup_root: Path = DEFAULT_BACKUP_ROOT,
    profile_prefs: bool = False,
    labs: bool = False,
    skip_if_chrome_running: bool = True,
) -> dict[str, object]:
    """Quietly patch only channels that need it, without interrupting active browsing."""
    installs = discover_installations(channels, custom_user_data_dir)
    if not installs:
        _append_auto_log("No Chrome installations detected.")
        return {"action": "no-chrome", "patched_channels": []}

    to_patch = [
        inst
        for inst in installs
        if needs_patch(diagnose_installation(inst, target_country=country), target_country=country)
    ]
    if not to_patch:
        _append_auto_log(f"All good ({len(installs)} channel(s) already set to {country}).")
        return {"action": "up-to-date", "patched_channels": []}

    if skip_if_chrome_running and find_running_chrome():
        names = ", ".join(i.channel for i in to_patch)
        _append_auto_log(f"Deferred auto-patch ({names}): Chrome is currently running.")
        return {"action": "deferred-chrome-running", "patched_channels": []}

    snap_dir, _ = create_backup(
        to_patch, backup_root=backup_root, include_profile_prefs=profile_prefs
    )
    patched: list[str] = []
    for inst in to_patch:
        patch_v2_seeds(inst, country=country)
        patch_local_state(inst, country=country, include_labs=labs)
        if profile_prefs:
            patch_profile_preferences(inst)
        patched.append(inst.channel)

    _append_auto_log(
        f"Auto-patched {', '.join(patched)} -> {country} (backup: {snap_dir.name})."
    )
    return {
        "action": "patched",
        "patched_channels": patched,
        "backup": str(snap_dir),
    }
