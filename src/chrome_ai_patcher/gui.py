"""Friendly desktop GUI for chrome-ai-patcher (zero extra runtime dependencies)."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, scrolledtext

from chrome_ai_patcher import __version__
from chrome_ai_patcher.autostart import (
    get_autostart_status,
    install_autostart,
    needs_patch,
    read_last_auto_log,
    remove_autostart,
)
from chrome_ai_patcher.backup import DEFAULT_BACKUP_ROOT, create_backup, list_backups, restore_backup
from chrome_ai_patcher.chrome_paths import (
    discover_installations,
    find_running_chrome,
    restart_chrome,
    shutdown_chrome_gracefully,
)
from chrome_ai_patcher.patcher import (
    diagnose_installation,
    patch_local_state,
    patch_profile_preferences,
    patch_v2_seeds,
    recommended_launch_args,
)
from chrome_ai_patcher.shortcuts import create_chrome_ai_shortcut

BG = "#0F172A"
CARD = "#1E293B"
BORDER = "#334155"
TEXT = "#F8FAFC"
MUTED = "#94A3B8"
PRIMARY = "#2563EB"
PRIMARY_HOVER = "#3B82F6"
SECONDARY = "#334155"
SECONDARY_HOVER = "#475569"
SUCCESS = "#10B981"
WARNING = "#F59E0B"
ERROR = "#EF4444"


def _ui_font() -> str:
    if sys.platform.startswith("win32"):
        return "Segoe UI"
    if sys.platform.startswith("darwin"):
        return "Helvetica Neue"
    return "DejaVu Sans"


def _enable_hidpi() -> None:
    if sys.platform.startswith("win32"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def _open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win32"):
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys.platform.startswith("darwin"):
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def _make_button(
    parent: tk.Widget,
    text: str,
    command,
    *,
    bg: str = SECONDARY,
    hover: str = SECONDARY_HOVER,
    fg: str = TEXT,
    font_size: int = 10,
    bold: bool = False,
    pady: int = 9,
) -> tk.Button:
    weight = "bold" if bold else "normal"
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground=fg,
        disabledforeground="#64748B",
        relief=tk.FLAT,
        bd=0,
        cursor="hand2",
        font=(_ui_font(), font_size, weight),
        padx=14,
        pady=pady,
    )
    btn.bind("<Enter>", lambda _e: btn.configure(bg=hover) if btn["state"] == tk.NORMAL else None)
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg) if btn["state"] == tk.NORMAL else None)
    return btn


class ChromeAIPatcherApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.font = _ui_font()
        self.root.title(f"Chrome AI Patcher v{__version__}")
        self.root.configure(bg=BG)
        self.root.minsize(540, 560)
        self.root.geometry("580x620")
        self._busy = False
        self._advanced_open = False

        self.var_autostart = tk.BooleanVar(value=False)
        self.var_country = tk.StringVar(value="us")
        self.var_profile_prefs = tk.BooleanVar(value=False)
        self.var_launch_args = tk.BooleanVar(value=True)

        self._build_ui()
        self.refresh_status()

    def _build_ui(self) -> None:
        wrap = tk.Frame(self.root, bg=BG, padx=24, pady=20)
        wrap.pack(fill=tk.BOTH, expand=True)

        # Header
        hdr = tk.Frame(wrap, bg=BG)
        hdr.pack(fill=tk.X, pady=(0, 14))
        tk.Label(
            hdr, text="Chrome AI Patcher", bg=BG, fg=TEXT, font=(self.font, 18, "bold")
        ).pack(side=tk.LEFT)
        tk.Label(
            hdr,
            text=f" v{__version__} ",
            bg=CARD,
            fg=MUTED,
            font=(self.font, 9, "bold"),
            padx=6,
            pady=2,
        ).pack(side=tk.LEFT, padx=(10, 0), pady=(4, 0))
        tk.Label(
            wrap,
            text="Enable Gemini in Chrome safely without losing tabs, bookmarks, or data.",
            bg=BG,
            fg=MUTED,
            font=(self.font, 10),
            anchor="w",
        ).pack(fill=tk.X, pady=(0, 16))

        # Status Card
        card = tk.Frame(wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=18, pady=16)
        card.pack(fill=tk.X, pady=(0, 14))
        self.lbl_badge = tk.Label(
            card, text="Checking Chrome...", bg=CARD, fg=TEXT, font=(self.font, 13, "bold"), anchor="w"
        )
        self.lbl_badge.pack(fill=tk.X)
        self.lbl_summary = tk.Label(
            card, text="", bg=CARD, fg=MUTED, font=(self.font, 9), anchor="w", justify=tk.LEFT, wraplength=490
        )
        self.lbl_summary.pack(fill=tk.X, pady=(6, 0))

        # Primary CTA
        self.btn_patch = _make_button(
            wrap,
            "Enable Chrome AI Now",
            self._on_patch,
            bg=PRIMARY,
            hover=PRIMARY_HOVER,
            font_size=12,
            bold=True,
            pady=13,
        )
        self.btn_patch.pack(fill=tk.X, pady=(0, 6))
        self.lbl_progress = tk.Label(
            wrap, text="Creates an automatic backup first. Chrome will restart briefly.", bg=BG, fg=MUTED, font=(self.font, 9)
        )
        self.lbl_progress.pack(fill=tk.X, pady=(0, 14))

        # Auto-patch on Startup Card
        auto_card = tk.Frame(wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=12)
        auto_card.pack(fill=tk.X, pady=(0, 14))
        self.chk_autostart = tk.Checkbutton(
            auto_card,
            text="Auto-patch automatically when I log in",
            variable=self.var_autostart,
            command=self._on_toggle_autostart,
            bg=CARD,
            fg=TEXT,
            activebackground=CARD,
            activeforeground=TEXT,
            selectcolor=BG,
            font=(self.font, 10, "bold"),
            cursor="hand2",
            anchor="w",
        )
        self.chk_autostart.pack(fill=tk.X)
        self.lbl_auto_info = tk.Label(
            auto_card,
            text="Silently re-applies the fix after Chrome updates. Never interrupts open Chrome windows.",
            bg=CARD,
            fg=MUTED,
            font=(self.font, 9),
            anchor="w",
            justify=tk.LEFT,
            wraplength=490,
        )
        self.lbl_auto_info.pack(fill=tk.X, padx=(22, 0), pady=(2, 0))

        # Quick Comfort Actions Row
        row = tk.Frame(wrap, bg=BG)
        row.pack(fill=tk.X, pady=(0, 12))
        self.btn_shortcut = _make_button(row, "Desktop AI Shortcut", self._on_shortcut)
        self.btn_shortcut.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 6))
        self.btn_restore = _make_button(row, "Restore Backup", self._on_restore)
        self.btn_restore.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=6)
        self.btn_refresh = _make_button(row, "Refresh", self.refresh_status)
        self.btn_refresh.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(6, 0))

        # Collapsible Advanced Section
        self.btn_adv = _make_button(
            wrap, "Show Advanced Options & Technical Details", self._toggle_advanced, bg=BG, hover=CARD, fg=MUTED, font_size=9, pady=5
        )
        self.btn_adv.pack(fill=tk.X)
        self.adv_frame = tk.Frame(wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=12)
        self._build_advanced(self.adv_frame)


    def _build_advanced(self, frame: tk.Frame) -> None:
        opts = tk.Frame(frame, bg=CARD)
        opts.pack(fill=tk.X, pady=(0, 8))
        tk.Label(opts, text="Country:", bg=CARD, fg=TEXT, font=(self.font, 9)).pack(side=tk.LEFT)
        tk.Entry(
            opts, textvariable=self.var_country, width=5, bg=BG, fg=TEXT, insertbackground=TEXT, relief=tk.FLAT, font=(self.font, 9)
        ).pack(side=tk.LEFT, padx=(6, 14))
        for label, var in (
            ("Restart with US override flags", self.var_launch_args),
            ("Patch profile prefs", self.var_profile_prefs),
        ):
            tk.Checkbutton(
                opts, text=label, variable=var, bg=CARD, fg=TEXT, activebackground=CARD,
                activeforeground=TEXT, selectcolor=BG, font=(self.font, 9), cursor="hand2"
            ).pack(side=tk.LEFT, padx=(0, 10))

        _make_button(
            frame, "Open Backups Folder", lambda: _open_folder(DEFAULT_BACKUP_ROOT), font_size=9, pady=5
        ).pack(anchor="w", pady=(0, 8))
        self.txt_details = scrolledtext.ScrolledText(
            frame, height=8, bg=BG, fg=MUTED, relief=tk.FLAT, font=("Consolas", 8), state=tk.DISABLED
        )
        self.txt_details.pack(fill=tk.BOTH, expand=True)

    def _toggle_advanced(self) -> None:
        self._advanced_open = not self._advanced_open
        if self._advanced_open:
            self.adv_frame.pack(fill=tk.BOTH, expand=True, pady=(6, 0))
            self.btn_adv.configure(text="Hide Advanced Options & Technical Details")
            self.root.geometry("580x780")
        else:
            self.adv_frame.pack_forget()
            self.btn_adv.configure(text="Show Advanced Options & Technical Details")
            self.root.geometry("580x620")

    def _set_busy(self, busy: bool, msg: str | None = None) -> None:
        self._busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        for btn in (self.btn_patch, self.btn_shortcut, self.btn_restore, self.btn_refresh):
            btn.configure(state=state)
        self.chk_autostart.configure(state=state)
        if msg is not None:
            self.lbl_progress.configure(text=msg)

    def refresh_status(self) -> None:
        if self._busy:
            return
        self.lbl_badge.configure(text="Checking Chrome...", fg=MUTED)
        threading.Thread(target=self._refresh_worker, daemon=True).start()

    def _refresh_worker(self) -> None:
        country = (self.var_country.get().strip().lower() or "us")
        installs = discover_installations()
        diags = [diagnose_installation(i, target_country=country) for i in installs]
        running = len(find_running_chrome())
        auto_st = get_autostart_status()
        last_log = read_last_auto_log()
        backups = list_backups(DEFAULT_BACKUP_ROOT)
        self.root.after(0, lambda: self._apply_status(diags, running, auto_st.enabled, last_log, len(backups), country))

    def _apply_status(self, diags, running: int, auto_enabled: bool, last_log: str | None, backup_count: int, country: str) -> None:
        self.var_autostart.set(auto_enabled)
        auto_hint = "Enabled — checks silently on login." if auto_enabled else "Disabled — enable to stay patched automatically after Chrome updates."
        if last_log:
            auto_hint += f"\nLast check: {last_log}"
        self.lbl_auto_info.configure(text=auto_hint)

        if not diags:
            self.lbl_badge.configure(text="Chrome Not Found", fg=ERROR)
            self.lbl_summary.configure(text="Install Google Chrome and open it once, then click Refresh.")
            return

        need_list = [d for d in diags if needs_patch(d, target_country=country)]
        ch_desc = ", ".join(f"Chrome {d.channel.capitalize()} {d.version or ''}".strip() for d in diags)
        if not need_list:
            self.lbl_badge.configure(text="Chrome AI is Ready", fg=SUCCESS)
            self.lbl_summary.configure(text=f"{ch_desc}\nAll detected channels are configured for '{country.upper()}'. Backups saved: {backup_count}.")
        else:
            names = ", ".join(d.channel.capitalize() for d in need_list)
            self.lbl_badge.configure(text="Patch Needed", fg=WARNING)
            self.lbl_summary.configure(text=f"{ch_desc}\n{names} needs a quick update to unlock Gemini in Chrome. Backups saved: {backup_count}.")

        lines = [f"Running Chrome processes: {running}"]
        for d in diags:
            lines.append(f"\n[{d.channel.upper()}] Chrome {d.version} ({d.user_data_dir})")
            lines.append(f"  Local State: country={d.variations_country!r}, permanent={d.permanent_country!r}")
            lines.append(f"  Glic flags: {d.glic_flags}")
            for sn, meta in d.v2_seeds.items():
                if meta.get("present"):
                    lines.append(f"  {sn}: session={meta.get('session_country_code')!r}, permanent={meta.get('permanent_country_code')!r}")
            for w in d.warnings:
                lines.append(f"  ! {w}")
        self.txt_details.configure(state=tk.NORMAL)
        self.txt_details.delete("1.0", tk.END)
        self.txt_details.insert(tk.END, "\n".join(lines))
        self.txt_details.configure(state=tk.DISABLED)


    def _on_patch(self) -> None:
        country = self.var_country.get().strip().lower()
        if len(country) != 2 or not country.isascii() or not country.isalpha():
            messagebox.showerror("Invalid Country", "Country code must be a 2-letter ISO code (for example: us).")
            return
        self._set_busy(True, "Closing Chrome safely...")
        threading.Thread(target=self._patch_worker, args=(country,), daemon=True).start()

    def _patch_worker(self, country: str) -> None:
        try:
            installs = discover_installations()
            if not installs:
                raise RuntimeError("No Chrome installation was found.")
            stopped = shutdown_chrome_gracefully()
            if find_running_chrome():
                raise RuntimeError("Chrome is still running. Please close Chrome manually and try again.")
            self.root.after(0, lambda: self.lbl_progress.configure(text="Saving automatic SHA-256 backup..."))
            include_prefs = self.var_profile_prefs.get()
            snap_dir, _ = create_backup(installs, include_profile_prefs=include_prefs)
            self.root.after(0, lambda: self.lbl_progress.configure(text="Updating Local State & V2 variation seeds..."))
            for inst in installs:
                patch_v2_seeds(inst, country=country)
                patch_local_state(inst, country=country)
                if include_prefs:
                    patch_profile_preferences(inst)
            if stopped:
                self.root.after(0, lambda: self.lbl_progress.configure(text="Restarting Chrome..."))
                args = recommended_launch_args(country) if self.var_launch_args.get() else []
                restart_chrome(stopped, extra_args=args)
            msg = f"Done! Backup saved ({snap_dir.name})."
            self.root.after(0, lambda: self._finish_action(msg, "Chrome AI Enabled", "Chrome has been updated successfully!\n\nIf Chrome was open, it has been restarted automatically."))
        except Exception as exc:
            err = str(exc)
            self.root.after(0, lambda: self._finish_action(f"Error: {err}", None, None, error=err))

    def _finish_action(self, status_msg: str, title: str | None, info: str | None, *, error: str | None = None) -> None:
        self._set_busy(False, status_msg)
        self.refresh_status()
        if error:
            messagebox.showerror("Operation Failed", error)
        elif title and info:
            messagebox.showinfo(title, info)

    def _on_toggle_autostart(self) -> None:
        country = self.var_country.get().strip().lower() or "us"
        try:
            if self.var_autostart.get():
                install_autostart(country=country, profile_prefs=self.var_profile_prefs.get())
                self.lbl_progress.configure(text="Auto-patch on startup enabled!")
            else:
                remove_autostart()
                self.lbl_progress.configure(text="Auto-patch on startup disabled.")
        except Exception as exc:
            messagebox.showerror("Autostart Error", str(exc))
        self.refresh_status()

    def _on_shortcut(self) -> None:
        country = self.var_country.get().strip().lower() or "us"
        try:
            path = create_chrome_ai_shortcut(channel="stable", country=country)
            self.lbl_progress.configure(text=f"Shortcut created: {path.name}")
            messagebox.showinfo("Shortcut Created", f"Desktop shortcut created:\n{path}\n\nDouble-click it anytime to open Chrome in AI Mode.")
        except Exception as exc:
            messagebox.showerror("Shortcut Error", str(exc))

    def _on_restore(self) -> None:
        snaps = list_backups(DEFAULT_BACKUP_ROOT)
        if not snaps:
            messagebox.showinfo("No Backups", "No backups have been saved yet.")
            return
        latest = snaps[0]["id"]
        if not messagebox.askyesno("Restore Original Settings?", f"Restore latest backup ({latest})?\n\nChrome will restart briefly."):
            return
        self._set_busy(True, "Restoring original settings...")
        threading.Thread(target=self._restore_worker, args=(latest,), daemon=True).start()

    def _restore_worker(self, snap_id: str) -> None:
        try:
            stopped = shutdown_chrome_gracefully()
            if find_running_chrome():
                raise RuntimeError("Close Chrome manually before restoring.")
            _, restored = restore_backup(snap_id)
            if stopped:
                restart_chrome(stopped)
            self.root.after(0, lambda: self._finish_action(f"Restored {len(restored)} file(s).", "Backup Restored", f"Restored {len(restored)} original file(s) from {snap_id}."))
        except Exception as exc:
            err = str(exc)
            self.root.after(0, lambda: self._finish_action(f"Restore failed: {err}", None, None, error=err))


def launch_gui() -> int:
    _enable_hidpi()
    root = tk.Tk()
    ChromeAIPatcherApp(root)
    root.mainloop()
    return 0
