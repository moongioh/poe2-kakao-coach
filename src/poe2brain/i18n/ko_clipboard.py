# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Modified by poe2-kakao-coach (independent Korean / Kakao Games fork).
"""Normalize Korean PoE2 Ctrl+C and Ctrl+Alt+C item text to the English clipboard format.

The rest of the engine only reads English item text. Modifiers, names and item classes come
from `data/ko_clipboard_pack.json.gz` (see `scripts/sync_ko_ee2.py`). A line without a known
translation keeps its Korean text, so the parser reports it as unrecognized.
"""

from __future__ import annotations

import gzip
import json
import re
from collections.abc import Iterator
from functools import cache
from itertools import combinations
from typing import Any

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
_SEPARATOR = "--------"

# A rolled value, optionally followed by its Ctrl+Alt+C range: `+45`, `162(155-169)`.
_NUMBER_RE = re.compile(
    r"(?<![\d.)%])[+-]?\d+(?:\.\d+)?(?:\([+-]?\d+(?:\.\d+)?(?:[~–-][+-]?\d+(?:\.\d+)?)?\))?"
)
_TEMPLATE_RANGE_RE = re.compile(r"(?<=#)(%?)\s*[~–—-]\s*(?=[+-]?#)")
_TEMPLATE_SIGN_RE = re.compile(r"[+-]#")
_FILL_RE = re.compile(r"([+-]?)#(?:\{(\d)\})?")
_MAX_PLACEHOLDERS = 6

_RARITIES = {
    "일반": "Normal",
    "마법": "Magic",
    "희귀": "Rare",
    "고유": "Unique",
    "젬": "Gem",
    "화폐": "Currency",
    "점술카드": "Divination Card",
    "퀘스트": "Quest",
}

# Keys are compared without spaces.
_PROPERTIES = {
    "아이템레벨": "Item Level",
    "퀄리티": "Quality",
    "홈": "Sockets",
    "중첩개수": "Stack Size",
    "물리피해": "Physical Damage",
    "원소피해": "Elemental Damage",
    "화염피해": "Fire Damage",
    "냉기피해": "Cold Damage",
    "번개피해": "Lightning Damage",
    "카오스피해": "Chaos Damage",
    "치명타명중확률": "Critical Hit Chance",
    "치명타확률": "Critical Hit Chance",
    "초당공격횟수": "Attacks per Second",
    "재장전시간": "Reload Time",
    "방어도": "Armour",
    "회피": "Evasion Rating",
    "에너지보호막": "Energy Shield",
    "룬수호": "Runic Ward",
    "막기확률": "Block chance",
    "정신력": "Spirit",
    "호신부슬롯": "Charm Slots",
    "레벨": "Level",
    "점유": "Reservation",
    "적용반경": "Radius",
    "반경": "Radius",
    "제한": "Limited to",
    "경로석등급": "Waystone Tier",
    "지도등급": "Map Tier",
    "지역레벨": "Area Level",
    "몬스터레벨": "Monster Level",
    "부활횟수": "Revives Available",
    "무리규모": "Pack Size",
    "마법몬스터": "Magic Monsters",
    "희귀몬스터": "Rare Monsters",
    "경로석출현확률": "Waystone Drop Chance",
    "아이템희귀도": "Item Rarity",
    "몬스터희귀도": "Monster Rarity",
    "몬스터효율": "Monster Effectiveness",
    "시련수": "Number of Trials",
    "메모": "Note",
}

_FLAGS = {
    "타락": "Corrupted",
    "두 번 타락": "Corrupted",
    "분열된 아이템": "Fractured Item",
    "축성": "Sanctified",
    "복제": "Mirrored",
    "미확인": "Unidentified",
    "반짝이 버전 고유 아이템": "Foil Unique",
    "속성 부여 불가": "Unmodifiable",
    "훼손된 접두어": "Desecrated Prefix",
    "훼손된 접미어": "Desecrated Suffix",
    "아이템 착용 불가. 아이템 효과 미적용": "You cannot use this item. Its stats will be ignored",
}
_TRIAL_RESULTS = {"승리": "Victorious", "겁쟁이": "Cowardly", "치명적": "Deadly"}
_UNTRADABLE = ("거래 불가", "교환 불가")

