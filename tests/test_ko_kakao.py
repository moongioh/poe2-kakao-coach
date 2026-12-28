# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Modified by poe2-kakao-coach (independent Korean / Kakao Games fork).
"""Kakao Games realm and Korean Ctrl+C support.

Item fixtures are written from the client strings in Exiled-Exchange-2, not copied from a live
Kakao client. Each one has an English twin, and both must parse to the same item.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import subprocess
import sys
import tomllib

import pytest
from typer.testing import CliRunner

import poe2brain
from poe2brain import config
from poe2brain.cli import app
from poe2brain.config import BUNDLED_DATA_DIR, REPO_ROOT, GameRealm
from poe2brain.i18n.ko_clipboard import (
    canonical_ko_modifier,
    contains_hangul,
    load_ko_clipboard_pack,
    normalize_ko_item_clipboard,
)
from poe2brain.i18n.modifiers import canonical_item_modifier, canonical_item_names
from poe2brain.mcp import common, knowledge_tools
from poe2brain.trade import link_builder, trade2_client
from poe2brain.trade.clipboard import ITEM_CLASS_TO_CATEGORY
from poe2brain.trade.ee2_bundle import get_default_bundle
from poe2brain.trade.import_text import parse_trade_text
from poe2brain.trade.item_parser import parse_clipboard_item, split_multi_item_clipboard_dump

LEAGUE = "Conquerors of Wraeclast"
KAKAO_SEARCH = "https://poe.kakaogames.com/trade2/search/poe2/Conquerors%20of%20Wraeclast"
KAKAO_EXCHANGE = "https://poe.kakaogames.com/trade2/exchange/poe2/Conquerors%20of%20Wraeclast"

SPECTRAL_KRIS = (
    """아이템 종류: 단검
아이템 희귀도: 희귀
황혼 송곳니
영체 크리스
--------
퀄리티: +20% (증강)
물리 피해: 138~314 (증강)
치명타 명중 확률: 22.80% (증강)
초당 공격 횟수: 1.75
--------
요구 사항: 레벨 76, 96 민첩, 76 지능
--------
홈: S
--------
아이템 레벨: 82
--------
물리 피해 26~45 추가
물리 피해 162% 증가
정확도 +110
치명타 확률 52% 증가 (분열)
공격 속도 24% 증가
유발하는 기절 축적 38% 증가
--------
분열된 아이템
""",
    """Item Class: Daggers
Rarity: Rare
황혼 송곳니
Spectral Kris
--------
Quality: +20% (augmented)
Physical Damage: 138-314 (augmented)
Critical Hit Chance: 22.80% (augmented)
Attacks per Second: 1.75
--------
Requires: Level 76, 96 Dex, 76 Int
--------
Sockets: S
--------
Item Level: 82
--------
Adds 26 to 45 Physical Damage
162% increased Physical Damage
+110 to Accuracy Rating
52% increased Critical Hit Chance (fractured)
24% increased Attack Speed
Causes 38% increased Stun Buildup
--------
Fractured Item
""",
)

# Ctrl+Alt+C: headers, roll ranges, a named rune, a fractured and a desecrated modifier.
PLATE_PIERCER = (
    """아이템 종류: 단검
아이템 희귀도: 희귀
음산한 송곳니
판금 관통검
--------
물리 피해: 156-296 (증강)
치명타 명중 확률: 22.80% (증강)
초당 공격 횟수: 2.23 (증강)
--------
요구사항:
레벨: 75
민첩: 94
지능: 74
--------
홈: S
--------
아이템 레벨: 82
--------
피해의 13%를 추가 카오스 피해로 획득 (룬)
--------
{ 고정 속성 부여 }
이 무기로 매복 명중 시 방어구 1780(1500-2000) 파괴 (고정)
--------
{ 접두어 속성 부여 "번뜩이는" (등급: 2) — 피해, 물리, 공격 }
물리 피해 26(21-31)~45(36-53) 추가
{ 접두어 속성 부여 "잔혹한" (등급: 2) — 피해, 물리, 공격 }
물리 피해 162(155-169)% 증가
{ 분열된 접미어 속성 부여 "- 파괴" (등급: 1) — 공격, 치명타 }
치명타 확률 38(35-38)% 증가
{ 훼손된 접미어 속성 부여 "- 아마나무" (등급: 1) — 공격, 속도 }
공격 속도 24(23-25)% 증가
--------
룬: 페누무스의 괴로움의 룬
--------
분열된 아이템
""",
    """Item Class: Daggers
