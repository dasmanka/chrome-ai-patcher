"""Tests for Local State, V2 seeds, profile Preferences, backup/restore, and CLI."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from chrome_ai_patcher.backup import create_backup, list_backups, restore_backup
from chrome_ai_patcher.chrome_paths import ChromeInstall
from chrome_ai_patcher.cli import main as cli_main
from chrome_ai_patcher.patcher import (
    diagnose_installation,
    patch_local_state,
    patch_profile_preferences,
    patch_v2_seeds,
)
from chrome_ai_patcher.proto_seed import (
    compress_zstd,
    decompress_zstd,
    encode_string_field,
    encode_varint,
    summarize_seed_proto,
)


def _build_sample_seed(session: str = "ru", permanent: str = "ru") -> bytes:
    return b"".join([
        encode_string_field(1, "RAW_SEED_DATA"),
        encode_string_field(2, "SIG=="),
        encode_varint((3 << 3) | 0) + encode_varint(159),
        encode_string_field(6, session),
        encode_string_field(7, permanent),
        encode_string_field(8, "159.0.8154.59"),
    ])


def _make_fake_chrome_dir(tmp_path: Path, *, with_seeds: bool = True) -> ChromeInstall:
    ud = tmp_path / "User Data"
    ud.mkdir()
    (ud / "Last Version").write_text("159.0.8154.59", encoding="utf-8")
    local_state = {
        "variations_country": "ru",
        "variations_permanent_consistency_country": ["158.0.0.1", "ru"],
        "variations_safe_seed_permanent_consistency_country": "ru",
        "variations_safe_seed_session_consistency_country": "ru",
        "profile": {
            "info_cache": {
                "Default": {"is_glic_eligible": False, "name": "Person 1"},
                "Profile 1": {"is_glic_eligible": True, "name": "Work"},
            }
        },
    }
    (ud / "Local State").write_text(json.dumps(local_state), encoding="utf-8")
    (ud / "Variations").write_text(
        json.dumps({"variations_crash_streak": 3}), encoding="utf-8"
    )
    default_prof = ud / "Default"
    default_prof.mkdir()
    (default_prof / "Preferences").write_text(json.dumps({"browser": {}}), encoding="utf-8")
    if with_seeds:
        (ud / "VariationsSeedV2").write_bytes(compress_zstd(_build_sample_seed("ru", "ru")))
        (ud / "VariationsSafeSeedV2").write_bytes(compress_zstd(_build_sample_seed("cn", "cn")))
    return ChromeInstall(channel="stable", user_data_dir=ud)


def test_dry_run_does_not_modify_files(tmp_path: Path):
    inst = _make_fake_chrome_dir(tmp_path)
    ls_before = (inst.user_data_dir / "Local State").read_bytes()
    seed_before = (inst.user_data_dir / "VariationsSeedV2").read_bytes()

    ls_res = patch_local_state(inst, country="us", dry_run=True)
    seed_res = patch_v2_seeds(inst, country="us", dry_run=True)
    pref_res = patch_profile_preferences(inst, dry_run=True)

    assert ls_res.status == "dry-run"
    assert all(r.status == "dry-run" for r in seed_res)
    assert pref_res[0].status == "dry-run"
    assert (inst.user_data_dir / "Local State").read_bytes() == ls_before
    assert (inst.user_data_dir / "VariationsSeedV2").read_bytes() == seed_before


def test_full_patch_backup_and_verified_restore(tmp_path: Path):
    inst = _make_fake_chrome_dir(tmp_path)
    backup_root = tmp_path / "backups"
    orig_ls = (inst.user_data_dir / "Local State").read_bytes()
    orig_v2 = (inst.user_data_dir / "VariationsSeedV2").read_bytes()

    snap_dir, entries = create_backup([inst], backup_root=backup_root, include_profile_prefs=True)
    assert len(entries) == 4
    assert len(list_backups(backup_root)) == 1

    ls_res = patch_local_state(inst, country="us", include_labs=True)
    seed_res = patch_v2_seeds(inst, country="us")
    pref_res = patch_profile_preferences(inst)
    assert ls_res.status == "patched"
    assert all(r.status == "patched" for r in seed_res)
    assert pref_res[0].status == "patched"

    patched_ls = json.loads((inst.user_data_dir / "Local State").read_text(encoding="utf-8"))
    assert patched_ls["variations_country"] == "us"
    assert patched_ls["variations_permanent_consistency_country"] == ["159.0.8154.59", "us"]
    assert patched_ls["variations_safe_seed_session_consistency_country"] == "us"
    assert patched_ls["profile"]["info_cache"]["Default"]["is_glic_eligible"] is True

    v2_meta = summarize_seed_proto(decompress_zstd((inst.user_data_dir / "VariationsSeedV2").read_bytes()))
    assert v2_meta["session_country_code"] == "us"
    assert v2_meta["permanent_country_code"] == "us"

    # Restore and confirm exact original bytes return
    _, restored = restore_backup(snap_dir.name, backup_root=backup_root)
    assert len(restored) == 4
    assert (inst.user_data_dir / "Local State").read_bytes() == orig_ls
    assert (inst.user_data_dir / "VariationsSeedV2").read_bytes() == orig_v2


def test_old_profile_without_v2_seeds_and_corrupt_seed(tmp_path: Path):
    inst = _make_fake_chrome_dir(tmp_path, with_seeds=False)
    res = patch_v2_seeds(inst, country="us")
    assert all(r.status == "skipped" for r in res)

    (inst.user_data_dir / "VariationsSeedV2").write_bytes(b"corrupt-data")
    res2 = patch_v2_seeds(inst, country="us")
    assert res2[0].status == "error"
    assert res2[1].status == "skipped"


def test_backup_checksum_tampering_blocks_restore(tmp_path: Path):
    inst = _make_fake_chrome_dir(tmp_path)
    backup_root = tmp_path / "backups"
    snap_dir, _ = create_backup([inst], backup_root=backup_root)
    (snap_dir / "stable" / "Local State").write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="Checksum mismatch"):
        restore_backup(snap_dir.name, backup_root=backup_root)


def test_doctor_and_cli_end_to_end(tmp_path: Path, capsys):
    inst = _make_fake_chrome_dir(tmp_path)
    backup_root = tmp_path / "backups"

    diag = diagnose_installation(inst, target_country="us")
    assert diag.crash_streak == 3
    assert any("crash_streak" in w for w in diag.warnings)
    assert any("VariationsSeedV2.session_country_code" in w for w in diag.warnings)

    rc = cli_main([
        "patch",
        "--user-data-dir", str(inst.user_data_dir),
        "--backup-dir", str(backup_root),
        "--no-close",
        "--no-restart",
        "--json",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["backup"] is not None
    assert payload["results"]["custom"][0]["status"] == "patched"

    rc2 = cli_main([
        "doctor",
        "--user-data-dir", str(inst.user_data_dir),
        "--json",
    ])
    assert rc2 == 0
    doc_out = json.loads(capsys.readouterr().out)
    # Only warning left should be the pre-existing crash_streak=3
    warnings = doc_out["installations"][0]["warnings"]
    assert all("country" not in w and "is_glic_eligible" not in w for w in warnings)