_DOMAIN_TAGS = {
    "고정": "implicit",
    "분열": "fractured",
    "분열됨": "fractured",
    "훼손": "desecrated",
    "훼손됨": "desecrated",
    "모독": "desecrated",
    "모독됨": "desecrated",
    "제작": "crafted",
    "제작됨": "crafted",
    "룬": "rune",
    "향상": "enchant",
    "타락 향상": "enchant",
    "인챈트": "enchant",
}
_EN_DOMAIN_TAGS = frozenset(_DOMAIN_TAGS.values())

_HEADER_DOMAINS = {
    "분열된": "Fractured",
    "훼손된": "Desecrated",
    "모독된": "Desecrated",
    "제작된": "Crafted",
}
_HEADER_KINDS = {
    "접두어": "Prefix Modifier",
    "접미어": "Suffix Modifier",
    "고정": "Implicit Modifier",
    "고유": "Unique Modifier",
    "바알 고유": "Vaal Unique Modifier",
    "타락 향상": "Corruption Enhancement",
    "향상": "Enhancement",
}
_HEADER_RE = re.compile(
    r'^(?P<kind>[^"(]+?)(?:\s+"(?P<name>[^"]*)")?'
    r"(?:\s*\((?:등급|Tier)\s*:\s*(?P<tier>\d+)\))?"
    r"(?:\s*\((?:단계|Rank)\s*:\s*(?P<rank>\d+)\))?$"
)
_MOD_TAGS = {
    "생명력": "Life",
    "마나": "Mana",
    "방어도": "Armour",
    "회피": "Evasion",
    "에너지 보호막": "Energy Shield",
    "방어": "Defences",
    "물리": "Physical",
    "원소": "Elemental",
    "화염": "Fire",
    "냉기": "Cold",
    "번개": "Lightning",
    "카오스": "Chaos",
    "공격": "Attack",
    "시전": "Caster",
    "속도": "Speed",
    "능력치": "Attribute",
    "소환수": "Minion",
    "피해": "Damage",
    "치명타": "Critical",
    "저항": "Resistance",
    "상태 이상": "Ailment",
    "젬": "Gem",
}

_RADII = {
    "작음": "Small",
    "소형": "Small",
    "중간": "Medium",
    "중형": "Medium",
    "큼": "Large",
    "대형": "Large",
    "매우 큼": "Very Large",
    "가변": "Variable",
}
_ATTRIBUTES = (("힘", "Str"), ("민첩", "Dex"), ("지능", "Int"))
_REQUIREMENTS_RE = re.compile(r"^요구\s*사항\s*(?::\s*(.*))?$")
_REQUIREMENT_LINE_RE = re.compile(r"^(?:레벨|힘|민첩|지능)\s*:")
_UNSCALABLE_RE = re.compile(r"\s*[—–-]\s*변경이 불가능한 값$")
_TAG_RE = re.compile(r"\s*[(（]([^()（）]+)[)）]$")
_BONDED_RE = re.compile(r"^결속(?:됨)?\s*:\s*")
_QUALITY_KEY_RE = re.compile(r"^퀄리티\s*\((.+)\)$")
_HELP_RE = re.compile(r"(?:클릭|놓으|장착|사용|삽입|조합).*십시오")

# (Korean word to replace, Korean word to look up, English word found, English word wanted)
_POLARITY = (
    ("감소", "증가", "increased", "reduced"),
    ("증가", "감소", "reduced", "increased"),
    ("감폭", "증폭", "more", "less"),
    ("증폭", "감폭", "less", "more"),
)

_FLASK_CLASSES = frozenset({"Life Flasks", "Mana Flasks", "Charms"})
_TRIAL_CLASSES = frozenset({"Trial Coins", "Inscribed Ultimatum", "Inscribed Ultimatums"})


def contains_hangul(text: str) -> bool:
    return bool(_HANGUL_RE.search(text))


def canonical_template(template: str) -> str:
    """Return the lookup key for a `#` template: one range mark, no signs, single spaces."""
    text = "\n".join(" ".join(line.split()) for line in template.split("\n"))
    return _TEMPLATE_SIGN_RE.sub("#", _TEMPLATE_RANGE_RE.sub(r"\1~", text))


