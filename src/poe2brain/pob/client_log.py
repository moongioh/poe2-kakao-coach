# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Modified by poe2-kakao-coach (independent Korean / Kakao Games fork).
"""Find Client.txt / KakaoClient.txt and extract only observed session facts from its text."""

from __future__ import annotations

import os
import re
import sys
from collections import deque
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from poe2brain.config import get_windows_documents_dir

_RECORD = re.compile(
    r"^(\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})\s+"
    r"(?:\d+\s+[0-9a-fA-F]+\s+)?\[([^\]]+)\]\s*:?\s*(.*)$"
)
_ZONE = re.compile(r"You have entered (.+?)\.?")
# PoE2 logs no "You have entered"; each zone change sets the scene source instead.
_SCENE = re.compile(r"\[SCENE\] Set Source \[(.+)\]")
# Loading transitions and client startup set these placeholders between real zones.
_SCENE_PLACEHOLDER = re.compile(r"\((?:null|unknown)\)|Act \d+")
_CLIENT_STARTUP = "[SCENE] Set Source [(unknown)]"
# Internal area ids are the same in every client language.
_AREA = re.compile(r'Generating level (\d+) area "([^"]+)"(?: with seed (\d+))?')
_SAFE_AREA = re.compile(r"_town$|hideout", re.IGNORECASE)
_KO_DEATH = r"(?:사망했습니다|처치되었습니다|자살했습니다)[.!]?"
_DEATH = re.compile(
    r"You (?:(?:have )?died|(?:have been|were) (?:slain|killed)(?: by .+)?)[.!]?"
    rf"|당신[이은] {_KO_DEATH}"
)
# Byte prefilters for callers that scan raw lines before decoding them.
ZONE_MARKERS = (b"You have entered ", b"[SCENE] Set Source [")


def _zone(message: str) -> str | None:
    if entered := _ZONE.fullmatch(message):
        return entered[1]
    if (scene := _SCENE.fullmatch(message)) and not _SCENE_PLACEHOLDER.fullmatch(scene[1]):
        return scene[1]
    return None


def _records(lines: Iterable[str]) -> Iterator[tuple[datetime, str | None]]:
    for line in lines:
        record = _RECORD.fullmatch(line.strip())
        if not record:
            continue
        try:
            timestamp = datetime.fromisoformat(record[1].replace("/", "-"))
        except ValueError:
            continue
        # The client writes area generation, and nothing else read here, at DEBUG level.
        system = record[2].startswith("INFO Client") or (
            record[2].startswith("DEBUG Client") and _AREA.fullmatch(record[3])
        )
        yield timestamp, record[3] if system else None


def zone_entries(lines: Iterable[str]) -> Iterator[tuple[datetime, str]]:
    """Yield timestamped system zone entries without retaining chat or other log data."""
    for timestamp, message in _records(lines):
        if message and (zone := _zone(message)):
            yield timestamp, zone


def _own_death_pattern(name: str) -> re.Pattern[str]:
    own = re.escape(name)
    return re.compile(rf"{own} has been slain\.|{own} ?(?:이\(가\)|이|가) {_KO_DEATH}")


def _own_level_pattern(name: str) -> re.Pattern[str]:
    # Chat reads "<sender>: <text>", so a colon before the level means a player typed the line.
    own = re.escape(name)
    return re.compile(
        rf"{own} \([^():]*\) is now level (\d+)[.!]?"
        rf"|{own}(?:[ (][^:]*)?의 레벨이 (\d+)(?:이\(가\)|이가|이|가) 되었습니다[.!]?"
    )


class _MapRuns:
    """Dwell time per area instance, with towns and hideouts left out.

    Returning to the same ``(area_id, seed)`` continues its run. Without a seed the instance is
    unknown, so only a return to the latest run counts as the same one.
    """

    def __init__(self) -> None:
        self.runs: list[dict[str, Any]] = []
        self._seeded: dict[tuple[str, int], dict[str, Any]] = {}
        self._current: tuple[dict[str, Any], datetime] | None = None

    def leave(self, timestamp: datetime) -> None:
        if self._current is None:
            return
        run, entered = self._current
        run["ended_at"] = timestamp.isoformat()
        run["dwell_seconds"] += max(0, int((timestamp - entered).total_seconds()))
        self._current = None

    def enter(self, timestamp: datetime, area: re.Match[str]) -> None:
        self.leave(timestamp)
        area_id = area[2]
        if _SAFE_AREA.search(area_id):
            return
        seed = int(area[3]) if area[3] else None
        run = self._seeded.get((area_id, seed)) if seed is not None else None
        if seed is None and self.runs:
            latest = self.runs[-1]
            run = latest if (latest["area_id"], latest["seed"]) == (area_id, None) else None
        if run is None:
            run = {
                "area_id": area_id,
                "area_level": int(area[1]),
                "seed": seed,
                "started_at": timestamp.isoformat(),
                "ended_at": timestamp.isoformat(),
                "dwell_seconds": 0,
                "entries": 0,
            }
            self.runs.append(run)
            if seed is not None:
                self._seeded[area_id, seed] = run
        run["entries"] += 1
        self._current = (run, timestamp)


