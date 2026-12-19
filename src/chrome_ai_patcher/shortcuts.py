"""Create a ready-to-click Desktop shortcut launching Chrome in AI Mode."""
from __future__ import annotations

import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from chrome_ai_patcher.patcher import recommended_launch_args


def find_chrome_executable(channel: str = "stable") -> Path | None:
    """Locate the installed Google Chrome binary for the requested channel."""
    ch = channel.lower()
    if sys.platform.startswith("win32"):
        roots = [
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")),
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")),
            Path(os.environ.get("LOCALAPPDATA", "")),
        ]
        rel_map = {
            "stable": Path("Google/Chrome/Application/chrome.exe"),
            "beta": Path("Google/Chrome Beta/Application/chrome.exe"),
            "dev": Path("Google/Chrome Dev/Application/chrome.exe"),
            "canary": Path("Google/Chrome SxS/Application/chrome.exe"),
        }
        rel = rel_map.get(ch, rel_map["stable"])
        for root in roots:
            candidate = root / rel
            if candidate.is_file():
                return candidate
        return None

    if sys.platform.startswith("darwin"):
        app_map = {
            "stable": "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "beta": "/Applications/Google Chrome Beta.app/Contents/MacOS/Google Chrome Beta",
            "dev": "/Applications/Google Chrome Dev.app/Contents/MacOS/Google Chrome Dev",
            "canary": "/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary",
        }
        p = Path(app_map.get(ch, app_map["stable"]))
        return p if p.is_file() else None

    bin_map = {
        "stable": ["google-chrome-stable", "google-chrome", "chrome"],
        "beta": ["google-chrome-beta"],
        "dev": ["google-chrome-unstable"],
        "canary": ["google-chrome-canary"],
    }
    for name in bin_map.get(ch, bin_map["stable"]):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def desktop_dir() -> Path:
    if sys.platform.startswith("win32"):
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "[Environment]::GetFolderPath('Desktop')",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            if out:
                return Path(out)
        except Exception:
            pass
    return Path.home() / "Desktop"


def create_chrome_ai_shortcut(
    *,
    channel: str = "stable",
    country: str = "us",
    target_dir: Path | None = None,
    chrome_exe: Path | None = None,
) -> Path:
    """Create a Desktop launcher that starts Chrome with AI country override args."""
    exe = chrome_exe or find_chrome_executable(channel)
    if exe is None:
        raise FileNotFoundError(f"Could not locate Google Chrome ({channel}) executable.")

    out_dir = (target_dir or desktop_dir()).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    args = recommended_launch_args(country)
    suffix = "" if channel == "stable" else f" {channel.capitalize()}"
    title = f"Google Chrome{suffix} (AI Mode)"

    if sys.platform.startswith("win32"):
        lnk = out_dir / f"{title}.lnk"
        args_str = " ".join(args)
        ps = (
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$sc = $ws.CreateShortcut('{str(lnk).replace(chr(39), chr(39)*2)}'); "
            f"$sc.TargetPath = '{str(exe).replace(chr(39), chr(39)*2)}'; "
            f"$sc.Arguments = '{args_str}'; "
            f"$sc.IconLocation = '{str(exe).replace(chr(39), chr(39)*2)},0'; "
            "$sc.Description = 'Launch Google Chrome with Gemini / Chrome AI enabled'; "
            "$sc.Save()"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            check=True,
            capture_output=True,
            text=True,
        )
        return lnk

    if sys.platform.startswith("darwin"):
        cmd_file = out_dir / f"{title}.command"
        idx = str(exe).find(".app")
        if idx != -1:
            app_path = str(exe)[: idx + 4]
            launch = f"open -a {shlex.quote(app_path)} --args {' '.join(shlex.quote(a) for a in args)}"
        else:
            launch = f"{shlex.quote(str(exe))} {' '.join(shlex.quote(a) for a in args)} &"
        cmd_file.write_text(f"#!/bin/bash\n{launch}\n", encoding="utf-8")
        cmd_file.chmod(cmd_file.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return cmd_file

    desktop_file = out_dir / f"chrome-ai-mode-{channel}.desktop"
    exec_cmd = shlex.join([str(exe), *args])
    desktop_file.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={title}\n"
        "Comment=Launch Google Chrome with Gemini / Chrome AI enabled\n"
        f"Exec={exec_cmd}\n"
        "Icon=google-chrome\n"
        "Terminal=false\n"
        "Categories=Network;WebBrowser;\n",
        encoding="utf-8",
    )
    desktop_file.chmod(desktop_file.stat().st_mode | stat.S_IXUSR)
    return desktop_file