Rarity: Rare
음산한 송곳니
Plate Piercer
--------
Physical Damage: 156-296 (augmented)
Critical Hit Chance: 22.80% (augmented)
Attacks per Second: 2.23 (augmented)
--------
Requires: Level 75, 94 Dex, 74 Int
--------
Sockets: S
--------
Item Level: 82
--------
Gain 13% of Damage as Extra Chaos Damage (rune)
--------
{ Implicit Modifier }
Ambushing Hits with this weapon Break 1780(1500-2000) Armour (implicit)
--------
{ Prefix Modifier "Gleaming" (Tier: 2) — Damage, Physical, Attack }
Adds 26(21-31) to 45(36-53) Physical Damage
{ Prefix Modifier "Cruel" (Tier: 2) — Damage, Physical, Attack }
162(155-169)% increased Physical Damage
{ Fractured Suffix Modifier "of Destruction" (Tier: 1) — Attack, Critical }
38(35-38)% increased Critical Hit Chance
{ Desecrated Suffix Modifier "of Amanamu" (Tier: 1) — Attack, Speed }
24(23-25)% increased Attack Speed
--------
Rune: Fenumus' Rune of Agony
--------
Fractured Item
""",
)

CRESCENT_DAGGER = (
    """아이템 종류: 단검
아이템 희귀도: 일반
특출난 초승달 단검
--------
물리 피해: 20-60
치명타 확률: 14.00%
초당 공격 횟수: 1.60
--------
요구 사항: 레벨 50, 60 민첩, 50 지능
--------
홈: S S S
--------
아이템 레벨: 82
""",
    """Item Class: Daggers
Rarity: Normal
Exceptional Crescent Dagger
--------
Physical Damage: 20-60
Critical Hit Chance: 14.00%
Attacks per Second: 1.60
--------
Requires: Level 50, 60 Dex, 50 Int
--------
Sockets: S S S
--------
Item Level: 82
""",
)

ANCESTRAL_TIARA = (
    """아이템 종류: 투구
아이템 희귀도: 희귀
영혼 왕관
선대의 티아라
--------
퀄리티: +20% (증강)
에너지 보호막: 412 (증강)
--------
요구 사항: 레벨 80, 115 지능
--------
홈: S S
--------
아이템 레벨: 83
--------
에너지 보호막 최대치 +20 (룬)
--------
에너지 보호막 112% 증가
에너지 보호막 최대치 +71
생명력 최대치 +98
냉기 저항 +41%
지능 +31 (훼손됨)
발견하는 아이템 희귀도 17% 증가
--------
타락
""",
    """Item Class: Helmets
Rarity: Rare
영혼 왕관
Ancestral Tiara
--------
Quality: +20% (augmented)
Energy Shield: 412 (augmented)
--------
Requires: Level 80, 115 Int
--------
Sockets: S S
--------
Item Level: 83
--------
+20 to maximum Energy Shield (rune)
--------
112% increased Energy Shield
+71 to maximum Energy Shield
+98 to maximum Life
+41% to Cold Resistance
+31 to Intelligence (desecrated)
17% increased Rarity of Items found
--------
Corrupted
""",
)

GRINNING_MASK = (
    """아이템 종류: 투구
아이템 희귀도: 희귀
공포 이마
웃는 가면
--------
회피: 421 (증강)
에너지 보호막: 128 (증강)
--------
요구 사항: 레벨 78, 62 민첩, 62 지능
--------
아이템 레벨: 81
--------
회피 및 에너지 보호막 94% 증가
마나 최대치 +55
번개 저항 +38%
민첩 +29 (제작됨)
--------
거래 불가
""",
    """Item Class: Helmets
Rarity: Rare
공포 이마
Grinning Mask
--------
Evasion Rating: 421 (augmented)
Energy Shield: 128 (augmented)
--------
Requires: Level 78, 62 Dex, 62 Int
--------
Item Level: 81
--------
94% increased Evasion and Energy Shield
+55 to maximum Mana
+38% to Lightning Resistance
+29 to Dexterity (crafted)
""",
)

MORIOR_INVICTUS = (
    """아이템 종류: 갑옷
아이템 희귀도: 고유
모리오르 인빅투스
우수한 예복
--------
방어도: 512 (증강)
회피: 466 (증강)
에너지 보호막: 171 (증강)
--------
요구 사항: 레벨 65, 53 힘, 53 민첩, 53 지능
--------
홈: S S S S
--------
아이템 레벨: 80
--------
방어도, 회피, 에너지 보호막 240% 증가
채운 홈 하나당 최대 생명력 +20
채운 홈 하나당 정신력 +8
--------
죽음은 정복당하지 않는다.
""",
    """Item Class: Body Armours
Rarity: Unique
Morior Invictus
Grand Regalia
--------
Armour: 512 (augmented)
Evasion Rating: 466 (augmented)
Energy Shield: 171 (augmented)
--------
Requires: Level 65, 53 Str, 53 Dex, 53 Int
--------
Sockets: S S S S
--------
Item Level: 80
--------
240% increased Armour, Evasion and Energy Shield
+20 to maximum Life per Socket filled
+8 to Spirit per Socket filled
--------
Flavour text that the parser skips.
""",
)

RYSLATHAS_COIL = (
    """아이템 종류: 허리띠