@cache
def load_ko_clipboard_pack() -> dict[str, Any]:
    from poe2brain.config import BUNDLED_DATA_DIR

    with gzip.open(BUNDLED_DATA_DIR / "ko_clipboard_pack.json.gz", "rt", encoding="utf-8") as fh:
        return json.load(fh)


@cache
def _max_template_lines() -> int:
    return 1 + max(key.count("\n") for key in load_ko_clipboard_pack()["ko_mod_templates"])


def _name(text: str, *categories: str) -> str | None:
    names = load_ko_clipboard_pack()["ko_to_en_items"]
    for category in categories:
        if hit := names[category].get(text):
            return hit
    return None


def _clean(text: str) -> str:
    from poe2brain.i18n.modifiers import strip_inline_markup

    return strip_inline_markup(text)


def _fill(template: str, values: list[str]) -> str:
    """Put the copied values into an English template, keeping the sign the client showed."""
    remaining = iter(values)

    def _value(match: re.Match[str]) -> str:
        value = values[int(match[2])] if match[2] else next(remaining)
        return value if value[0] in "+-" else match[1] + value

    return _FILL_RE.sub(_value, template)


def _lookup_template(text: str, *, weapon: bool = False) -> str | None:
    pack = load_ko_clipboard_pack()
    templates = pack["ko_mod_templates"]
    numbers = list(_NUMBER_RE.finditer(text))
    if len(numbers) > _MAX_PLACEHOLDERS:
        literal_sets: Iterator[tuple[int, ...]] = iter(((),))
    else:
        # Some templates contain fixed numbers, such as `최근 4초 이내`. The most literal wins.
        literal_sets = (
            literals
            for size in range(len(numbers), -1, -1)
            for literals in combinations(range(len(numbers)), size)
        )
    for literals in literal_sets:
        parts: list[str] = []
        values: list[str] = []
        end = 0
        for index, number in enumerate(numbers):
            parts.append(text[end : number.start()])
            if index in literals:
                parts.append(number[0])
            else:
                parts.append("#")
                values.append(re.sub(r"[~–]", "-", number[0]))
            end = number.end()
        key = canonical_template("".join(parts) + text[end:])
        found = templates.get(key)
        if found is None:
            continue
        if weapon:
            found = pack["ko_mod_templates_weapon"].get(key, found)
        if len(values) == 1:
            shown = values[0].split("(")[0].lstrip("+-")
            found = pack["ko_mod_templates_by_value"].get(f"{shown}|{key}", found)
        return _fill(found, values)
    return None


def _translate_granted_skill(text: str) -> str:
    skill = text.strip()
    level = re.match(r"(?:레벨\s*(\d+)|(\d+)\s*레벨)\s*[:,]?\s*(.+)$", skill)
    label = level[3].strip() if level else skill
    name = _name(label, "gem", "all") or label
    if level:
        name = f"Level {level[1] or level[2]} {name}"
    return f"Grants Skill: {name}"


def _translate_modifier(text: str, *, weapon: bool = False) -> str | None:
    if found := _lookup_template(text, weapon=weapon):
        return found
    if text.startswith("스킬 부여:"):
        return _translate_granted_skill(text.split(":", 1)[1])
    if bonded := _BONDED_RE.match(text):
        body = text[bonded.end() :]
        found = _lookup_template(f"결속됨: {body}", weapon=weapon)
        return found or f"Bonded: {_translate_modifier(body, weapon=weapon) or body}"
    if text.startswith("할당") or text.endswith("할당"):
        notable = re.sub(r"^할당\s*:?\s*|\s*할당$", "", text)
        if name := _name(notable, "passive"):
            return f"Allocates {name}"
    for word, opposite, found_word, wanted_word in _POLARITY:
        if word not in text:
            continue
        found = _lookup_template(text.replace(word, opposite), weapon=weapon)
        if found and len(re.findall(rf"\b{found_word}\b", found)) == text.count(word):
            return re.sub(rf"\b{found_word}\b", wanted_word, found)
    return None


