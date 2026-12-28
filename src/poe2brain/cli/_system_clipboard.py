# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Modified by poe2-kakao-coach (independent Korean / Kakao Games fork).
"""Read the system clipboard for `--clipboard`, importing only the standard library."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

from poe2brain._subprocess import windows_no_window_kwargs

# Windows PowerShell writes the console code page (CP949 on Korean Windows) unless told not to.
_WINDOWS_SCRIPT = (
    "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false; Get-Clipboard -Raw"
)


def _clipboard_command() -> list[str]:
    if os.name == "nt":
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_SCRIPT]
    if sys.platform == "darwin":
        return ["pbpaste"]
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-paste"):
        return ["wl-paste", "--no-newline"]
    if shutil.which("xclip"):
        return ["xclip", "-selection", "clipboard", "-o"]
    if shutil.which("wl-paste"):
        return ["wl-paste", "--no-newline"]
    raise ValueError("Install xclip or wl-clipboard to use --clipboard on Linux.")


def clipboard_change_token() -> int | None:
    """Return a number that changes with the clipboard, or None where the OS has none."""
    if os.name != "nt":
        return None
    import ctypes

    # Zero means the window station is not accessible.
    return int(ctypes.windll.user32.GetClipboardSequenceNumber()) or None


def read_system_clipboard() -> str:
    """Return the clipboard text. Raise `ValueError` when it holds no text."""
    try:
        result = subprocess.run(
            _clipboard_command(),
            capture_output=True,
            timeout=15,
            check=True,
            stdin=subprocess.DEVNULL,
            **windows_no_window_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Could not read the system clipboard: {exc}") from exc
    text = result.stdout.decode("utf-8", errors="replace").lstrip("\ufeff").replace("\r\n", "\n")
    if not text.strip():
        raise ValueError("The clipboard has no text. Copy the item in game with Ctrl+C first.")
    return text
