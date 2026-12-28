# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Modified by poe2-kakao-coach (independent Korean / Kakao Games fork).
"""Build `data/ko_clipboard_pack.json.gz` from Exiled-Exchange-2 (MIT) and local gamedata.

The Korean client strings, stat templates and item names come from Kvan7/Exiled-Exchange-2
(`renderer/public/data/ko/`). English templates come from the bundled `data/ee2/` files, so
every translated modifier is a string the stat matcher already knows. The same inputs always
produce the same bytes.
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx

from poe2brain.config import BUNDLED_DATA_DIR, USER_AGENT, get_gamedata_db_path
from poe2brain.i18n.ko_clipboard import canonical_template
from poe2brain.trade.clipboard import ITEM_CLASS_TO_CATEGORY

EE2_REPO = "Kvan7/Exiled-Exchange-2"
EE2_KO_PATH = "renderer/public/data/ko"
EE2_FILES = ("client_strings.js", "stats.ndjson", "items.ndjson")
PACK_PATH = BUNDLED_DATA_DIR / "ko_clipboard_pack.json.gz"
LICENSE_PATH = BUNDLED_DATA_DIR / "ee2" / "LICENSE.Exiled-Exchange-2-ko"

# Client headers that `poe2brain.i18n.ko_clipboard` hardcodes. The sync fails if a client
# update renames one, because the parser would then stop recognizing the copied text.
EXPECTED_CLIENT_STRINGS = {
    "RARITY": "아이템 희귀도: ",
    "ITEM_CLASS": "아이템 종류: ",
    "ITEM_LEVEL": "아이템 레벨: ",
    "QUALITY": "퀄리티: ",
    "SOCKETS": "홈: ",
    "REQUIRES": "요구 사항: ",
    "REQUIREMENTS": "요구사항",
    "CRIT_CHANCE": "치명타 명중 확률: ",
    "ATTACK_SPEED": "초당 공격 횟수: ",
    "PREFIX_MODIFIER": "접두어 속성 부여",
    "SUFFIX_MODIFIER": "접미어 속성 부여",
    "IMPLICIT_MODIFIER": "고정 속성 부여",
    "UNIQUE_MODIFIER": "고유 속성 부여",
    "FRACTURED_MODIFIER": "분열된",
    "DESECRATED_MODIFIER": "훼손된",
    "CRAFTED_MODIFIER": "제작된",
    "UNSCALABLE_VALUE": " — 변경이 불가능한 값",
    "CORRUPTED": "타락",
    "DOUBLE_CORRUPTED": "두 번 타락",
    "FRACTURED_ITEM": "분열된 아이템",
    "SANCTIFIED": "축성",
    "MIRRORED": "복제",
}

# Spacing is ignored at lookup time, so each name is listed once.
ITEM_CLASSES = {
    "목걸이": "Amulets",
    "반지": "Rings",
    "허리띠": "Belts",
    "장신구": "Trinkets",
    "갑옷": "Body Armours",
    "몸통 방어구": "Body Armours",
    "투구": "Helmets",
    "장갑": "Gloves",
    "장화": "Boots",
    "신발": "Boots",
    "방패": "Shields",
    "거대 방패": "Tower Shields",
    "문양 방패": "Crest Shields",
    "타지": "Targes",
    "버클러": "Bucklers",
    "집중구": "Foci",
    "화살통": "Quivers",
    "활": "Bows",
    "석궁": "Crossbows",
    "마법봉": "Wands",
    "셉터": "Sceptres",
    "홀": "Sceptres",
    "지팡이": "Staves",
    "육척봉": "Quarterstaves",
    "전쟁지팡이": "Warstaves",
    "한손 검": "One Hand Swords",
    "양손 검": "Two Hand Swords",
    "한손 도끼": "One Hand Axes",
    "양손 도끼": "Two Hand Axes",
    "한손 철퇴": "One Hand Maces",
    "양손 철퇴": "Two Hand Maces",
    "클로": "Claws",
    "단검": "Daggers",
    "룬 단검": "Rune Daggers",
    "창": "Spears",
    "도리깨": "Flails",
    "부적": "Talismans",
    "덫": "Traps",
    "낚싯대": "Fishing Rods",
    "생명력 플라스크": "Life Flasks",
    "마나 플라스크": "Mana Flasks",
    "호신부": "Charms",
    "주얼": "Jewels",
    "심연 주얼": "Abyss Jewels",
    "경로석": "Waystones",
    "지도": "Maps",
    "서판": "Tablet",
    "선구자 서판": "Precursor Tablets",
    "지도 조각": "Map Fragments",
    "균열석": "Breachstones",
    "탐험 일지": "Expedition Logbooks",
    "시련 주화": "Trial Coins",
    "새겨진 결전": "Inscribed Ultimatum",
    "정점 열쇠": "Pinnacle Keys",
    "금고 열쇠": "Vault Keys",
    "유물": "Relics",
    "스킬 젬": "Skill Gems",
    "보조 젬": "Support Gems",
    "정신력 젬": "Spirit Gems",
    "메타 젬": "Meta Skill Gems",
    "메타 스킬 젬": "Meta Skill Gems",
    "미가공 스킬 젬": "Uncut Skill Gems",
    "미가공 정신력 젬": "Uncut Spirit Gems",
    "미가공 보조 젬": "Uncut Support Gems",
    "장착 가능": "Socketable",
    "영혼 핵": "Soul Cores",
    "룬": "Runes",
    "우상": "Idols",
    "징조": "Omen",
    "화폐": "Stackable Currency",
    "중첩 가능 화폐": "Stackable Currency",
    "중첩 가능한 화폐": "Stackable Currency",
    "점술 카드": "Divination Cards",
}

# Player-written names that no official source lists, kept apart from the client data.
# 속임수의 가면: the build notes this fork was made for use it for Subterfuge Mask, whose
# name in the client data is 기만의 가면.
NAME_ALIASES = {"passive": {"속임수의 가면": "Subterfuge Mask"}}

_PLACEHOLDER = re.compile(r"[+-]?#")
_RANGE_KO = re.compile(r"#\s*[~–—-]\s*#")
_RANGE_EN = re.compile(r"#\s*(?:to|-|–)\s*[+-]?#")
_MAP_SCOPE = re.compile(r"\b(?:Map|Maps|Area|Areas|Expedition)\b")

# Korean uses one wording for these local weapon modifiers and their global versions on
# rings, amulets and gloves (compare `mod_tiers.base_group_slug` in the gamedata).
WEAPON_WORDING = frozenset(
    {
        "#% chance to inflict Bleeding on Hit",
        "Grants # Rage on Hit",
        "Leeches #% of Physical Damage as Life",
        "Leeches #% of Physical Damage as Mana",
    }
)


def flatten_stats(text: str) -> list[dict[str, Any]]:
    """EE2 nests stats that share a display string under one row."""
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    return [stat for row in rows for stat in (row.get("stats") or [row])]


def placeholder_units(template: str, *, korean: bool) -> list[str]:
    """Name the unit after each placeholder, to find templates that reorder their values."""
    units = []
    for match in _PLACEHOLDER.finditer(template):
        tail = template[match.end() :]
        if tail.startswith("%"):
            units.append("%")
        elif re.match(r"초" if korean else r"\s*seconds?\b", tail):
            units.append("s")
        elif re.match(r"미터" if korean else r"\s*metres?\b", tail):
            units.append("m")
        else:
            units.append("")
    return units


def align_placeholders(ko: str, en: str) -> str | None:
    """Return `en` with `#{n}` indexes when Korean lists the same values in another order.

    Values are matched by unit. Equal units keep their relative order.
    """
    ko_units = placeholder_units(ko, korean=True)
    en_units = placeholder_units(en, korean=False)
    if len(ko_units) != len(en_units):
        return None
    if (
        ko_units == en_units
        or sorted(ko_units) != sorted(en_units)
        or _RANGE_KO.search(ko)
        or _RANGE_EN.search(en)
    ):
        return en
    slots = {unit: iter([i for i, u in enumerate(ko_units) if u == unit]) for unit in set(ko_units)}
    order = iter([next(slots[unit]) for unit in en_units])
    return _PLACEHOLDER.sub(lambda m: f"{m[0]}{{{next(order)}}}", en)


def is_singular_of(singular: str, plural: str) -> bool:
    """Tell `# Charm Slot` from other wordings of the same stat."""
    one, many = singular.split(), plural.split()
    return (
        one != many
        and len(one) == len(many)
        and all(
            a == b or (a, b) in {("is", "are"), ("has", "have")} or b in (f"{a}s", f"{a}es")
            for a, b in zip(one, many, strict=True)
        )
    )


def pair_matchers(
    ko_stat: dict[str, Any], en_stat: dict[str, Any]
) -> list[tuple[str, str, str | None]]:
    """Pair Korean and English display strings of one stat as `(ko, en, shown_value)`.

    `shown_value` is "1" for the English singular (`# Charm Slot`). Korean has one form.
    """
    groups: dict[tuple[bool, Any], list[str]] = {}
    for matcher in en_stat["matchers"]:
        key = (bool(matcher.get("negate")), matcher.get("value"))
        groups.setdefault(key, []).append(matcher["string"])
    seen: Counter[tuple[bool, Any]] = Counter()
    pairs: list[tuple[str, str, str | None]] = []
    for matcher in ko_stat["matchers"]:
        ko = matcher["string"].strip()
        negate, value = bool(matcher.get("negate")), matcher.get("value")
        position = seen[(negate, value)]
        seen[(negate, value)] += 1
        options = groups.get((negate, value))
        if value is not None and "#" in ko:
            # Korean sometimes tags its only form with the value English keeps as a special case.
            options = groups.get((negate, None)) or options
        if not options:
            continue
        en = options[min(position, len(options) - 1)].strip()
        if en.count("#") != ko.count("#"):
            # The languages list different special cases. Accept only an unmistakable twin.
            twins = {
                string.strip()
                for (neg, _), strings in groups.items()
                for string in strings
                if neg == negate and string.count("#") == ko.count("#")
            }
            en = twins.pop() if len(twins) == 1 else en
        pairs.append((ko, en, None))
        own_option = value is not None and (negate, None) not in groups
        if ko.count("#") != 1 or own_option:
            continue
        pairs.extend(
            (ko, string.strip(), "1")
            for (neg, v), strings in groups.items()
            if neg == negate and v is not None
            for string in strings
            if is_singular_of(string, en)
        )
    return pairs


def build_templates(
    ko_stats: list[dict[str, Any]], en_stats: list[dict[str, Any]]
) -> tuple[dict[str, dict[str, str]], Counter[str]]:
    en_by_ref = {stat["ref"]: stat for stat in en_stats}
    stats: Counter[str] = Counter()
    candidates: dict[tuple[str, str | None], dict[str, tuple[Any, ...]]] = {}
    for ko_stat in ko_stats:
        en_stat = en_by_ref.get(ko_stat["ref"])
        if en_stat is None:
            stats["missing_en_ref"] += 1
            continue
        domains = len((en_stat.get("trade") or {}).get("ids") or {})
        for ko, en, shown in pair_matchers(ko_stat, en_stat):
            aligned = align_placeholders(ko, en)
            if aligned is None:
                stats["placeholder_mismatch"] += 1
                continue
            rank = (bool(_MAP_SCOPE.search(en)), -domains, len(en), en)
            slot = candidates.setdefault((canonical_template(ko), shown), {})
            slot[aligned] = min(rank, slot.get(aligned, rank))

    main: dict[str, str] = {}
    weapon: dict[str, str] = {}
    by_value: dict[str, str] = {}
    for (ko, shown), options in candidates.items():
        for en in WEAPON_WORDING & options.keys():
            if len(options) > 1:
                weapon[ko] = en
                options.pop(en)
        ranked = sorted(options, key=options.__getitem__)
        if shown is not None:
            by_value[f"{shown}|{ko}"] = ranked[0]
            continue
        main[ko] = ranked[0]
        if len(ranked) > 1:
            stats["ambiguous"] += 1
            if ko.startswith("할당 "):
                # Two notables share this Korean name, and nothing in the text tells them apart.
                del main[ko]

    # Accept one line of a multi-line modifier when both languages break it the same way.
    for ko, en in list(main.items()):
        ko_lines, en_lines = ko.split("\n"), en.split("\n")
        if len(ko_lines) < 2 or len(ko_lines) != len(en_lines) or "{" in en:
            continue
        if any(a.count("#") != b.count("#") for a, b in zip(ko_lines, en_lines, strict=True)):
            continue
        for ko_line, en_line in zip(ko_lines, en_lines, strict=True):
            if main.setdefault(ko_line.strip(), en_line.strip()) == en_line.strip():
                stats["split_lines"] += 1
    return {"main": main, "weapon": weapon, "by_value": by_value}, stats


def _unique_names(
    rows: list[tuple[str, str, int]], *, keep_ambiguous: bool
) -> tuple[dict[str, str], int]:
    """Prefer names that are live in PoE2, then drop or order the remaining ties."""
    options: dict[str, dict[str, int]] = {}
    for ko, en, live in rows:
        if ko and en and not en.startswith("[DNT"):
            names = options.setdefault(ko, {})
            names[en] = max(live, names.get(en, 0))
    out: dict[str, str] = {}
    ambiguous = 0
    for ko, names in options.items():
        top = max(names.values())
        best = sorted(en for en, live in names.items() if live == top)
        ambiguous += len(best) > 1
        if len(best) == 1 or keep_ambiguous:
            out[ko] = best[0]
    return out, ambiguous


def build_entities(
    db_path: Path, ko_items: list[dict[str, Any]], anoints: dict[str, str]
) -> tuple[dict[str, dict[str, str]], Counter[str]]:
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        names = db.execute(
            "SELECT entity_type, name, en, id FROM entity_names_i18n WHERE lang = 'ko' "
            "ORDER BY entity_type, name, en, id"
        ).fetchall()
        bases = {
            row[0]: (row[1], row[2])
            for row in db.execute("SELECT id, item_class, is_live_poe2 FROM base_items")
        }
    rows: dict[str, list[tuple[str, str, int]]] = {
        kind: [] for kind in ("base_item", "unique", "augment", "gem", "passive", "affix")
    }
    for kind, ko, en, entity_id in names:
        item_class, live = bases.get(entity_id, ("", 1))
        entry = (ko.strip(), en.strip(), 1 + int(bool(live)))
        if kind == "base_item":
            rows["base_item"].append(entry)
            if item_class == "Augment":
                rows["augment"].append(entry)
        elif kind in ("gem", "skill"):
            # A gem and the skill it grants may differ. The copied nameplate is the gem.
            rows["gem"].append((*entry[:2], entry[2] if kind == "gem" else 0))
        elif kind in ("passive", "keystone"):
            rows["passive"].append(entry)
        elif kind == "unique":
            rows["unique"].append(entry)
        elif kind == "mod":
            rows["affix"].append(entry)
    for item in ko_items:
        ko, en = (item.get("name") or "").strip(), (item.get("refName") or "").strip()
        if not ko or en in ("", "INCOMPLETE") or not re.search(r"[\uac00-\ud7a3]", ko):
            continue
        category = {"UNIQUE": "unique", "GEM": "gem"}.get(item["namespace"], "base_item")
        rows[category].append((ko, en, 0))

    entities: dict[str, dict[str, str]] = {}
    ambiguous: Counter[str] = Counter()
    for category, entries in rows.items():
        # Guessing a passive or an affix would silently name the wrong modifier.
        entities[category], ambiguous[category] = _unique_names(
            entries, keep_ambiguous=category not in ("passive", "affix")
        )
    # Notables that can be anointed are the ones players see on items.
    entities["passive"].update(anoints)
    for category, aliases in NAME_ALIASES.items():
        for ko, en in aliases.items():
            entities[category].setdefault(ko, en)
    merged: dict[str, str] = {}
    for category in ("base_item", "unique", "augment", "gem", "passive"):
        for ko, en in entities[category].items():
            merged.setdefault(ko, en)
    entities["all"] = merged
    return entities, ambiguous


def anoint_names(templates: dict[str, str]) -> dict[str, str]:
    """Read notable names from `할당 <notable>` stat options."""
    return {
        ko.removeprefix("할당 "): en.removeprefix("Allocates ")
        for ko, en in templates.items()
        if ko.startswith("할당 ") and en.startswith("Allocates ") and "#" not in ko
    }


def check_client_strings(source: str) -> None:
    found = dict(re.findall(r"^\s*([A-Z_0-9]+): '((?:[^'\\]|\\.)*)'", source, re.M))
    changed = {
        key: found.get(key)
        for key, want in EXPECTED_CLIENT_STRINGS.items()
        if found.get(key) != want
    }
    if changed:
        raise SystemExit(f"Korean client strings changed, update ko_clipboard.py: {changed}")


def fetch_sources(ref: str) -> tuple[str, dict[str, str]]:
    headers = {"User-Agent": USER_AGENT}
    with httpx.Client(headers=headers, follow_redirects=True, timeout=60.0) as client:
        head = client.get(
            f"https://api.github.com/repos/{EE2_REPO}/commits/{ref}",
            headers={"Accept": "application/vnd.github.sha"},
        )
        head.raise_for_status()
        sha = head.text.strip()
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise SystemExit(f"Unexpected commit id from GitHub: {sha[:80]!r}")
        files = {}
        for name in EE2_FILES:
            res = client.get(
                f"https://raw.githubusercontent.com/{EE2_REPO}/{sha}/{EE2_KO_PATH}/{name}"
            )
            res.raise_for_status()
            files[name] = res.content.decode("utf-8")
    return sha, files


def write_pack(pack: dict[str, Any], path: Path) -> int:
    raw = json.dumps(pack, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    buffer = io.BytesIO()
    # A fixed name and mtime keep repeated builds byte-identical.
    with gzip.GzipFile(filename="", mode="wb", fileobj=buffer, compresslevel=9, mtime=0) as gz:
        gz.write(raw.encode("utf-8"))
    path.write_bytes(buffer.getvalue())
    return len(buffer.getvalue())


def write_license(sha: str) -> None:
    text = (BUNDLED_DATA_DIR / "ee2" / "LICENSE.Exiled-Exchange-2").read_text(encoding="utf-8")
    body = text[text.index("MIT License") :]
    LICENSE_PATH.write_text(
        f"Source: https://github.com/{EE2_REPO}\n"
        f"Commit: {sha}\n"
        "License: MIT\n"
        f"Files: {', '.join(f'{EE2_KO_PATH}/{name}' for name in EE2_FILES)}\n"
        "Used in: data/ko_clipboard_pack.json.gz (generated by scripts/sync_ko_ee2.py)\n\n" + body,
        encoding="utf-8",
        newline="\n",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ref", default="master", help="Exiled-Exchange-2 branch, tag or commit.")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    unknown = sorted(set(ITEM_CLASSES.values()) - ITEM_CLASS_TO_CATEGORY.keys())
    if unknown:
        raise SystemExit(f"Item classes missing from ITEM_CLASS_TO_CATEGORY: {unknown}")

    sha, files = fetch_sources(args.ref)
    check_client_strings(files["client_strings.js"])
    en_stats = flatten_stats(
        (BUNDLED_DATA_DIR / "ee2" / "ee2_stats.ndjson").read_text(encoding="utf-8")
    )
    templates, stats = build_templates(flatten_stats(files["stats.ndjson"]), en_stats)
    ko_items = [json.loads(line) for line in files["items.ndjson"].splitlines() if line.strip()]
    db_path = get_gamedata_db_path()
    entities, ambiguous = build_entities(db_path, ko_items, anoint_names(templates["main"]))

    en_manifest = json.loads(
        (BUNDLED_DATA_DIR / "ee2" / "ee2_manifest.json").read_text(encoding="utf-8")
    )
    pack = {
        "meta": {
            "source_repo": f"https://github.com/{EE2_REPO}",
            "license": "MIT",
            "commit": sha,
            "en_bundle_commit": en_manifest["commit"],
            "template_count": len(templates["main"]),
            "entity_count": len(entities["all"]),
        },
        "ko_mod_templates": templates["main"],
        "ko_mod_templates_weapon": templates["weapon"],
        "ko_mod_templates_by_value": templates["by_value"],
        "ko_to_en_items": entities,
        "ko_item_classes": {re.sub(r"\s+", "", ko): en for ko, en in ITEM_CLASSES.items()},
    }
    size = write_pack(pack, PACK_PATH)
    write_license(sha)

    print(f"EE2 commit {sha} (bundled English data: {en_manifest['commit']})")
    print(
        f"Templates: {len(templates['main'])} "
        f"(+{len(templates['weapon'])} weapon-only, +{len(templates['by_value'])} singular forms)"
    )
    print(
        f"Entities: {len(entities['all'])} "
        + json.dumps({name: len(values) for name, values in entities.items() if name != "all"})
    )
    print(f"Item classes: {len(ITEM_CLASSES)}")
    print(f"Notes: {dict(stats)}, ambiguous names {dict(ambiguous)}")
    print(f"Wrote {PACK_PATH.name} ({size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