def _split_suffix(line: str) -> tuple[str, str]:
    """Separate `— 변경이 불가능한 값` and the domain tag from a modifier line."""
    domain = unscalable = ""
    for _ in range(2):
        if marker := _UNSCALABLE_RE.search(line):
            unscalable = " — Unscalable Value"
            line = line[: marker.start()]
        if tag := _TAG_RE.search(line):
            label = " ".join(tag[1].split())
            found = _DOMAIN_TAGS.get(label) or (
                label.lower() if label.lower() in _EN_DOMAIN_TAGS else None
            )
            if found and not domain:
                domain = f" ({found})"
                line = line[: tag.start()]
    return line.rstrip(), unscalable + domain


def canonical_ko_modifier(line: str) -> str:
    """Translate one Korean modifier line to the English client wording."""
    if not contains_hangul(line):
        return line
    body, suffix = _split_suffix(_clean(line))
    translated = _translate_modifier(body) or body
    return "\n".join(part + suffix for part in translated.split("\n"))


def _translate_base(text: str) -> str | None:
    if found := _name(text, "base_item"):
        return found
    for ko, en in (("상급 ", "Superior "), ("특출난 ", "Exceptional ")):
        if text.startswith(ko) and (found := _translate_base(text.removeprefix(ko))):
            return en + found
    return None


def _translate_magic_name(text: str) -> str | None:
    """Rebuild `Prefix Base of Suffix` from a Korean magic item name."""
    if found := _translate_base(text):
        return found
    words = text.split()
    spans = sorted(combinations(range(len(words) + 1), 2), key=lambda s: (s[0] - s[1], -s[1]))
    for start, end in spans:
        base = _translate_base(" ".join(words[start:end]))
        if base is None:
            continue
        rest = words[:start] + words[end:]
        for cut in range(len(rest) + 1):
            affixes = [" ".join(part) for part in (rest[:cut], rest[cut:]) if part]
            names = [_name(affix, "affix") for affix in affixes]
            if all(names):
                prefixes = [n for n in names if n and not n.startswith("of ")]
                suffixes = [n for n in names if n and n.startswith("of ")]
                return " ".join([*prefixes, base, *suffixes])
        return " ".join([*rest, base])
    return None


def canonical_ko_item_names(first: str, base: str | None, rarity: str) -> tuple[str, str | None]:
    """Resolve a Korean nameplate. The first line of a rare item is a random name and stays."""
    kind = rarity.lower()
    first = _clean(first)
    if base:
        base = _translate_base(_clean(base)) or base
        if kind == "unique":
            first = _name(first, "unique") or first
        return first, base
    if kind == "gem":
        return _name(first, "gem", "all") or first, None
    if kind == "magic":
        return _translate_magic_name(first) or first, None
    return _translate_base(first) or _name(first, "unique", "all") or first, None


def _affix_name(text: str) -> str:
    # The client data writes suffixes as `- 가속`.
    return _name(text, "affix") or _name(f"- {text}", "affix") or text


def _translate_header(line: str) -> str:
    """Translate a Ctrl+Alt+C header such as `{ 접두어 속성 부여 "..." (등급: 2) — 피해 }`."""
    kind_part, *extras = re.split(r"\s*[—–]\s*", line.strip("{} \t"))
    out = kind_part
    if match := _HEADER_RE.match(kind_part):
        kind = " ".join(match["kind"].split())
        words = []
        for ko, en in _HEADER_DOMAINS.items():
            if kind.startswith(ko):
                words.append(en)
                kind = kind.removeprefix(ko).strip()
        words.append(_HEADER_KINDS.get(re.sub(r"\s*속성(?:\s*부여)?$", "", kind), kind))
        if match["name"] is not None:
            words.append(f'"{_affix_name(match["name"])}"')
        if match["tier"]:
            words.append(f"(Tier: {match['tier']})")
        if match["rank"]:
            words.append(f"(Rank: {match['rank']})")
        out = " ".join(words)
    for extra in extras:
        if increased := re.fullmatch(r"(\d+)%\s*증가", extra):
            out += f" — {increased[1]}% Increased"
        else:
            tags = [tag.strip() for tag in extra.split(",")]
            out += " — " + ", ".join(_MOD_TAGS.get(tag, tag) for tag in tags)
    return f"{{ {out} }}"