아이템 희귀도: 고유
리슬라사의 감개
화려한 허리띠
--------
호신부 슬롯: 2
--------
요구 사항: 레벨 31
--------
아이템 레벨: 80
--------
호신부 슬롯 2개 보유 (고정)
--------
생명력 최대치 +86
최소 물리 공격 피해 30% 감폭
""",
    """Item Class: Belts
Rarity: Unique
Ryslatha's Coil
Ornate Belt
--------
Charm Slots: 2
--------
Requires: Level 31
--------
Item Level: 80
--------
Has 2 Charm Slots (implicit)
--------
+86 to maximum Life
30% less minimum Physical Attack Damage
""",
)

COWARDS_LEGACY = (
    """아이템 종류: 허리띠
아이템 희귀도: 고유
겁쟁이의 유물
사슬 허리띠
--------
요구 사항: 레벨 32
--------
아이템 레벨: 79
--------
호신부 슬롯 1개 보유 (고정)
플라스크 충전 소모량 15% 감소 (고정)
--------
힘 +25
절망 저주에 걸림 — 변경이 불가능한 값
낮은 생명력 상태로 간주
""",
    """Item Class: Belts
Rarity: Unique
Coward's Legacy
Mail Belt
--------
Requires: Level 32
--------
Item Level: 79
--------
Has 1 Charm Slot (implicit)
15% reduced Flask Charges used (implicit)
--------
+25 to Strength
You are Cursed with Despair — Unscalable Value
You count as on Low Life
""",
)

ANOINTED_AMULET = (
    """아이템 종류: 목걸이
아이템 희귀도: 희귀
혼돈의 부적
별의 목걸이
--------
요구 사항: 레벨 64
--------
아이템 레벨: 81
--------
속임수의 가면 할당 (향상)
--------
모든 능력치 +12 (고정)
--------
생명력 최대치 +88
정신력 +45
모든 원소 저항 +16%
치명타 피해 보너스 31% 증가
""",
    """Item Class: Amulets
Rarity: Rare
혼돈의 부적
Stellar Amulet
--------
Requires: Level 64
--------
Item Level: 81
--------
Allocates Subterfuge Mask (enchant)
--------
+12 to all Attributes (implicit)
--------
+88 to maximum Life
+45 to Spirit
+16% to all Elemental Resistances
31% increased Critical Damage Bonus
""",
)

EMERALD_JEWEL = (
    """아이템 종류: 주얼
아이템 희귀도: 희귀
맹독 일격
에메랄드
--------
아이템 레벨: 80
--------
단검 사용 시 피해 14% 증가
플레이어가 유발하는 중독의 강도 11% 증가
투사체 속도 8% 증가
--------
패시브 스킬 트리에 할당된 주얼 홈에 놓으십시오. 우클릭으로 홈에서 제거하십시오.
""",
    """Item Class: Jewels
