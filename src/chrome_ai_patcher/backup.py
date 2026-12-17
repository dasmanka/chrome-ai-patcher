"""Timestamped SHA-256 backup and verified restore for Chrome AI patch files."""
from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from chrome_ai_patcher.chrome_paths import ChromeInstall, discover_profiles
from chrome_ai_patcher.patcher import atomic_write_bytes
from chrome_ai_patcher.proto_seed import SEED_FILENAMES

DEFAULT_BACKUP_ROOT = Path.home() / ".chrome-ai-patcher" / "backups"


@dataclass(frozen=True)
class BackupEntry:
    channel: str
    relative_path: str
    original_path: str
    backup_relpath: str
    sha256: str
    size_bytes: int


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_backup(
    installs: list[ChromeInstall],
    *,
    backup_root: Path = DEFAULT_BACKUP_ROOT,
    include_profile_prefs: bool = False,
) -> tuple[Path, list[BackupEntry]]:
    """Back up Local State, V2 seed files, and optionally profile Preferences."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%SZ")
    snapshot_dir = backup_root / stamp
    suffix = 1
    while snapshot_dir.exists():
        snapshot_dir = backup_root / f"{stamp}-{suffix}"
        suffix += 1
    snapshot_dir.mkdir(parents=True, exist_ok=False)

    entries: list[BackupEntry] = []
    for inst in installs:
        targets: list[tuple[str, Path]] = []
        for fname in ("Local State", *SEED_FILENAMES):
            p = inst.user_data_dir / fname
            if p.is_file():
                targets.append((fname, p))
        if include_profile_prefs:
            for prof in discover_profiles(inst.user_data_dir):
                pref = prof / "Preferences"
                if pref.is_file():
                    targets.append((f"{prof.name}/Preferences", pref))

        for rel, src in targets:
            dst = snapshot_dir / inst.channel / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            entries.append(
                BackupEntry(
                    channel=inst.channel,
                    relative_path=rel,
                    original_path=str(src),
                    backup_relpath=str(dst.relative_to(snapshot_dir).as_posix()),
                    sha256=sha256_file(dst),
                    size_bytes=dst.stat().st_size,
                )
            )

    manifest = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "files": [e.__dict__ for e in entries],
    }
    (snapshot_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return snapshot_dir, entries


def list_backups(backup_root: Path = DEFAULT_BACKUP_ROOT) -> list[dict[str, Any]]:
    if not backup_root.is_dir():
        return []
    snapshots: list[dict[str, Any]] = []
    for child in sorted(backup_root.iterdir(), reverse=True):
        manifest_path = child / "manifest.json"
        if not child.is_dir() or not manifest_path.is_file():
            continue
        try:
            data = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        snapshots.append(
            {
                "id": child.name,
                "path": str(child),
                "created_utc": data.get("created_utc"),
                "file_count": len(data.get("files", [])),
            }
        )
    return snapshots


def restore_backup(
    snapshot_id: str | None = None,
    *,
    backup_root: Path = DEFAULT_BACKUP_ROOT,
    channels: list[str] | None = None,
    dry_run: bool = False,
) -> tuple[Path, list[dict[str, str]]]:
    """Verify SHA-256 checksums and atomically restore a backup snapshot."""
    if snapshot_id is None:
        all_snaps = list_backups(backup_root)
        if not all_snaps:
            raise FileNotFoundError(f"No backups found in {backup_root}")
        snapshot_dir = Path(all_snaps[0]["path"])
    else:
        candidate = Path(snapshot_id)
        snapshot_dir = candidate if candidate.is_dir() else (backup_root / snapshot_id)
        if not (snapshot_dir / "manifest.json").is_file():
            raise FileNotFoundError(f"Backup snapshot not found: {snapshot_id}")

    manifest = json.loads((snapshot_dir / "manifest.json").read_text(encoding="utf-8"))
    wanted = {c.strip().lower() for c in channels} if channels else None
    restored: list[dict[str, str]] = []

    for item in manifest.get("files", []):
        ch = item["channel"]
        if wanted is not None and ch.lower() not in wanted:
            continue
        src = snapshot_dir / item["backup_relpath"]
        dst = Path(item["original_path"])
        if not src.is_file():
            raise FileNotFoundError(f"Missing backup file: {src}")
        actual_hash = sha256_file(src)
        if actual_hash != item["sha256"]:
            raise ValueError(
                f"Checksum mismatch for {src}: expected {item['sha256']}, got {actual_hash}"
            )
        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(dst, src.read_bytes())
        restored.append(
            {
                "channel": ch,
                "file": item["relative_path"],
                "target": str(dst),
                "status": "dry-run" if dry_run else "restored",
            }
        )
    return snapshot_dir, restored
