# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Modified by poe2-kakao-coach (independent Korean / Kakao Games fork).
"""The default filter folder follows the Documents folder registered with Windows."""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

# Bound at import time, before conftest redirects the module attributes for each test.
from poe2brain.filters.preview import detect_poe2_filter_dir, resolve_filter_install_dir

GAME_DIR = Path("My Games") / "Path of Exile 2"


def _use_registry(monkeypatch: pytest.MonkeyPatch, documents: str | OSError) -> None:
    def query(key: str, name: str) -> tuple[str, int]:
        assert key.endswith(r"Explorer\User Shell Folders") and name == "Personal"
        if isinstance(documents, OSError):
            raise documents
        return documents, 2

    fake = SimpleNamespace(
        HKEY_CURRENT_USER="HKCU",
        OpenKey=lambda hive, subkey: nullcontext(subkey),
        QueryValueEx=query,
    )
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake)


def test_moved_documents_folder_is_used(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    moved = tmp_path / "OneDrive" / "문서"
    _use_registry(monkeypatch, str(moved))
    assert detect_poe2_filter_dir() == moved / GAME_DIR
    # An explicit home folder, another platform and an explicit target keep their own paths.
    home = tmp_path / "home"
    assert detect_poe2_filter_dir(home_dir=home) == home / "Documents" / GAME_DIR
    assert "Application Support" in str(detect_poe2_filter_dir(platform_override="darwin"))
    assert "compatdata" in str(detect_poe2_filter_dir(platform_override="linux"))
    assert resolve_filter_install_dir(home) == home.resolve()


def test_registry_variables_are_expanded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POE2_TEST_PROFILE", str(tmp_path))
    # os.path.expandvars reads $NAME on every platform, and %NAME% on Windows.
    _use_registry(monkeypatch, "$POE2_TEST_PROFILE/Documents")
    assert detect_poe2_filter_dir() == tmp_path / "Documents" / GAME_DIR


@pytest.mark.parametrize(
    "documents", [FileNotFoundError(), PermissionError(), "", "%POE2_UNSET%/Documents"]
)
def test_unusable_registry_value_falls_back_to_home(
    documents: str | OSError, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_registry(monkeypatch, documents)
    assert detect_poe2_filter_dir() == Path.home() / "Documents" / GAME_DIR
