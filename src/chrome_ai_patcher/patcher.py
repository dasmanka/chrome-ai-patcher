"""Atomic inspection and patching for Chrome Local State, V2 seeds, and Preferences."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from chrome_ai_patcher.chrome_paths import ChromeInstall, discover_profiles
from chrome_ai_patcher.proto_seed import (
    SEED_FILENAMES,
    SeedFormatError,
    decompress_zstd,
    patch_seed_zstd_bytes,
    summarize_seed_proto,
)

FORCED_LABS_EXPERIMENTS = (
    "glic@1",
    "glic-actor@1",
    "glic-entrypoint-variations@1",
)

PROFILE_PREF_DEFAULTS: dict[tuple[str, ...], Any] = {
    ("browser", "gemini_settings"): 0,
    ("glic", "pinned_to_tabstrip"): True,
    ("sync", "glic_rollout_eligibility"): True,
}


def recommended_launch_args(country: str = "us") -> list[str]:
    return [
        f"--variations-override-country={country}",
        "--disable-features=GlicUseSessionCountryForFiltering",
    ]


def atomic_write_bytes(target: Path, data: bytes) -> None:
    tmp = target.with_name(f"{target.name}.tmp_patch")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, target)
    except Exception:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise


def atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    # Sanity-check serialization before touching target
    json.loads(raw.decode("utf-8"))
    atomic_write_bytes(target, raw)


def find_glic_flags(obj: Any, prefix: str = "") -> list[tuple[str, Any]]:
    hits: list[tuple[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{prefix}.{k}" if prefix else str(k)
            if k == "is_glic_eligible":
                hits.append((p, v))
            elif isinstance(v, (dict, list)):
                hits.extend(find_glic_flags(v, p))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            if isinstance(item, (dict, list)):
                hits.extend(find_glic_flags(item, f"{prefix}[{i}]"))
    return hits


def set_all_glic_eligible(obj: Any) -> int:
    """Recursively set all `is_glic_eligible` keys to True. Returns count changed."""
    count = 0
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "is_glic_eligible" and v is not True:
                obj[k] = True
                count += 1
            elif isinstance(v, (dict, list)):
                count += set_all_glic_eligible(v)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                count += set_all_glic_eligible(item)
    return count


@dataclass
class FileChange:
    file: str
    status: str  # "patched" | "unchanged" | "skipped" | "error" | "dry-run"
    details: list[str] = field(default_factory=list)


@dataclass
class InstallDiagnosis:
    channel: str
    user_data_dir: str
    version: str | None
    local_state_exists: bool
    variations_country: str | None = None
    permanent_country: list[Any] | None = None
    safe_seed_session_country: str | None = None
    safe_seed_permanent_country: str | None = None
    glic_flags: dict[str, Any] = field(default_factory=dict)
    v2_seeds: dict[str, dict[str, Any]] = field(default_factory=dict)
    crash_streak: int | None = None
    warnings: list[str] = field(default_factory=list)


def diagnose_installation(install: ChromeInstall, target_country: str = "us") -> InstallDiagnosis:
    diag = InstallDiagnosis(
        channel=install.channel,
        user_data_dir=str(install.user_data_dir),
        version=install.last_version,
        local_state_exists=install.local_state_path.is_file(),
    )
    if diag.local_state_exists:
        try:
            ls = json.loads(install.local_state_path.read_text(encoding="utf-8"))
        except Exception as exc:
            diag.warnings.append(f"Failed to parse Local State: {exc}")
            ls = {}
        diag.variations_country = ls.get("variations_country")
        diag.permanent_country = ls.get("variations_permanent_consistency_country")
        diag.safe_seed_session_country = ls.get(
            "variations_safe_seed_session_consistency_country"
        )
        diag.safe_seed_permanent_country = ls.get(
            "variations_safe_seed_permanent_consistency_country"
        )
        diag.glic_flags = dict(find_glic_flags(ls))

        if diag.variations_country != target_country:
            diag.warnings.append(
                f"Local State variations_country is {diag.variations_country!r} (expected {target_country!r})"
            )
        if not (
            isinstance(diag.permanent_country, list)
            and len(diag.permanent_country) >= 2
            and diag.permanent_country[1] == target_country
        ):
            diag.warnings.append(
                f"Local State permanent country is {diag.permanent_country!r}"
            )
        ineligible = [k for k, v in diag.glic_flags.items() if v is not True]
        if ineligible:
            diag.warnings.append(f"{len(ineligible)} profile(s) have is_glic_eligible=false")
        for label, val in (
            ("variations_safe_seed_session_consistency_country", diag.safe_seed_session_country),
            ("variations_safe_seed_permanent_consistency_country", diag.safe_seed_permanent_country),
        ):
            if val is not None and val != target_country:
                diag.warnings.append(f"Local State {label} is {val!r} (expected {target_country!r})")
    else:
        diag.warnings.append("Local State not found (launch Chrome once first)")

    # Check Variations crash streak file (safe-seed fallback trigger at >= 3)
    var_file = install.user_data_dir / "Variations"
    if var_file.is_file():
        try:
            vdata = json.loads(var_file.read_text(encoding="utf-8"))
            streak = vdata.get("variations_crash_streak")
            if isinstance(streak, int):
                diag.crash_streak = streak
                if streak >= 3:
                    diag.warnings.append(
                        f"variations_crash_streak={streak} (>=3 triggers safe-seed fallback)"
                    )
        except Exception:
            pass

    for seed_name in SEED_FILENAMES:
        sp = install.user_data_dir / seed_name
        if not sp.is_file():
            diag.v2_seeds[seed_name] = {"present": False}
            continue
        try:
            dec = decompress_zstd(sp.read_bytes())
            summary = summarize_seed_proto(dec)
            summary["present"] = True
            summary["compressed_bytes"] = sp.stat().st_size
            summary["protobuf_bytes"] = len(dec)
            diag.v2_seeds[seed_name] = summary
            for fld in ("session_country_code", "permanent_country_code"):
                val = summary.get(fld)
                if val is not None and val != target_country:
                    diag.warnings.append(
                        f"{seed_name}.{fld} is {val!r} (expected {target_country!r})"
                    )
        except SeedFormatError as exc:
            diag.v2_seeds[seed_name] = {"present": True, "error": str(exc)}
            diag.warnings.append(f"{seed_name} failed to decode: {exc}")

    return diag


def patch_local_state(
    install: ChromeInstall,
    *,
    country: str = "us",
    include_labs: bool = False,
    dry_run: bool = False,
) -> FileChange:
    path = install.local_state_path
    if not path.is_file():
        return FileChange("Local State", "skipped", ["file not found"])
    data = json.loads(path.read_text(encoding="utf-8"))
    version = install.last_version
    details: list[str] = []

    glic_changed = set_all_glic_eligible(data)
    if glic_changed:
        details.append(f"is_glic_eligible -> true ({glic_changed} updated)")

    if data.get("variations_country") != country:
        old = data.get("variations_country")
        data["variations_country"] = country
        details.append(f"variations_country: {old!r} -> {country!r}")

    perm = data.get("variations_permanent_consistency_country")
    if isinstance(perm, list) and len(perm) >= 2:
        new_ver = version or perm[0]
        if perm[0] != new_ver or perm[1] != country:
            details.append(
                f"variations_permanent_consistency_country: {perm[:2]!r} -> {[new_ver, country]!r}"
            )
            perm[0] = new_ver
            perm[1] = country

    for safe_key in (
        "variations_safe_seed_permanent_consistency_country",
        "variations_safe_seed_session_consistency_country",
    ):
        if safe_key in data and data.get(safe_key) != country:
            old = data.get(safe_key)
            data[safe_key] = country
            details.append(f"{safe_key}: {old!r} -> {country!r}")

    if include_labs:
        browser = data.setdefault("browser", {})
        if isinstance(browser, dict):
            labs = browser.setdefault("enabled_labs_experiments", [])
            if isinstance(labs, list):
                added = [exp for exp in FORCED_LABS_EXPERIMENTS if exp not in labs]
                if added:
                    labs.extend(added)
                    details.append(f"enabled_labs_experiments += {added}")

    if not details:
        return FileChange("Local State", "unchanged", ["already up to date"])
    if dry_run:
        return FileChange("Local State", "dry-run", details)
    atomic_write_json(path, data)
    return FileChange("Local State", "patched", details)


def patch_v2_seeds(
    install: ChromeInstall,
    *,
    country: str = "us",
    add_missing: bool = False,
    dry_run: bool = False,
) -> list[FileChange]:
    changes: list[FileChange] = []
    for fname in SEED_FILENAMES:
        fpath = install.user_data_dir / fname
        if not fpath.is_file():
            changes.append(FileChange(fname, "skipped", ["not present (pre-155 or unused)"]))
            continue
        try:
            raw = fpath.read_bytes()
            recomp, res = patch_seed_zstd_bytes(raw, country=country, add_missing=add_missing)
        except SeedFormatError as exc:
            changes.append(FileChange(fname, "error", [str(exc)]))
            continue

        if not res.changed:
            changes.append(FileChange(fname, "unchanged", ["country fields already match"]))
            continue

        notes = [
            f"session_country_code: {res.before_session!r} -> {res.after_session!r}",
            f"permanent_country_code: {res.before_permanent!r} -> {res.after_permanent!r}",
            f"other protobuf bytes preserved identically ({len(res.patched_proto)} B)",
        ]
        if res.added_fields:
            notes.append(f"added missing fields: {list(res.added_fields)}")
        if dry_run:
            changes.append(FileChange(fname, "dry-run", notes))
            continue

        atomic_write_bytes(fpath, recomp)
        changes.append(FileChange(fname, "patched", notes))
    return changes


def _set_nested(obj: dict[str, Any], path: tuple[str, ...], value: Any) -> bool:
    cur: Any = obj
    for key in path[:-1]:
        nxt = cur.get(key)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[key] = nxt
        cur = nxt
    leaf = path[-1]
    if cur.get(leaf) == value:
        return False
    cur[leaf] = value
    return True


def patch_profile_preferences(
    install: ChromeInstall,
    *,
    dry_run: bool = False,
) -> list[FileChange]:
    changes: list[FileChange] = []
    for prof_dir in discover_profiles(install.user_data_dir):
        pref_path = prof_dir / "Preferences"
        label = f"{prof_dir.name}/Preferences"
        try:
            data = json.loads(pref_path.read_text(encoding="utf-8"))
        except Exception as exc:
            changes.append(FileChange(label, "error", [f"parse failed: {exc}"]))
            continue
        updated: list[str] = []
        for key_path, target_val in PROFILE_PREF_DEFAULTS.items():
            if _set_nested(data, key_path, target_val):
                updated.append(f"{'.'.join(key_path)} -> {target_val!r}")
        if not updated:
            changes.append(FileChange(label, "unchanged", ["already set"]))
        elif dry_run:
            changes.append(FileChange(label, "dry-run", updated))
        else:
            atomic_write_json(pref_path, data)
            changes.append(FileChange(label, "patched", updated))
    return changes