def parse_client_log(text: str, character_name: str | None = None) -> dict[str, Any]:
    """Use the observed time span. Only whole system messages can change zone or death state.

    PoE2 1.0 logs the player's own death as ``<name> has been slain.``, the same line a party
    member's death produces, so named deaths and level-ups only count for an explicit
    ``character_name``. The Korean client's lines follow the same rule.

    ``map_runs`` measures time spent in each area, not map completion, which the log never states.
    """
    name = (character_name or "").strip()
    own_death = _own_death_pattern(name) if name else None
    own_level = _own_level_pattern(name) if name else None
    start = end = None
    zones: deque[str] = deque(maxlen=10)
    deaths = []
    level_ups = []
    maps = _MapRuns()
    for timestamp, message in _records(text.splitlines()):
        start = start or timestamp
        previous, end = end, timestamp
        if not message:
            continue
        if zone := _zone(message):
            zones.append(zone)
        elif area := _AREA.fullmatch(message):
            maps.enter(timestamp, area)
        elif message == _CLIENT_STARTUP:
            # The previous client closed some time after its last line; do not count the gap.
            maps.leave(previous or timestamp)
        elif _DEATH.fullmatch(message) or (own_death and own_death.fullmatch(message)):
            deaths.append(
                {
                    "timestamp": timestamp.isoformat(),
                    "zone": zones[-1] if zones else None,
                    "damage_type": None,
                    "amount": None,
                    "killer": None,
                }
            )
        elif own_level and (level := own_level.fullmatch(message)):
            level_ups.append(
                {
                    "timestamp": timestamp.isoformat(),
                    "zone": zones[-1] if zones else None,
                    "level": int(level[1] or level[2]),
                }
            )
    if end:
        maps.leave(end)
    return {
        "session_start": start.isoformat() if start else None,
        "session_end": end.isoformat() if end else None,
        "observed_duration_seconds": int((end - start).total_seconds()) if start and end else None,
        "recent_zones": list(zones),
        "death_count": len(deaths),
        "deaths": deaths,
        "level_ups": level_ups,
        "map_runs": maps.runs,
    }


def _daum_registry_install_dirs() -> list[Path]:
    """Read install folders from the Daum Games key, whose value names are undocumented."""
    if sys.platform != "win32":
        return []
    import winreg

    values: list[str] = []
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\DaumGames\POE2") as key:
            while True:
                _, value, _ = winreg.EnumValue(key, len(values))
                values.append(value if isinstance(value, str) else "")
    except OSError:
        pass  # Missing key, or no more values.
    dirs = []
    for value in values:
        path = Path(os.path.expandvars(value.strip().strip('"')))
        if path.is_absolute():
            dirs.append(path.parent if path.suffix.lower() == ".exe" else path)
    return dirs


def _windows_drives() -> list[Path]:
    return [Path(drive) for drive in os.listdrives()] if sys.platform == "win32" else []


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:  # For example a locked or disconnected drive.
        return False


def discover_client_log_paths(
    *,
    home_dir: Path | None = None,
    platform_override: str | None = None,
) -> list[Path]:
    """Return existing PoE2 client logs, Kakao Games installs first. Nothing is opened or written.

    ``home_dir`` replaces the user folder, including the Documents folder Windows has registered.
    """
    plat = (platform_override or sys.platform).lower()
    home = home_dir or Path.home()
    steam_game = Path("steamapps", "common", "Path of Exile 2", "logs", "Client.txt")
    candidates: list[Path] = []
    if plat.startswith("win"):
        drives = _windows_drives()
        kakao_dirs = [
            *_daum_registry_install_dirs(),
            *(drive / "kakaogames" / "path of exile2" for drive in drives),
            *(drive / "Daum Games" / "Path of Exile2" for drive in drives),
        ]
        for install in kakao_dirs:
            candidates += [install / "logs" / "KakaoClient.txt", install / "logs" / "Client.txt"]
        for drive in drives:
            programs = drive / "Program Files (x86)"
            candidates += [
                programs / "Steam" / steam_game,
                drive / "SteamLibrary" / steam_game,
                programs / "Grinding Gear Games" / "Path of Exile 2" / "logs" / "Client.txt",
            ]
        documents = get_windows_documents_dir() if home_dir is None else None
        candidates.append(
            (documents or home / "Documents") / "My Games" / "Path of Exile 2" / "Client.txt"
        )
    elif not plat.startswith("darwin") and plat != "macos":
        candidates.append(home / ".local" / "share" / "Steam" / steam_game)
    return [path for path in dict.fromkeys(candidates) if _is_file(path)]
