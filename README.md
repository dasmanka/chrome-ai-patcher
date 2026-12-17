# chrome-ai-patcher

[![CI](https://github.com/dasmanka/chrome-ai-patcher/actions/workflows/ci.yml/badge.svg)](https://github.com/dasmanka/chrome-ai-patcher/actions/workflows/ci.yml)
[![Python 3.10–3.14](https://img.shields.io/badge/python-3.10%20--%203.14-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

A safe, cross-platform CLI to enable **Gemini in Chrome (Glic)**, AI History Search, and Chrome AI features on **Chrome 155+** (Windows, macOS, Linux) without wiping profiles or reinstalling Chrome.

## Why This Exists

On Chrome 155+, patching `Local State` alone is no longer enough: Chromium stores variation country metadata in Zstandard-compressed `StoredSeedInfo` protobuf files (**`VariationsSeedV2`** and **`VariationsSafeSeedV2`**). If those binary seed files still hold a non-supported country code, Chrome recalculates `is_glic_eligible = false` on startup.

`chrome-ai-patcher` handles the full stack safely and transparently:

- **Wire-level V2 seed patching (Chrome 155+)**: Decompresses `VariationsSeedV2` and `VariationsSafeSeedV2` with Zstandard (`compression.zstd` on Python 3.14+, `zstandard` on Python 3.10–3.13), updates **only** protobuf fields `6` (`session_country_code`) and `7` (`permanent_country_code`), verifies byte-for-byte preservation of `data`, `signature`, `milestone`, timestamps, `permanent_version`, and all unknown fields, then recompresses and round-trip validates before writing.
- **Complete `Local State` patching**: Updates all recursive `is_glic_eligible` keys, `variations_country`, `variations_permanent_consistency_country`, and both safe-seed country keys (`variations_safe_seed_session_consistency_country` and `variations_safe_seed_permanent_consistency_country`).
- **Graceful Chrome shutdown**: Asks Chrome to exit cleanly before falling back to force-termination, avoiding `variations_crash_streak` increments that trigger safe-seed fallback.
- **Automatic SHA-256 backups & one-command restore**: Every run creates a timestamped snapshot with `manifest.json` SHA-256 checksums so you can roll back cleanly at any time.
- **Diagnostics & dry-run**: `doctor` inspects every channel (Stable, Beta, Dev, Canary) and highlights mismatched seed countries, crash streaks, and profile eligibility. `--dry-run` previews every change without writing to disk.
- **Optional power flags**: Opt-in `--profile-prefs` (patches per-profile Glic/Gemini preferences), `--labs` (adds Glic entries to `enabled_labs_experiments`), and `--launch-args` (restarts Chrome with `--variations-override-country=us` and `--disable-features=GlicUseSessionCountryForFiltering`).

## Quick Start (`uv`)

Run directly without cloning via `uvx`, or clone and run locally:

```bash
# Run directly from GitHub
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher doctor
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher patch --dry-run
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher patch
```

Or from a local checkout:

```bash
git clone https://github.com/dasmanka/chrome-ai-patcher.git
cd chrome-ai-patcher
uv sync --extra dev
uv run chrome-ai-patcher doctor
uv run chrome-ai-patcher patch
```

## Commands

| Command | Description |
| --- | --- |
| `chrome-ai-patcher doctor` | Inspect all Chrome channels (`Local State`, V2 seeds, crash streak, Glic flags). Supports `--json`. |
| `chrome-ai-patcher patch --dry-run` | Preview every planned change without closing Chrome or modifying files. |
| `chrome-ai-patcher patch` | Close Chrome gracefully, create a SHA-256 backup, patch V2 seeds + `Local State`, and restart Chrome. |
| `chrome-ai-patcher patch --channel stable --verify` | Target only Chrome Stable and verify post-restart eligibility. |
| `chrome-ai-patcher patch --profile-prefs --launch-args` | Also patch profile `Preferences` and relaunch Chrome with country-override flags. |
| `chrome-ai-patcher backups` | List all timestamped snapshots stored in `~/.chrome-ai-patcher/backups/`. |
| `chrome-ai-patcher restore [SNAPSHOT_ID]` | Verify SHA-256 checksums and atomically restore the latest (or specified) backup. |

## Useful Options

- `--channel stable|beta|dev|canary` (repeatable) — target specific Chrome channels.
- `--user-data-dir <PATH>` — patch a custom or portable Chrome profile directory.
- `--country <ISO2>` — target country code (default: `us`).
- `--no-close` / `--no-restart` — manage Chrome lifecycle yourself.
- `--skip-v2-seeds` — patch only `Local State`.
- `--json` — emit structured JSON output for automation.

## How V2 Seed Patching Works

Chromium's `StoredSeedInfo` protobuf (`components/variations/proto/stored_seed_info.proto`) wraps the signed variation seed along with country metadata:

- Field `1` (`data`) & Field `2` (`signature`): **preserved byte-for-byte**
- Fields `3`–`5` (`milestone`, `seed_date`, `client_fetch_time`): **preserved byte-for-byte**
- Field `6` (`session_country_code`) & Field `7` (`permanent_country_code`): **updated to `us`**
- Fields `8`–`9` (`permanent_version`, `session_geo_level1`) & any unknown future fields: **preserved byte-for-byte**

Before writing to disk, `chrome-ai-patcher` re-parses the patched protobuf to assert exact byte-for-byte equality of every non-country record, verifies Zstandard round-trip decompression, and swaps the file atomically via `os.replace`.

## Notes & Troubleshooting

- **Session country on non-US IP**: Chrome keeps `permanent_country_code = "us"` and `is_glic_eligible = true`, but on live variation fetches it may refresh `session_country_code` to match your active IP. Use a US VPN or pass `--launch-args` (`--variations-override-country=us --disable-features=GlicUseSessionCountryForFiltering`) if Gemini checks session country on your account.
- **Account / policy eligibility**: Server-side Google account restrictions, enterprise policies, or Chrome language settings (English US recommended) can still block Gemini in Chrome independently of local seed state.
- **Not affiliated with Google**: Use at your own risk; backups are enabled by default.

## Development & Tests

```bash
uv sync --extra dev
uv run pytest -v
```

## Acknowledgments

Inspired by [lcandy2/enable-chrome-ai](https://github.com/lcandy2/enable-chrome-ai), [Issue #33](https://github.com/lcandy2/enable-chrome-ai/issues/33) (Chrome 155+ V2 seed root cause & workaround), and [PR #28](https://github.com/lcandy2/enable-chrome-ai/pull/28) (safe-seed keys, profile prefs, and launch args).

## License

[MIT](LICENSE)