def _translate_requirements(text: str) -> str:
    found: dict[str, str] = {}
    for part in re.split(r"[,\n]", text):
        if number := re.search(r"\d+", part):
            for ko, en in (("레벨", "Level"), *_ATTRIBUTES):
                if ko in part:
                    found[en] = number[0]
    parts = [f"Level {found['Level']}"] if "Level" in found else []
    parts.extend(f"{found[en]} {en}" for _, en in _ATTRIBUTES if en in found)
    return "Requires: " + ", ".join(parts)


def _is_weapon(item_class: str) -> bool:
    from poe2brain.trade.clipboard import ITEM_CLASS_TO_CATEGORY

    category = ITEM_CLASS_TO_CATEGORY.get(item_class, ("", None))[1]
    return bool(category and category.startswith("weapon."))


def _translate_property(line: str) -> str | None:
    key, colon, value = line.partition(":")
    if not colon:
        return None
    key, value = key.strip(), value.strip()
    if quality := _QUALITY_KEY_RE.match(key):
        kind = re.sub(r"\s*속성(?:\s*부여)?$", "", quality[1].strip())
        name = f"Quality ({_MOD_TAGS.get(kind, kind)} Modifiers)"
    else:
        found = _PROPERTIES.get(re.sub(r"\s+", "", key))
        if found is None:
            return None
        name = found
    if name == "Note":
        return f"{name}: {value}"
    for ko, en in (("(증강)", "(augmented)"), ("(최대)", "(Max)"), ("(미충족)", "(unmet)")):
        value = value.replace(ko, en)
    if name.endswith("Damage"):
        value = re.sub(r"(?<=\d)\s*[~–—-]\s*(?=\d)", "-", value)
    elif name == "Radius":
        value = _RADII.get(value, value)
    elif name == "Reservation" and "정신력" in value:
        value = re.sub(r"정신력\s*(\d+)|(\d+)\s*정신력", r"\1\2 Spirit", value)
    elif name == "Reload Time":
        value = re.sub(r"\s*초", "", value)
    return f"{name}: {value}"


def _translate_flask_line(line: str) -> str | None:
    """Translate the charge and recovery lines that English flasks show as properties."""
    if charges := re.fullmatch(r"현재 충전량\s*:\s*(\d+)", line):
        return f"Currently has {charges[1]} Charges"
    numbers = re.findall(r"\d+(?:\.\d+)?", line)
    if "충전" in line and "소모" in line and len(numbers) == 2:
        used, total = sorted(numbers, key=float)
        return f"Consumes {used} of {total} Charges on use"
    seconds = re.search(r"(\d+(?:\.\d+)?)\s*(?:\([^)]+\)\s*)?초", line)
    if seconds and "회복" in line and len(numbers) == 2:
        amount = next((n for n in numbers if n != seconds[1]), seconds[1])
        resource = "Mana" if "마나" in line else "Life"
        return f"Recovers {amount} {resource} over {seconds[1]} Seconds"
    if seconds and "지속" in line and len(numbers) == 1:
        return f"Lasts {seconds[1]} Seconds"
    return None


def _translate_body(lines: list[str], item_class: str) -> list[str]:
    """Translate one section below the nameplate."""
    out: list[str] = []
    weapon = _is_weapon(item_class)
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if line in _UNTRADABLE:
            continue
        if line.startswith("{"):
            out.append(_translate_header(line))
            continue
        # Parenthesized lines are reminder text, which the parser skips.
        if not contains_hangul(line) or line.startswith("("):
            out.append(line)
            continue
        if requirements := _REQUIREMENTS_RE.match(line):
            parts = [requirements[1] or ""]
            while index < len(lines) and _REQUIREMENT_LINE_RE.match(lines[index]):
                parts.append(lines[index])
                index += 1
            out.append(_translate_requirements("\n".join(parts)))
            continue
        if line in _FLAGS:
            out.append(_FLAGS[line])
            continue
        if tier := re.fullmatch(r"미확인\s*\(등급\s*(\d+)\)", line):
            out.append(f"Unidentified (Tier {tier[1]})")
            continue
        if item_class in _TRIAL_CLASSES and line in _TRIAL_RESULTS:
            out.append(_TRIAL_RESULTS[line])
            continue
        if line.startswith("룬:"):
            rune = line.split(":", 1)[1].strip()
            out.append(f"Rune: {_name(rune, 'augment', 'base_item') or rune}")
            continue
        if item_class in _FLASK_CLASSES and (flask := _translate_flask_line(line)):
            out.append(flask)
            continue
        if found := _translate_property(line):
            out.append(found)
            continue
        joined, used = _translate_joined(lines[index - 1 :], weapon=weapon)
        if joined:
            out.extend(joined)
            index += used - 1
            continue
        body, suffix = _split_suffix(_clean(line))
        translated = _translate_modifier(body, weapon=weapon) or body
        out.extend(part + suffix for part in translated.split("\n"))
    return out


