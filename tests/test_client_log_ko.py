# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Modified by poe2-kakao-coach (independent Korean / Kakao Games fork).
"""Korean client log lines, area dwell time and log file discovery.

Korean lines follow the wording collected from community parsers, not a live Kakao client log.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from poe2brain.pob import client_log
from poe2brain.pob.client_log import discover_client_log_paths, parse_client_log, zone_entries


def _info(clock: str, message: str) -> str:
    return f"2026/12/29 {clock} 95240953 3ef23181 [INFO Client 28680] {message}"


def _area(clock: str, area_id: str, seed: int | None, level: int = 79) -> str:
    suffix = "" if seed is None else f" with seed {seed}"
    return (
        f"2026/12/29 {clock} 95240953 2caa1679 [DEBUG Client 28680] "
        f'Generating level {level} area "{area_id}"{suffix}'
    )


@pytest.mark.parametrize("name", ["한국마녀", "ExampleWitch", "Dot.Name"])
@pytest.mark.parametrize(
    "line",
    [
        "{}이(가) 사망했습니다.",
        "{} 이(가) 사망했습니다.",
        "{}이(가) 처치되었습니다!",
        "{}이(가) 자살했습니다",
        "{}이 사망했습니다.",
        "{}가 사망했습니다.",
    ],
)
def test_korean_death_counts_only_for_the_given_character(name: str, line: str) -> None:
    text = "\n".join(
        [
            _info("10:00:00", "[SCENE] Set Source [수렁]"),
            _info("10:00:05", ": " + line.format(name)),
        ]
    )
    mine = parse_client_log(text, character_name=name)
    assert mine["death_count"] == 1
    assert mine["deaths"][0]["timestamp"] == "2026-12-29T10:00:05"
    assert mine["deaths"][0]["zone"] == "수렁"
    # Without a name the line could be a party member's, and names must match whole and literally.
    for other in (None, "다른사람", name[1:], name + "2", ".*"):
        assert parse_client_log(text, character_name=other)["death_count"] == 0


def test_korean_self_death_needs_no_character_name() -> None:
    assert parse_client_log(_info("10:00:00", ": 당신이 사망했습니다."))["death_count"] == 1
    # The particle pair marks a substituted name, so this is a character called 당신.
    assert parse_client_log(_info("10:00:00", ": 당신이(가) 사망했습니다."))["death_count"] == 0


@pytest.mark.parametrize(
    "line",
    [
        "ExampleWitch (Witch) is now level 42",
        "ExampleWitch (마녀)의 레벨이 42이(가) 되었습니다.",
        "ExampleWitch의 레벨이 42이(가) 되었습니다",
        "ExampleWitch(마녀)의 레벨이 42이 되었습니다.",
        "ExampleWitch의 레벨이 42가 되었습니다.",
        "ExampleWitch의 레벨이 42이가 되었습니다.",
    ],
)
def test_level_ups_count_only_for_the_given_character(line: str) -> None:
    text = _info("10:00:00", ": " + line)
    assert parse_client_log(text, character_name="ExampleWitch")["level_ups"] == [
        {"timestamp": "2026-12-29T10:00:00", "zone": None, "level": 42}
    ]
    for other in (None, "Example", "Witch", "ExampleWitch2"):
        assert parse_client_log(text, character_name=other)["level_ups"] == []


@pytest.mark.parametrize("sender", ["#Pal: ", "@From Pal: ", "%Pal: ", "Pal: ", "ExampleWitch: "])
def test_chat_cannot_spoof_system_lines(sender: str) -> None:
    spoofs = [
        "ExampleWitch이(가) 사망했습니다.",
        "당신이 사망했습니다.",
        "ExampleWitch의 레벨이 99이(가) 되었습니다.",
        "ExampleWitch (Witch) is now level 99",
        'Generating level 79 area "MapSpoof" with seed 1',
        "[SCENE] Set Source [Spoof]",
    ]
    lines = [_info("10:00:00", sender + spoof) for spoof in spoofs]
    # Other log channels are not system messages either, apart from DEBUG area generation.
    lines += [
        line.replace("[INFO Client 28680]", channel).replace(sender, "")
        for line in lines
        for channel in ("[CHAT]", "[DEBUG Client 28680]")
        if not (channel.startswith("[DEBUG") and "Generating" in line)
    ]
    # Chat text may name the player right after the sender mark, before its own colon.
    lines.append(_info("10:00:01", "ExampleWitch (Pal): 의 레벨이 99이(가) 되었습니다."))
    summary = parse_client_log("\n".join(lines), character_name="ExampleWitch")
    assert summary["deaths"] == summary["level_ups"] == summary["map_runs"] == []
    assert summary["recent_zones"] == []


def test_map_runs_group_portal_returns_and_skip_safe_areas() -> None:
    text = "\n".join(
        [
            _area("10:00:00", "HideoutFelled", 1, 65),
            _area("10:01:00", "MapSwampTower", 111),
            _info("10:01:02", "[SCENE] Set Source [수렁 탑]"),
            _area("10:05:00", "HideoutFelled", 1, 65),
            _area("10:06:00", "MapSwampTower", 111),
            _area("10:08:30", "G_Endgame_Town", 1, 65),
            _area("10:10:00", "MapSwampTower", 222, 80),
            _info("10:10:45", ": 로그 끝"),
        ]
    )
    summary = parse_client_log(text)
    assert summary["map_runs"] == [
        {
            "area_id": "MapSwampTower",
            "area_level": 79,
            "seed": 111,
            "started_at": "2026-12-29T10:01:00",
            "ended_at": "2026-12-29T10:08:30",
            "dwell_seconds": 4 * 60 + 150,
            "entries": 2,
        },
        {
            "area_id": "MapSwampTower",
            "area_level": 80,
            "seed": 222,
            "started_at": "2026-12-29T10:10:00",
            "ended_at": "2026-12-29T10:10:45",
            "dwell_seconds": 45,
            "entries": 1,
        },
    ]
    # Area ids are internal, so they never appear as zone names.
    assert summary["recent_zones"] == ["수렁 탑"]
    assert [zone for _, zone in zone_entries(text.splitlines())] == ["수렁 탑"]


def test_seedless_areas_merge_only_with_the_latest_run() -> None:
    text = "\n".join(
        [
            _area("10:00:00", "MapA", None),
            _area("10:01:00", "HideoutFelled", None),
            _area("10:02:00", "MapA", None),
            _area("10:03:00", "MapB", None),
            _area("10:04:00", "MapA", None),
            _info("10:05:00", ": 끝"),
        ]
    )
    runs = parse_client_log(text)["map_runs"]
    assert [(r["area_id"], r["dwell_seconds"], r["entries"]) for r in runs] == [
        ("MapA", 120, 2),
        ("MapB", 60, 1),
        ("MapA", 60, 1),
    ]


def test_client_restart_does_not_count_the_offline_gap() -> None:
    text = "\n".join(
        [
            _area("10:00:00", "MapA", 5),
            _info("10:03:00", ": 마지막 줄"),
            _info("18:00:00", "[SCENE] Set Source [(unknown)]"),
            _info("18:01:00", ": 접속"),
        ]
    )
    (run,) = parse_client_log(text)["map_runs"]
    assert run["dwell_seconds"] == 180
    assert run["ended_at"] == "2026-12-29T10:03:00"


def test_empty_log_has_the_additive_fields() -> None:
    summary = parse_client_log("", character_name="ExampleWitch")
    assert summary["level_ups"] == summary["map_runs"] == []
    assert summary["session_start"] is None


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


class _FakeKey:
    def __init__(self, values: list[tuple[str, Any]]) -> None:
        self.values = values

    def __enter__(self) -> _FakeKey:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _fake_winreg(keys: dict[str, list[tuple[str, Any]]]) -> SimpleNamespace:
    def open_key(hive: str, subkey: str) -> _FakeKey:
        assert hive == "HKCU"
        if subkey not in keys:
            raise FileNotFoundError(subkey)
        return _FakeKey(keys[subkey])

    def enum_value(key: _FakeKey, index: int) -> tuple[str, Any, int]:
        if index >= len(key.values):
            raise OSError("No more data is available")
        return (*key.values[index], 1)

    def query_value(key: _FakeKey, name: str) -> tuple[Any, int]:
        values = dict(key.values)
        if name not in values:
            raise FileNotFoundError(name)
        return values[name], 1

    return SimpleNamespace(
        HKEY_CURRENT_USER="HKCU", OpenKey=open_key, EnumValue=enum_value, QueryValueEx=query_value
    )


SHELL_FOLDERS = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"


def test_discover_client_logs_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    c, d, home = tmp_path / "c", tmp_path / "d", tmp_path / "home"
    custom, moved = tmp_path / "custom poe2", tmp_path / "OneDrive" / "문서"
    registry = {
        r"Software\DaumGames\POE2": [
            ("Version", 7),
            ("Name", "relative"),
            ("Exe", f'"{custom / "PathOfExile_KG.exe"}"'),
        ],
        SHELL_FOLDERS: [("Personal", str(moved))],
    }
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", _fake_winreg(registry))
    monkeypatch.setattr(client_log, "_windows_drives", lambda: [c, d])
    assert discover_client_log_paths() == []

    programs = c / "Program Files (x86)"
    steam_game = Path("steamapps/common/Path of Exile 2/logs/Client.txt")
    expected = [
        _touch(custom / "logs" / "KakaoClient.txt"),
        _touch(d / "kakaogames" / "path of exile2" / "logs" / "KakaoClient.txt"),
        _touch(c / "Daum Games" / "Path of Exile2" / "logs" / "KakaoClient.txt"),
        _touch(c / "Daum Games" / "Path of Exile2" / "logs" / "Client.txt"),
        _touch(programs / "Steam" / steam_game),
        _touch(programs / "Grinding Gear Games" / "Path of Exile 2" / "logs" / "Client.txt"),
        _touch(d / "SteamLibrary" / steam_game),
        _touch(moved / "My Games" / "Path of Exile 2" / "Client.txt"),
    ]
    assert discover_client_log_paths() == expected

    # An explicit home folder replaces the registered Documents folder.
    in_home = _touch(home / "Documents" / "My Games" / "Path of Exile 2" / "Client.txt")
    assert discover_client_log_paths(home_dir=home) == [*expected[:-1], in_home]

    # A missing Daum Games key leaves the well-known folders.
    del registry[r"Software\DaumGames\POE2"]
    assert discover_client_log_paths() == expected[1:]


def test_discover_client_logs_off_windows(tmp_path: Path) -> None:
    assert discover_client_log_paths(home_dir=tmp_path, platform_override="linux") == []
    log = _touch(tmp_path / ".local/share/Steam/steamapps/common/Path of Exile 2/logs/Client.txt")
    assert discover_client_log_paths(home_dir=tmp_path, platform_override="linux") == [log]
    assert discover_client_log_paths(home_dir=tmp_path, platform_override="darwin") == []
