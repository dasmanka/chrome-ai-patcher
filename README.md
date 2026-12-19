# Chrome AI Patcher

[![CI](https://github.com/dasmanka/chrome-ai-patcher/actions/workflows/ci.yml/badge.svg)](https://github.com/dasmanka/chrome-ai-patcher/actions/workflows/ci.yml)
[![Release](https://github.com/dasmanka/chrome-ai-patcher/actions/workflows/release.yml/badge.svg)](https://github.com/dasmanka/chrome-ai-patcher/actions/workflows/release.yml)
[![Python 3.10–3.14](https://img.shields.io/badge/python-3.10%20--%203.14-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Enable **Gemini in Chrome (Glic)**, AI History Search, and Chrome AI features on **Chrome 155+** — in **one click**, without wiping bookmarks, passwords, extensions, or reinstalling Chrome.

Built for both **everyday users** (simple desktop app + automatic login re-patching) and **power users** (full cross-platform CLI + JSON diagnostics).

---

## Easiest Way (No Coding / No Terminal)

1. Go to [**Releases**](https://github.com/dasmanka/chrome-ai-patcher/releases/latest) and download the app for your computer:
   - **Windows**: `ChromeAIPatcher-Windows.exe`
   - **macOS**: `ChromeAIPatcher-macOS.zip`
   - **Linux**: `ChromeAIPatcher-Linux`
2. **Double-click** the app to open it.
3. Click **"Enable Chrome AI Now"**.
   - It safely closes Chrome, saves an automatic backup, updates Chrome's settings & V2 seeds, and reopens Chrome for you.
4. *(Recommended)* Check **"Auto-patch automatically when I log in"** so Chrome updates never turn off Gemini again.
5. *(Optional)* Click **"Desktop AI Shortcut"** to add a ready-to-click **Google Chrome (AI Mode)** icon on your Desktop.

> **Changed your mind?** Click **"Restore Backup"** inside the app at any time to roll back every byte with SHA-256 verification.

---

## One-Line Install

**Windows (PowerShell):**

```powershell
irm https://raw.githubusercontent.com/dasmanka/chrome-ai-patcher/main/scripts/install.ps1 | iex
```

Downloads the standalone app, adds Desktop & Start Menu shortcuts, and launches the GUI automatically.

**macOS & Linux:**

```bash
curl -LsSf https://raw.githubusercontent.com/dasmanka/chrome-ai-patcher/main/scripts/install.sh | bash
```

---

## Why Chrome 155+ Needs This

On Chrome 155+, editing `Local State` alone is no longer enough: Chromium also reads country metadata from Zstandard-compressed `StoredSeedInfo` protobuf files (**`VariationsSeedV2`** and **`VariationsSafeSeedV2`**). If those binary seed files still hold an unsupported country code, Chrome resets `is_glic_eligible` to `false` on launch.

`chrome-ai-patcher` handles everything cleanly:

- **Wire-level V2 seed patching (Chrome 155+)**: Decompresses `VariationsSeedV2` & `VariationsSafeSeedV2`, updates **only** protobuf fields `6` (`session_country_code`) and `7` (`permanent_country_code`), verifies byte-for-byte preservation of `data`, `signature`, timestamps, version, and all unknown fields, then recompresses and round-trip validates before atomically replacing the file.
- **Complete `Local State` patching**: Updates all recursive `is_glic_eligible` flags, `variations_country`, `variations_permanent_consistency_country`, and both safe-seed country fields (`variations_safe_seed_session_consistency_country` and `variations_safe_seed_permanent_consistency_country`).
- **Graceful Chrome shutdown**: Closes Chrome cleanly before falling back to force-kill, preventing `variations_crash_streak >= 3` safe-seed fallbacks.
- **Silent Auto-Patch on Startup**: Registers a native login helper (Windows Registry `Run`, macOS `LaunchAgent`, or Linux XDG autostart) that runs silently before you open Chrome, checks if an update reset your country, patches only when needed, and **never** interrupts an already-open browser.
- **Automatic SHA-256 Backups & One-Click Restore**: Every change creates a verified snapshot in `~/.chrome-ai-patcher/backups/`.

---

## Power Users & CLI (`uvx`)

Run directly from GitHub without cloning:

```bash
# Open the desktop GUI
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher gui

# Inspect Chrome channels, V2 seeds, and eligibility
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher doctor

# Preview changes without touching disk
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher patch --dry-run

# Apply patch + verify after restart
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher patch --verify

# Enable silent automatic re-patching at OS login
uvx --from git+https://github.com/dasmanka/chrome-ai-patcher chrome-ai-patcher autostart install
```

### Commands Reference

| Command | Description |
| --- | --- |
| `chrome-ai-patcher gui` | Open the friendly desktop app. |
| `chrome-ai-patcher doctor` | Inspect all Chrome channels (`Local State`, V2 seeds, crash streak, Glic flags). Supports `--json`. |
| `chrome-ai-patcher patch` | Close Chrome gracefully, create SHA-256 backup, patch V2 seeds + `Local State`, and restart Chrome. |
| `chrome-ai-patcher patch --dry-run` | Preview every planned change without closing Chrome or modifying files. |
| `chrome-ai-patcher patch --auto` | Silent background mode: patches only if needed and skips cleanly if Chrome is running. |
| `chrome-ai-patcher patch --profile-prefs --launch-args` | Also patch per-profile Glic preferences and relaunch Chrome with US country override flags. |
| `chrome-ai-patcher autostart install\|status\|remove` | Enable, inspect, or remove silent automatic patching at OS login. |
| `chrome-ai-patcher shortcut` | Create a **Google Chrome (AI Mode)** Desktop shortcut with US override flags. |
| `chrome-ai-patcher backups` | List all timestamped backup snapshots in `~/.chrome-ai-patcher/backups/`. |
| `chrome-ai-patcher restore [SNAPSHOT_ID]` | Verify SHA-256 checksums and atomically restore the latest (or specified) backup. |

---

## Notes & Troubleshooting

- **Windows SmartScreen warning on the standalone `.exe`**: Because the community `.exe` is unsigned, Windows Defender SmartScreen may show *"Windows protected your PC"*. Click **More info → Run anyway**, or inspect/run the open-source Python code directly via `uvx`.
- **Session country on a non-US IP**: Chrome keeps `permanent_country_code = "us"` and `is_glic_eligible = true`, but on live variation fetches may update `session_country_code` to match your IP. Use the **Desktop AI Shortcut** (or `--launch-args`) or connect via a US VPN if Gemini still checks session country on your account.
- **Account / language requirements**: Google account eligibility, enterprise policies, or Chrome UI language (English US recommended) can also affect Gemini availability independently of local files.
- **Not affiliated with Google**: Use at your own risk; verified SHA-256 backups are created before every change.

## Development & Tests

```bash
git clone https://github.com/dasmanka/chrome-ai-patcher.git
cd chrome-ai-patcher
uv sync --extra dev
uv run pytest -v
```

## Acknowledgments

Inspired by [lcandy2/enable-chrome-ai](https://github.com/lcandy2/enable-chrome-ai), [Issue #33](https://github.com/lcandy2/enable-chrome-ai/issues/33) (Chrome 155+ V2 seed root cause & workaround), and [PR #28](https://github.com/lcandy2/enable-chrome-ai/pull/28) (safe-seed keys, profile preferences, and launch flags).

## License

[MIT](LICENSE)
