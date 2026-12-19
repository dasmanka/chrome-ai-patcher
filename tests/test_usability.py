"""Tests for autostart, silent auto-patch, shortcuts, and CLI v0.2.0 usability."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from chrome_ai_patcher import autostart
from chrome_ai_patcher.chrome_paths import ChromeInstall
from chrome_ai_patcher.cli import main as cli_main
from chrome_ai_patcher.patcher import diagnose_installation
from chrome_ai_patcher.proto_seed import compress_zstd, encode_string_field
from chrome_ai_patcher.shortcuts import create_chrome_ai_shortcut


def _make_fake_chrome_dir(tmp_path: Path) -> ChromeInstall:
    ud = tmp_path / "User Data"
    ud.mkdir()
    (ud / "Last Version").write_text("159.0.8154.59", encoding="utf-8")
    (ud / "Local State").write_text(
        json.dumps({
            "variations_country": "ru",
            "variations_permanent_consistency_country": ["159.0.8154.59", "ru"],
            "profile": {"info_cache": {"Default": {"is_glic_eligible": False}}},
        }),
        encoding="utf-8",
    )
    seed = encode_string_field(1, "SEED") + encode_string_field(6, "ru") + encode_string_field(7, "ru")
    (ud / "VariationsSeedV2").write_bytes(compress_zstd(seed))
    return ChromeInstall(channel="stable", user_data_dir=ud)


def test_run_auto_patch_skips_when_chrome_running_and_patches_when_closed(tmp_path: Path, monkeypatch):
    inst = _make_fake_chrome_dir(tmp_path)
    backup_root = tmp_path / "backups"
    log_file = tmp_path / "auto.log"
    monkeypatch.setattr(autostart, "APP_DIR", tmp_path)
    monkeypatch.setattr(autostart, "AUTO_LOG_PATH", log_file)

    # Simulate Chrome running -> must defer without touching files
    monkeypatch.setattr(autostart, "find_running_chrome", lambda: [object()])
    res_deferred = autostart.run_auto_patch(
        custom_user_data_dir=inst.user_data_dir, backup_root=backup_root
    )
    assert res_deferred["action"] == "deferred-chrome-running"
    assert autostart.needs_patch(diagnose_installation(inst), "us") is True

    # Simulate Chrome closed -> patches cleanly and creates backup
    monkeypatch.setattr(autostart, "find_running_chrome", lambda: [])
    res_patched = autostart.run_auto_patch(
        custom_user_data_dir=inst.user_data_dir, backup_root=backup_root
    )
    assert res_patched["action"] == "patched"
    assert res_patched["patched_channels"] == ["custom"]
    assert autostart.needs_patch(diagnose_installation(inst), "us") is False

    # Second run -> skips immediately as up-to-date
    res_noop = autostart.run_auto_patch(
        custom_user_data_dir=inst.user_data_dir, backup_root=backup_root
    )
    assert res_noop["action"] == "up-to-date"
    assert autostart.read_last_auto_log() is not None


def test_autostart_plist_and_desktop_files(tmp_path: Path, monkeypatch):
    plist_path = tmp_path / "LaunchAgents" / "com.dasmanka.chrome-ai-patcher.plist"
    desktop_path = tmp_path / "autostart" / "chrome-ai-patcher.desktop"

    monkeypatch.setattr(sys, "platform", "darwin")
    st_mac = autostart.install_autostart(country="us", macos_plist=plist_path)
    assert st_mac.enabled is True
    assert plist_path.is_file()
    assert autostart.get_autostart_status(macos_plist=plist_path).enabled is True
    assert autostart.remove_autostart(macos_plist=plist_path).enabled is False
    assert not plist_path.exists()

    monkeypatch.setattr(sys, "platform", "linux")
    st_lin = autostart.install_autostart(country="us", linux_desktop=desktop_path)
    assert st_lin.enabled is True
    assert desktop_path.is_file()
    assert "--auto" in desktop_path.read_text(encoding="utf-8")
    assert autostart.get_autostart_status(linux_desktop=desktop_path).enabled is True
    assert autostart.remove_autostart(linux_desktop=desktop_path).enabled is False
    assert not desktop_path.exists()


def test_shortcut_creation_in_temp_dir(tmp_path: Path):
    fake_chrome = tmp_path / ("chrome.exe" if sys.platform.startswith("win32") else "chrome")
    fake_chrome.write_text("binary", encoding="utf-8")
    out = create_chrome_ai_shortcut(
        channel="stable", country="us", target_dir=tmp_path / "desk", chrome_exe=fake_chrome
    )
    assert out.is_file()


def test_cli_auto_patch_json(tmp_path: Path, monkeypatch, capsys):
    inst = _make_fake_chrome_dir(tmp_path)
    monkeypatch.setattr(autostart, "find_running_chrome", lambda: [])
    monkeypatch.setattr(autostart, "APP_DIR", tmp_path)
    monkeypatch.setattr(autostart, "AUTO_LOG_PATH", tmp_path / "auto.log")
    rc = cli_main([
        "patch",
        "--auto",
        "--user-data-dir", str(inst.user_data_dir),
        "--backup-dir", str(tmp_path / "backups"),
        "--json",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "patched"
