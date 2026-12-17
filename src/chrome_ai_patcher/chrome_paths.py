"""Cross-platform Chrome channel discovery, profile detection, and process control."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

EXCLUDED_PROFILE_DIRS = frozenset({
    "Avatars",
    "CertificateRevocation",
    "Crashpad",
    "Crowd Deny",
    "DesktopSharingHub",
    "Guest Profile",
    "OnDeviceHeadSuggestModel",
    "OptimizationGuidePredictionModels",
    "Safe Browsing",
    "ShaderCache",
    "Snapshots",
    "System Profile",
    "WidevineCdm",
})

MACOS_TOP_LEVEL_NAMES = frozenset({
    "Google Chrome",
    "Google Chrome Beta",
    "Google Chrome Dev",
    "Google Chrome Canary",
})

LINUX_EXE_NAMES = frozenset({
    "chrome",
    "google-chrome",
    "google-chrome-stable",
    "google-chrome-beta",
    "google-chrome-unstable",
})


@dataclass(frozen=True)
class ChromeInstall:
    channel: str
    user_data_dir: Path

    @property
    def local_state_path(self) -> Path:
        return self.user_data_dir / "Local State"

    @property
    def last_version(self) -> str | None:
        lv = self.user_data_dir / "Last Version"
        if not lv.is_file():
            return None
        text = lv.read_text(encoding="utf-8", errors="replace").strip()
        return text or None

    @property
    def major_version(self) -> int | None:
        lv = self.last_version
        if not lv:
            return None
        try:
            return int(lv.split(".")[0])
        except ValueError:
            return None


def _platform_channel_map(platform: str | None = None) -> dict[str, str]:
    plat = platform or sys.platform
    if plat.startswith("win32"):
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
        base = Path(local_app) / "Google"
        return {
            "stable": str(base / "Chrome" / "User Data"),
            "beta": str(base / "Chrome Beta" / "User Data"),
            "dev": str(base / "Chrome Dev" / "User Data"),
            "canary": str(base / "Chrome SxS" / "User Data"),
        }
    if plat.startswith("darwin"):
        base = Path.home() / "Library/Application Support/Google"
        return {
            "stable": str(base / "Chrome"),
            "beta": str(base / "Chrome Beta"),
            "dev": str(base / "Chrome Dev"),
            "canary": str(base / "Chrome Canary"),
        }
    if plat.startswith("linux"):
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        return {
            "stable": str(base / "google-chrome"),
            "beta": str(base / "google-chrome-beta"),
            "dev": str(base / "google-chrome-unstable"),
            "canary": str(base / "google-chrome-canary"),
        }
    raise RuntimeError(f"Unsupported platform: {plat}")


def discover_installations(
    channels: list[str] | None = None,
    custom_user_data_dir: Path | None = None,
) -> list[ChromeInstall]:
    if custom_user_data_dir is not None:
        resolved = custom_user_data_dir.expanduser().resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Custom Chrome User Data dir not found: {resolved}")
        return [ChromeInstall(channel="custom", user_data_dir=resolved)]

    wanted = {c.strip().lower() for c in channels} if channels else None
    found: list[ChromeInstall] = []
    for ch, raw_path in _platform_channel_map().items():
        if wanted is not None and ch not in wanted:
            continue
        path = Path(raw_path).expanduser().resolve()
        if path.is_dir():
            found.append(ChromeInstall(channel=ch, user_data_dir=path))
    return found


def discover_profiles(user_data_dir: Path) -> list[Path]:
    """Return paths to real Chrome profile directories containing a Preferences file."""
    profiles: list[Path] = []
    for entry in sorted(user_data_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name in EXCLUDED_PROFILE_DIRS:
            continue
        if (entry / "Preferences").is_file():
            profiles.append(entry)
    return profiles


def _is_chrome_process(proc: psutil.Process) -> bool:
    try:
        name = proc.name()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    if sys.platform == "darwin":
        return name in MACOS_TOP_LEVEL_NAMES
    stem = os.path.splitext(name)[0].lower()
    if sys.platform.startswith("win32"):
        return stem == "chrome"
    return stem in LINUX_EXE_NAMES


def find_running_chrome() -> list[psutil.Process]:
    procs: list[psutil.Process] = []
    for proc in psutil.process_iter(["name", "pid"]):
        if _is_chrome_process(proc):
            procs.append(proc)
    return procs


def _top_level_chrome_exes(procs: list[psutil.Process]) -> list[str]:
    exes: set[str] = set()
    for proc in procs:
        try:
            parent = proc.parent()
            if parent is not None and _is_chrome_process(parent):
                continue
            exe = proc.exe()
            if exe:
                exes.add(exe)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    if not exes:
        for proc in procs:
            try:
                exe = proc.exe()
                if exe:
                    exes.add(exe)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
    return sorted(exes)


def shutdown_chrome_gracefully(timeout: float = 8.0) -> list[str]:
    """Close running Chrome instances cleanly first, falling back to force kill.

    Graceful shutdown avoids bumping `variations_crash_streak`, which can force
    Chrome onto safe-seed fallback on the next launch.
    """
    procs = find_running_chrome()
    if not procs:
        return []
    exes = _top_level_chrome_exes(procs)

    # Phase 1: ask Chrome to quit gracefully
    if sys.platform.startswith("win32"):
        subprocess.run(
            ["taskkill", "/IM", "chrome.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        for proc in procs:
            try:
                proc.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not find_running_chrome():
            return exes
        time.sleep(0.25)

    # Phase 2: force-kill any stubborn background helpers
    remaining = find_running_chrome()
    for proc in remaining:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    psutil.wait_procs(remaining, timeout=5.0)
    return exes


def _macos_app_bundle(exe_path: str) -> str | None:
    idx = exe_path.find(".app")
    return exe_path[: idx + 4] if idx != -1 else None


def restart_chrome(
    executables: list[str],
    extra_args: list[str] | None = None,
) -> None:
    """Relaunch Chrome binaries detached from the CLI process."""
    args = list(extra_args or [])
    for exe in executables:
        if sys.platform == "darwin":
            bundle = _macos_app_bundle(exe)
            if bundle:
                cmd = ["open", "-a", bundle]
                if args:
                    cmd.extend(["--args", *args])
                subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                continue
        kwargs: dict[str, object] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform.startswith("win32"):
            detached = getattr(subprocess, "DETACHED_PROCESS", 0)
            new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            kwargs["creationflags"] = detached | new_group
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen([exe, *args], **kwargs)  # type: ignore[arg-type]