def _translate_joined(lines: list[str], *, weapon: bool) -> tuple[list[str], int]:
    """Translate a modifier that the client wraps over several lines."""
    for count in range(min(_max_template_lines(), len(lines)), 1, -1):
        chunk = lines[:count]
        if any(line.startswith(("{", "(")) for line in chunk):
            continue
        split = [_split_suffix(_clean(line)) for line in chunk]
        if len({suffix for _, suffix in split if suffix}) > 1:
            continue
        found = _lookup_template("\n".join(body for body, _ in split), weapon=weapon)
        if found:
            return [part + split[-1][1] for part in found.split("\n")], count
    return [], 0


def _is_help_section(lines: list[str], translated: list[str]) -> bool:
    return lines == translated and bool(_HELP_RE.search(lines[0]))


def _translate_nameplate(lines: list[str]) -> tuple[list[str], list[str], str]:
    """Return `(header lines, lines that belong to the item body, English item class)`."""
    out: list[str] = []
    names: list[str] = []
    item_class = rarity = ""
    for position, line in enumerate(lines):
        key, colon, value = line.partition(":")
        compact, value = re.sub(r"\s+", "", key), value.strip()
        if colon and compact in ("아이템종류", "ItemClass"):
            classes = load_ko_clipboard_pack()["ko_item_classes"]
            item_class = classes.get(re.sub(r"\s+", "", value), value)
            out.append(f"Item Class: {item_class}")
        elif colon and compact in ("아이템희귀도", "Rarity") and not rarity:
            rarity = _RARITIES.get(re.sub(r"\s+", "", value), value)
            out.append(f"Rarity: {rarity}")
        elif line in _FLAGS:
            out.append(_FLAGS[line])
        elif line not in _UNTRADABLE:
            names.append(line)
            # Text copied from a web page has no separator below the nameplate.
            if len(names) == (2 if rarity.lower() in ("rare", "unique") else 1):
                rest = [item for item in lines[position + 1 :] if item not in _UNTRADABLE]
                break
    else:
        rest = []
    if names:
        first, base = canonical_ko_item_names(
            names[0], names[1] if len(names) > 1 else None, rarity
        )
        if not rarity and first == names[0]:
            # Not an item nameplate, for example a single pasted modifier.
            first = canonical_ko_modifier(first)
        out.append(first)
        if base:
            out.append(base)
    return out, rest, item_class


def normalize_ko_item_clipboard(raw_text: str) -> str:
    """Normalize Korean PoE2 Ctrl+C / Ctrl+Alt+C item text to English."""
    if not raw_text or not contains_hangul(raw_text):
        return raw_text

    sections: list[list[str]] = [[]]
    for raw_line in raw_text.replace("：", ":").splitlines():
        line = raw_line.strip()
        if line == _SEPARATOR:
            sections.append([])
        elif line:
            sections[-1].append(line)
    sections = [section for section in sections if section]
    if not sections:
        return raw_text

    item_class = ""
    out: list[list[str]] = []
    # An unusable item repeats its header block before the real nameplate section.
    plates = 2 if any(_FLAGS.get(s, "").startswith("You cannot") for s in sections[0]) else 1
    for index, section in enumerate(sections):
        if index < plates:
            header, body, found_class = _translate_nameplate(section)
            item_class = found_class or item_class
            out.append(header + _translate_body(body, item_class))
            continue
        translated = _translate_body(section, item_class)
        if translated and not _is_help_section(section, translated):
            out.append(translated)
    return f"\n{_SEPARATOR}\n".join("\n".join(section) for section in out if section)