Rarity: Rare
맹독 일격
Emerald
--------
Item Level: 80
--------
14% increased Damage with Daggers
11% increased Magnitude of Poison you inflict
8% increased Projectile Speed
""",
)

ITEMS = {
    "spectral_kris": SPECTRAL_KRIS,
    "plate_piercer": PLATE_PIERCER,
    "crescent_dagger": CRESCENT_DAGGER,
    "ancestral_tiara": ANCESTRAL_TIARA,
    "grinning_mask": GRINNING_MASK,
    "morior_invictus": MORIOR_INVICTUS,
    "ryslathas_coil": RYSLATHAS_COIL,
    "cowards_legacy": COWARDS_LEGACY,
    "anointed_amulet": ANOINTED_AMULET,
    "emerald_jewel": EMERALD_JEWEL,
}


@pytest.fixture
def kakao(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2_REALM", raising=False)
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    config.set_game_realm(GameRealm.KAKAO)
    return tmp_path


def _parsed(text: str, *, full_path: bool):
    return parse_clipboard_item(text, bundle=get_default_bundle() if full_path else None)


def _mods(item) -> dict[str, str]:
    return {mod.raw_text: mod.domain.value for mod in item.mods}


# --- Kakao Games realm -------------------------------------------------------


def test_kakao_init_is_shared_and_defaults_to_korean(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path))
    monkeypatch.delenv("POE2_REALM", raising=False)
    monkeypatch.delenv("POE2BRAIN_LANG", raising=False)
    result = CliRunner().invoke(app, ["init", "kakao", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"game_realm": "kakao", "language": "ko"}
    assert config.get_game_realm() == GameRealm.KAKAO
    status = CliRunner().invoke(app, ["version", "--json"])
    assert json.loads(status.stdout)["game_realm"] == "kakao"

    assert knowledge_tools.poe2_init(GameRealm.INTERNATIONAL)["language"] == "en"
    assert knowledge_tools.poe2_init(GameRealm.KAKAO)["language"] == "ko"


def test_kakao_language_default_yields_to_explicit_choices(kakao, monkeypatch):
    from poe2brain.cli._fast_common import _fast_game_realm, _fast_preferred_lang

    assert (_fast_game_realm(), _fast_preferred_lang()) == ("kakao", "ko")
    config.set_preferred_language("en")
    assert config.get_preferred_language() == _fast_preferred_lang() == "en"
    monkeypatch.setenv("POE2BRAIN_LANG", "ja")
    assert config.get_preferred_language() == _fast_preferred_lang() == "ja"


@pytest.mark.parametrize(
    ("korean", "english"),
    [
        ("레이클라스트의 정복자", LEAGUE),
        ("정복자", LEAGUE),
        ("스탠다드", "Standard"),
        ("하드코어", "Hardcore"),
        ("하코", f"HC {LEAGUE}"),
        ("솔로 자급자족", f"SSF {LEAGUE}"),
        ("자급자족", f"SSF {LEAGUE}"),
        ("소자", f"SSF {LEAGUE}"),
        ("하드코어 솔로 자급자족", f"HC SSF {LEAGUE}"),
        ("하코  소자", f"HC SSF {LEAGUE}"),
    ],
)
def test_korean_league_names(kakao, korean, english):
    assert config.normalize_league_name(korean, base=LEAGUE) == english
    assert config.trade_league(korean) == english


def test_only_the_chinese_realm_is_cut_off_from_international_data(kakao):
    config.require_international("prices")
    config.set_game_realm(GameRealm.CN)
    with pytest.raises(config.RealmUnavailableError):
        config.require_international("prices")


def test_kakao_trade_links(kakao):
    query = {"query": {"type": "Spectral Kris", "stats": []}, "sort": {"price": "asc"}}
    search = link_builder.build_prefilled_trade_url("정복자", query)
    assert search.startswith(f"{KAKAO_SEARCH}?q=")
    exchange = link_builder.build_exchange_trade_url(LEAGUE, query_id="abc123")
    assert exchange == f"{KAKAO_EXCHANGE}/abc123"
    assert trade2_client.build_trade_url(LEAGUE, "abc123") == f"{KAKAO_SEARCH}/abc123"
    assert all(map(link_builder.is_valid_trade2_url, (search, exchange)))
    assert not link_builder.is_valid_trade2_url("https://poe.kakaogames.com/login")

    built = link_builder.build_trade_link(category="weapon.dagger", league=LEAGUE)
    assert built.prefilled_url.startswith(f"{KAKAO_SEARCH}?q=")
    # The realm is read when the link is built, so one long-lived client follows a switch.
    client = trade2_client.Trade2Client()
    assert client.base_url == "https://www.pathofexile.com/api/trade2"
    assert client.web_base_url is None
    client.close()
    config.set_game_realm(GameRealm.INTERNATIONAL)
    assert trade2_client.build_trade_url(LEAGUE, "x").startswith("https://www.pathofexile.com/")
    override = trade2_client.build_trade_url(LEAGUE, "x", web_base_url="https://example.org/t/")
    assert override == "https://example.org/t/Conquerors%20of%20Wraeclast/x"


# --- Korean item text --------------------------------------------------------


@pytest.mark.parametrize("full_path", [False, True], ids=["fast", "full"])
@pytest.mark.parametrize("name", ITEMS)
def test_korean_item_parses_like_its_english_twin(name, full_path):
    korean, english = (_parsed(text, full_path=full_path) for text in ITEMS[name])
    ignored = {"raw_text"}
    assert korean.model_dump(exclude=ignored) == english.model_dump(exclude=ignored)
    assert korean.unrecognized_mods == []
    assert korean.mods or name == "crescent_dagger"
    assert not any(contains_hangul(mod.raw_text) for mod in korean.mods)


@pytest.mark.parametrize("full_path", [False, True], ids=["fast", "full"])
def test_korean_dagger_values(full_path):
    kris = _parsed(SPECTRAL_KRIS[0], full_path=full_path)
    assert (kris.name, kris.base_type, kris.item_class) == (
        "황혼 송곳니",
        "Spectral Kris",
        "Daggers",
    )
    assert kris.physical_dps == pytest.approx((138 + 314) / 2 * 1.75, abs=0.01)
    assert (kris.critical_hit_chance, kris.quality, kris.rune_sockets) == (22.8, 20, 1)
    assert (kris.requirements.level, kris.requirements.dexterity) == (76, 96)
    assert kris.fractured
    assert _mods(kris)["52% increased Critical Hit Chance"] == "fractured"

    piercer = _parsed(PLATE_PIERCER[0], full_path=full_path)
    assert piercer.base_type == "Plate Piercer"
    assert piercer.physical_dps == pytest.approx((156 + 296) / 2 * 2.23, abs=0.01)
    assert piercer.requirements.model_dump() == {
        "level": 75,
        "strength": 0,
        "dexterity": 94,
        "intelligence": 74,
    }
    assert piercer.socketed_runes == ["Fenumus' Rune of Agony"]
    assert _mods(piercer) == {
        "Gain 13% of Damage as Extra Chaos Damage": "rune",
        "Ambushing Hits with this weapon Break 1780 Armour": "implicit",
        "Adds 26 to 45 Physical Damage": "explicit",
        "162% increased Physical Damage": "explicit",
        "38% increased Critical Hit Chance": "fractured",
        "24% increased Attack Speed": "desecrated",
    }
    crit = next(mod for mod in piercer.mods if mod.domain.value == "fractured")
    assert (crit.affix_name, crit.display_tier, crit.tags) == (
        "of Destruction",
        1,
        ["Attack", "Critical"],
    )
    assert all(mod.trade_stat_ids for mod in piercer.mods)

    crescent = _parsed(CRESCENT_DAGGER[0], full_path=full_path)
    assert (crescent.base_type, crescent.rune_sockets) == ("Crescent Dagger", 3)


@pytest.mark.parametrize("full_path", [False, True], ids=["fast", "full"])
def test_korean_armour_and_accessory_values(full_path):
    tiara = _parsed(ANCESTRAL_TIARA[0], full_path=full_path)
    assert (tiara.base_type, tiara.energy_shield, tiara.corrupted) == ("Ancestral Tiara", 412, True)
    assert _mods(tiara)["+31 to Intelligence"] == "desecrated"
    mask = _parsed(GRINNING_MASK[0], full_path=full_path)
    assert (mask.base_type, mask.evasion, mask.energy_shield) == ("Grinning Mask", 421, 128)

    uniques = {
        "Morior Invictus": (MORIOR_INVICTUS, "Grand Regalia"),
        "Ryslatha's Coil": (RYSLATHAS_COIL, "Ornate Belt"),
        "Coward's Legacy": (COWARDS_LEGACY, "Mail Belt"),
    }
    for name, (texts, base) in uniques.items():
        item = _parsed(texts[0], full_path=full_path)
        assert (item.rarity.value, item.name, item.base_type) == ("unique", name, base)
    belt = _parsed(COWARDS_LEGACY[0], full_path=full_path)
    assert _mods(belt)["Has 1 Charm Slot"] == "implicit"
    assert next(m for m in belt.mods if "Despair" in m.raw_text).unscalable

    amulet = _parsed(ANOINTED_AMULET[0], full_path=full_path)
    assert _mods(amulet)["Allocates Subterfuge Mask"] == "enchant"
    jewel = _parsed(EMERALD_JEWEL[0], full_path=full_path)
    assert (jewel.base_type, len(jewel.mods)) == ("Emerald", 3)


@pytest.mark.parametrize(
    ("korean", "english"),
    [
        ("결속: 기절 한계치 25% 증가", "Bonded: 25% increased Stun Threshold"),
        ("결속됨: 기절 한계치 25% 증가", "Bonded: 25% increased Stun Threshold"),
        ("할당: 기만의 가면", "Allocates Subterfuge Mask"),
        ("할당 기만의 가면 (인챈트)", "Allocates Subterfuge Mask (enchant)"),
        ("[Physical|물리] 피해 10 - 20 추가", "Adds 10 to 20 Physical Damage"),
        ("물리 피해 10-20 추가 (룬)", "Adds 10 to 20 Physical Damage (rune)"),
        ("생명력 최대치 -30", "-30 to maximum Life"),
        ("최소 물리 공격 피해 30% 감폭", "30% less minimum Physical Attack Damage"),
        ("투사체 속도 12% 감소", "12% reduced Projectile Speed"),
        ("요구사항의 25%를 민첩으로 전환", "Convert 25% of Requirements to Dexterity"),
        (
            "최근 4초 이내 기절하지 않은 경우 기절 한계치 17% 증가",
            "17% increased Stun Threshold if you haven't been Stunned Recently",
        ),
        (
            "효과가 종료되면 현재 룬 수호의 10%를 상실하고\n4초 동안 상실량의 50%를 가호로 획득",
            None,
        ),
        ("스킬 부여: 18레벨 낙뢰", "Grants Skill: Level 18 Lightning Bolt"),
        ("번역표에 없는 새로운 옵션 5% 증가", "번역표에 없는 새로운 옵션 5% 증가"),
        ("+5 to Strength", "+5 to Strength"),
    ],
)
def test_korean_modifier_wording(korean, english):
    if english is None:
        # Values that change places between the languages stay with their own unit.
        text = f"아이템 종류: 단검\n아이템 희귀도: 일반\n초승달 단검\n--------\n{korean}"
        assert normalize_ko_item_clipboard(text).endswith(
            "Lose 10% of current Runic Ward when Effect ends to gain\n"
            "50% of that amount as Guard for 4 seconds"
        )
        return
    assert canonical_ko_modifier(korean) == english
    assert canonical_item_modifier(korean) == english


@pytest.mark.parametrize(
    ("tag", "domain"),
    [
        ("고정", "implicit"),
        ("분열", "fractured"),
        ("분열됨", "fractured"),
        ("훼손", "desecrated"),
        ("훼손됨", "desecrated"),
        ("모독", "desecrated"),
        ("모독됨", "desecrated"),
        ("제작", "crafted"),
        ("제작됨", "crafted"),
        ("룬", "rune"),
        ("향상", "enchant"),
        ("타락 향상", "enchant"),
        ("인챈트", "enchant"),
    ],
)
def test_korean_domain_tags(tag, domain):
    assert canonical_ko_modifier(f"힘 +10 ({tag})") == f"+10 to Strength ({domain})"


def test_weapon_and_jewellery_leech_use_their_own_stats():
    line = "물리 공격 피해의 5%를 생명력으로 흡수"
    head = "아이템 희귀도: 희귀\n이름\n"
    dagger = normalize_ko_item_clipboard(f"아이템 종류: 단검\n{head}영체 크리스\n--------\n{line}")
    ring = normalize_ko_item_clipboard(f"아이템 종류: 반지\n{head}반지\n--------\n{line}")
    assert dagger.endswith("Leeches 5% of Physical Damage as Life")
    assert ring.endswith("Leech 5% of Physical Attack Damage as Life")


@pytest.mark.parametrize(
    ("header", "english"),
    [
        ("{ 접미어 속성 부여 }", "{ Suffix Modifier }"),
        ("{ 고유 속성 부여 — 생명력 }", "{ Unique Modifier — Life }"),
        ("{ 훼손된 접두어 속성 부여 }", "{ Desecrated Prefix Modifier }"),
        ("{ 제작된 접두어 속성 부여 }", "{ Crafted Prefix Modifier }"),
        ("{ 타락 향상 }", "{ Corruption Enhancement }"),
        (
            '{ 접두어 속성 부여 "없는이름" (등급: 3) — 냉기 — 20% 증가 }',
            '{ Prefix Modifier "없는이름" (Tier: 3) — Cold — 20% Increased }',
        ),
    ],
)
def test_korean_advanced_headers(header, english):
    text = f"아이템 종류: 단검\n아이템 희귀도: 일반\n초승달 단검\n--------\n{header}\n힘 +1"
    assert normalize_ko_item_clipboard(text).splitlines()[-2:] == [english, "+1 to Strength"]


@pytest.mark.parametrize(
    ("flag", "field"),
    [
        ("타락", "corrupted"),
        ("두 번 타락", "corrupted"),
        ("축성", "sanctified"),
        ("복제", "mirrored"),
        ("분열된 아이템", "fractured"),
    ],
)
def test_korean_flags(flag, field):
    text = f"아이템 종류: 단검\n아이템 희귀도: 일반\n상급 초승달 단검\n--------\n{flag}"
    item = parse_clipboard_item(text)
    assert getattr(item, field)
    assert item.base_type == "Crescent Dagger"


def test_korean_nameplates_and_other_item_kinds():
    head = "아이템 종류: {}\n아이템 희귀도: {}\n{}\n--------\n"
    unidentified = parse_clipboard_item(
        head.format("투구", "희귀", "상급 웃는 가면") + "아이템 레벨: 80\n--------\n미확인"
    )
    assert (unidentified.base_type, unidentified.identified) == ("Grinning Mask", False)
    magic = parse_clipboard_item(
        head.format("단검", "마법", "번뜩이는 초승달 단검 - 파괴") + "아이템 레벨: 80"
    )
    assert magic.name == "Gleaming Crescent Dagger of Destruction"
    assert magic.base_type == "Crescent Dagger"
    currency = parse_clipboard_item(
        head.format("중첩 가능 화폐", "화폐", "신성한 오브") + "중첩 개수: 3/10"
    )
    assert (currency.base_type, currency.item_class) == ("Divine Orb", "Stackable Currency")
    gem = parse_clipboard_item(
        head.format("스킬 젬", "젬", "화염구") + "레벨: 19 (최대)\n퀄리티: +20% (증강)"
    )
    assert (gem.name, gem.gem_level, gem.quality) == ("Fireball", 19, 20)
    waystone = parse_clipboard_item(
        head.format("경로석", "일반", "경로석 (15등급)")
        + "경로석 등급: 15\n부활 횟수: 5\n경로석 출현 확률: +40%\n아이템 희귀도: +20%"
    )
    assert (waystone.waystone_tier, waystone.waystone_revives) == (15, 5)
    assert waystone.waystone_drop_chance_pct == 40

    assert canonical_item_names("모리오르 인빅투스", "우수한 예복", "unique") == (
        "Morior Invictus",
        "Grand Regalia",
    )
    assert canonical_item_names("황혼 송곳니", "영체 크리스", "rare")[0] == "황혼 송곳니"


def test_unknown_korean_modifier_is_reported_not_hidden():
    text = SPECTRAL_KRIS[0].replace("정확도 +110", "번역표에 없는 옵션 +110")
    for full_path in (False, True):
        item = _parsed(text, full_path=full_path)
        assert item.unrecognized_mods == ["번역표에 없는 옵션 +110"]
    row = parse_trade_text(text)[0]
    assert "번역표에 없는 옵션" in row["error"]


def test_korean_text_reaches_every_item_entry_point():
    from poe2brain.knowledge.tablet.inspect import inspect_tablet
    from poe2brain.pob.cn import normalize_item_text_for_pob2

    dump = f"{SPECTRAL_KRIS[0]}\n{GRINNING_MASK[0]}"
    assert len(split_multi_item_clipboard_dump(dump)) == 2
    offers = parse_trade_text(f"{SPECTRAL_KRIS[0]}\n메모: ~b/o 5 divine")
    assert offers[0]["error"] is None
    assert (offers[0]["price_amount"], offers[0]["price_currency"]) == (5.0, "divine")
    assert offers[0]["base_type"] == "Spectral Kris"
    pob_text = normalize_item_text_for_pob2(SPECTRAL_KRIS[0])
    assert "Spectral Kris" in pob_text and "162% increased Physical Damage" in pob_text
    tablet = inspect_tablet(
        item_text="아이템 종류: 서판\n아이템 희귀도: 일반\n균열 서판\n--------\n아이템 레벨: 80"
    )
    assert tablet.tablet_base == inspect_tablet("breach").tablet_base == "Breach Tablet"
    assert tablet.item_evaluation is not None


# --- Data pack ---------------------------------------------------------------


def test_data_pack_is_complete_and_deterministic():
    path = BUNDLED_DATA_DIR / "ko_clipboard_pack.json.gz"
    raw = path.read_bytes()
    assert raw[4:8] == b"\0\0\0\0", "a gzip timestamp would change the file on every sync"
    pack = json.loads(gzip.decompress(raw))
    assert pack["meta"]["template_count"] == len(pack["ko_mod_templates"]) > 5000
    assert pack["meta"]["entity_count"] == len(pack["ko_to_en_items"]["all"]) > 8000
    assert set(pack["ko_to_en_items"]) >= {
        "base_item", "unique", "augment", "gem", "passive", "all",
    }  # fmt: skip
    license_text = (BUNDLED_DATA_DIR / "ee2/LICENSE.Exiled-Exchange-2-ko").read_text("utf-8")
    assert pack["meta"]["commit"] in license_text and "MIT License" in license_text


def test_every_korean_template_leads_to_a_known_english_stat():
    bundle = get_default_bundle()
    known = {" ".join(text.split()) for text in bundle.stat_by_match_str}
    pack = load_ko_clipboard_pack()
    for table in ("ko_mod_templates", "ko_mod_templates_weapon", "ko_mod_templates_by_value"):
        for korean, english in pack[table].items():
            plain = " ".join(re.sub(r"\{\d\}", "", english).split())
            if "\n" in english or plain in known:
                continue
            # Single lines cut from a multi-line modifier are the only other source.
            assert any(plain in text for text in known), (korean, english)


@pytest.mark.parametrize(
    "korean",
    "단검 투구 갑옷 장갑 장화 목걸이 반지 허리띠 주얼 호신부 생명력|플라스크 마나|플라스크 "
    "경로석 스킬|젬 보조|젬 정신력|젬 화폐 룬 영혼|핵 징조 활 석궁 마법봉 지팡이 육척봉 창 "
    "셉터 방패 버클러 집중구 화살통 한손|철퇴 양손|철퇴 유물 서판".split(),
)
def test_korean_item_classes(korean):
    classes = load_ko_clipboard_pack()["ko_item_classes"]
    assert classes[korean.replace("|", "")] in ITEM_CLASS_TO_CATEGORY


# --- CLI, MCP and fork identity ----------------------------------------------


def _cli(*args: str, cache_dir, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "poe2brain.cli", *args],
        capture_output=True,
        encoding="utf-8",
        env={
            **os.environ,
            "POE2BRAIN_CACHE_DIR": str(cache_dir),
            "POE2BRAIN_NO_UPDATE_CHECK": "1",
            "PYTHONIOENCODING": "utf-8",
            **env,
        },
        timeout=120,
    )


@pytest.mark.parametrize("realm", ["international", "kakao"])
def test_cli_parses_a_korean_file(tmp_path, realm):
    # English output takes the stdlib fast path. Korean output needs the full CLI.
    fixture = tmp_path / "item.txt"
    fixture.write_text(PLATE_PIERCER[0], encoding="utf-8")
    result = _cli(
        "trade", "parse", "--file", str(fixture), "--json", "--full",
        cache_dir=tmp_path / "cache", POE2_REALM=realm,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["base_type"] == "Plate Piercer"
    assert data["physical_dps"] == pytest.approx(503.98, abs=0.01)
    assert data["unrecognized_mods"] == []
    assert "Plate Piercer" in data["pob_item_text"]


def test_clipboard_option_reads_the_system_clipboard(kakao, monkeypatch):
    from poe2brain.cli import _system_clipboard
    from poe2brain.cli._fast_trade import try_fast_trade

    monkeypatch.setattr(_system_clipboard, "read_system_clipboard", lambda: SPECTRAL_KRIS[0])
    result = CliRunner().invoke(app, ["trade", "parse", "--clipboard", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["base_type"] == "Spectral Kris"
    both = CliRunner().invoke(app, ["trade", "parse", "--clipboard", "--text", "x", "--json"])
    assert both.exit_code == 1

    seen = []
    monkeypatch.setattr(
        "poe2brain.mcp.trade_tools.execute_price_check",
        lambda text, **_: seen.append(text) or {"distribution": {}},
    )
    CliRunner().invoke(app, ["trade", "check", "--clipboard", "--json"])
    assert seen == [SPECTRAL_KRIS[0]]

    config.set_preferred_language("en")
    assert try_fast_trade(["trade", "parse", "--clipboard", "--json"]) == 0


def test_clipboard_reader_decodes_utf8_and_rejects_empty_text(monkeypatch):
    from poe2brain.cli import _system_clipboard

    def fake_run(command, **kwargs):
        assert command == _system_clipboard._clipboard_command()
        return subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.setattr(_system_clipboard, "_clipboard_command", lambda: ["clipboard"])
    monkeypatch.setattr(_system_clipboard.subprocess, "run", fake_run)
    output = "\ufeff아이템 종류: 단검\r\n아이템 희귀도: 희귀\r\n".encode()
    assert _system_clipboard.read_system_clipboard() == "아이템 종류: 단검\n아이템 희귀도: 희귀\n"
    output = b"\r\n"
    with pytest.raises(ValueError, match="no text"):
        _system_clipboard.read_system_clipboard()


def test_fork_identity_and_attribution(tmp_path):
    label = f"poe2-kakao-coach (fork of poe2brain {poe2brain.__version__})"
    credit = "Based on poe2brain by lifan-builds (https://github.com/lifan-builds/poe2brain)"
    assert poe2brain.ATTRIBUTION == credit
    assert poe2brain.FORK_NAME == "poe2-kakao-coach"
    fast = _cli("--version", cache_dir=tmp_path)
    assert fast.stdout.splitlines()[:2] == [label, credit]
    full = CliRunner().invoke(app, ["--version"])
    assert full.stdout.splitlines()[:2] == [label, credit]
    version = CliRunner().invoke(app, ["version"], env={"COLUMNS": "200"})
    assert "poe2-kakao-coach" in version.stdout and credit in version.stdout
    assert config.USER_AGENT.startswith("poe2-kakao-coach/")
    assert "Based on poe2brain" in config.USER_AGENT

    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert project["name"] == "poe2-kakao-coach"
    assert project["scripts"]["poe2-kakao"] == "poe2brain.cli:main"
    assert project["scripts"]["poe2-kakao-mcp"] == "poe2brain.mcp:main"
    for name in ("README.md", "README_KO.md"):
        text = (REPO_ROOT / name).read_text("utf-8")
        assert credit in text and "hero-banner" not in text


@pytest.mark.parametrize("profile", ["core", "full"])
def test_mcp_handshake_names_the_fork_and_credits_upstream(profile):
    server = common.get_mcp_server(profile)
    assert server.name == "poe2-kakao-coach"
    assert server.instructions.startswith("Based on poe2brain by lifan-builds")
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    result = subprocess.run(
        [sys.executable, "-c", "from poe2brain.mcp import main; main()", "--profile", profile],
        input=json.dumps(request) + "\n",
        capture_output=True,
        encoding="utf-8",
        timeout=120,
    )
    hello = json.loads(result.stdout.splitlines()[0])["result"]
    assert hello["serverInfo"]["name"] == "poe2-kakao-coach"
    assert hello["instructions"].startswith("Based on poe2brain by lifan-builds")
