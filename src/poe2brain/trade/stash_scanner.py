# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Find the valuable Rares in a public stash or in items the player copies by hand.

Stage 1 scores every item locally. Only the best candidates reach Stage 2, which asks the
official Trade2 API for comparable listings. Public tabs come from an account search. Private
tabs come from the player's own Ctrl+C. There is no session cookie, input automation or memory
access.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
from pydantic import Field

from poe2brain.config import DEFAULT_LEAGUE, normalize_league_name
from poe2brain.http import BrowserVerificationRequired, TradeRateLimited
from poe2brain.models.common import AffixSide, Poe2Model
from poe2brain.models.items import EXPLICIT_DOMAINS, ItemRarity, ModDomain, ParsedItem
from poe2brain.models.trade import PriceCheckResult
from poe2brain.trade.advisor import DumpTriageBucket, TradeAdvisor
from poe2brain.trade.clipboard import ITEM_CLASS_TO_CATEGORY
from poe2brain.trade.ee2_bundle import EE2Bundle, get_default_bundle
from poe2brain.trade.item_parser import (
    extract_socketed_rune_names,
    extract_stack_size,
    extract_unrevealed_desecrated_sides,
    parse_clipboard_item,
    parsed_item_to_pob2_text,
    resolve_trade_category,
    split_multi_item_clipboard_dump,
    strip_wiki_markup,
)
from poe2brain.trade.price_plan import (
    ScoredItemMod,
    _classify_resist_contribution,
    _is_weapon_local_damage_mod,
    score_item_mods,
)
from poe2brain.trade.stat_matcher import match_item_trade_mods
from poe2brain.trade.trade2_client import (
    TRADE2_MAX_FETCH_BATCH,
    Trade2Client,
    format_parsed_item_for_pob2,
    parse_fetch_item,
    summarize_price_check,
)

if TYPE_CHECKING:
    from poe2brain.pob.service import BuildService

StashScanBucket = Literal["jackpot_underpriced", DumpTriageBucket]

DEFAULT_MIN_LOCAL_SCORE = 45.0
DEFAULT_TOP_N = 15
DEFAULT_MAX_FETCH = 50
DEFAULT_MIN_EXALTED = 20.0
UNDERPRICED_RATIO = 2.5
BUILD_SCAN_SLOT = "stash_scan"
# A swap that gains one side but loses this much of the other is not an upgrade.
CATASTROPHIC_LOSS_PCT = -10.0


class StashItem(Poe2Model):
    """One item with its stash position and asking price. `parsed_item.raw_text` is Ctrl+C text."""

    source: Literal["public_stash", "clipboard"] = "clipboard"
    listing_id: str | None = None
    account_name: str | None = None
    stash_name: str | None = None
    stash_x: int | None = None
    stash_y: int | None = None
    indexed_at: str | None = None
    listed_price_amount: float | None = None
    listed_price_currency: str | None = None
    listed_price_exalted: float | None = None
    stack_size: int = 1
    parsed_item: ParsedItem
    raw_text: str
    pob_item_text: str


class StashFetchResult(Poe2Model):
    account: str
    league: str = DEFAULT_LEAGUE
    search_url: str | None = None
    total_listings: int = 0
    fetched_count: int = 0
    items: list[StashItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class LocalRareScore(Poe2Model):
    local_score: float = Field(ge=0.0, le=100.0)
    score_reasons: list[str] = Field(default_factory=list)
    top_driver_count: int = 0


class CulledStashItem(Poe2Model):
    item_label: str
    stash_name: str | None = None
    stash_x: int | None = None
    stash_y: int | None = None
    local_score: float


class StashScanEntry(Poe2Model):
    rank: int = 0
    item_label: str
    base_type: str
    item_class: str | None = None
    rarity: ItemRarity
    item_level: int | None = None
    stack_size: int = 1
    listing_id: str | None = None
    stash_name: str | None = None
    stash_x: int | None = None
    stash_y: int | None = None
    indexed_at: str | None = None
    listed_price_amount: float | None = None
    listed_price_currency: str | None = None
    listed_price_exalted: float | None = None

    local_score: float
    score_reasons: list[str] = Field(default_factory=list)
    open_prefixes: int = 0
    open_suffixes: int = 0

    live_priced: bool = False
    estimated_exalted: float | None = None
    estimated_divine: float | None = None
    securable_min_exalted: float | None = None
    comparable_count: int = 0
    trade_url: str | None = None
    underpriced_alert: bool = False
    fixer_warnings: list[str] = Field(default_factory=list)

    build_dps_pct: float | None = None
    build_ehp_pct: float | None = None
    is_build_upgrade: bool = False
    build_note: str | None = None

    bucket: StashScanBucket
    recommended_next_step: str
    rationale: str
    pob_item_text: str


class StashScanReport(Poe2Model):
    league: str = DEFAULT_LEAGUE
    account: str | None = None
    tab: str | None = None
    search_url: str | None = None
    live_trade: bool = True
    rares_only: bool = True
    min_exalted: float = DEFAULT_MIN_EXALTED
    min_local_score: float = DEFAULT_MIN_LOCAL_SCORE
    total_listings: int = 0
    fetched_count: int = 0
    scanned_count: int = 0
    skipped_count: int = 0
    live_priced_count: int = 0
    retry_after_seconds: int | None = None
    counts_by_bucket: dict[str, int] = Field(default_factory=dict)
    entries: list[StashScanEntry] = Field(default_factory=list)
    culled: list[CulledStashItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------------------
# Trade2 fetch entries
# --------------------------------------------------------------------------------------

_FRAME_TYPE_RARITY = {4: "Gem", 5: "Currency", 6: "Divination Card"}
_CATEGORY_TO_ITEM_CLASS: dict[str, str] = {}
for _class_name, (_, _category) in ITEM_CLASS_TO_CATEGORY.items():
    if _category:
        _CATEGORY_TO_ITEM_CLASS.setdefault(_category, _class_name)

_DOMAIN_SUFFIX = {
    ModDomain.ENCHANT: " (enchant)",
    ModDomain.CORRUPTED: " (enchant)",
    ModDomain.RUNE: " (rune)",
    ModDomain.IMPLICIT: " (implicit)",
    ModDomain.FRACTURED: " (fractured)",
    ModDomain.DESECRATED: " (desecrated)",
    ModDomain.CRAFTED: " (crafted)",
}
_SECTION_ORDER: tuple[tuple[ModDomain, ...], ...] = (
    (ModDomain.ENCHANT, ModDomain.CORRUPTED),
    (ModDomain.RUNE,),
    (ModDomain.IMPLICIT, ModDomain.SKILL),
    (ModDomain.FRACTURED, ModDomain.EXPLICIT, ModDomain.DESECRATED, ModDomain.CRAFTED),
)


def _with_rarity(item_obj: Mapping[str, Any]) -> dict[str, Any]:
    """`parse_fetch_item` reads a missing rarity as Rare, so name stackables explicitly."""
    item = dict(item_obj)
    if not item.get("rarity"):
        frame = item.get("frameTypeId") or _FRAME_TYPE_RARITY.get(item.get("frameType") or 0)
        if not frame and (item.get("maxStackSize") or item.get("stackSize") or 1) > 1:
            frame = "Currency"
        if frame:
            item["rarity"] = str(frame)
    if str(item.get("rarity") or "").lower() in ("divination card", "divinationcard"):
        item["rarity"] = "Currency"
    return item


def _property_lines(item_obj: Mapping[str, Any]) -> list[str]:
    lines = []
    for prop in item_obj.get("properties") or []:
        if not isinstance(prop, Mapping):
            continue
        name = strip_wiki_markup(str(prop.get("name") or "")).strip()
        values = [str(v[0]) for v in prop.get("values") or [] if isinstance(v, Sequence) and v]
        if name and values:
            lines.append(f"{name}: {strip_wiki_markup(', '.join(values))}")
    return lines


def fetch_item_to_clipboard_text(
    parsed: ParsedItem, item_obj: Mapping[str, Any], *, bundle: EE2Bundle | None = None
) -> str:
    """Write a Trade2 item the way the English client copies it.

    `TradeAdvisor.price_check_item` parses Ctrl+C text. PoB2 text has no sections, so its
    modifiers would be lost and every item would be priced as a blank base.
    """
    rarity = {"divination card": "Currency"}.get(parsed.rarity.value, parsed.rarity.value.title())
    category = _category(parsed, bundle or get_default_bundle())
    item_class = (
        parsed.item_class
        if parsed.item_class in ITEM_CLASS_TO_CATEGORY
        else _CATEGORY_TO_ITEM_CLASS.get(category)
    )
    if item_class is None and parsed.rarity == ItemRarity.CURRENCY:
        item_class = "Stackable Currency"

    head = [f"Item Class: {item_class}"] if item_class else []
    head.append(f"Rarity: {rarity}")
    type_line = strip_wiki_markup(str(item_obj.get("typeLine") or "")).strip()
    if parsed.rarity == ItemRarity.MAGIC and parsed.identified and type_line:
        head.append(type_line)
        if type_line != parsed.base_type:
            head.append(parsed.base_type)
    elif parsed.name and parsed.name != parsed.base_type:
        head += [parsed.name, parsed.base_type]
    else:
        head.append(parsed.base_type)
    sections = [head]

    req = parsed.requirements
    needs = [f"Level {req.level}"] if req.level else []
    needs += [
        f"{value} {label}"
        for value, label in (
            (req.strength, "Str"),
            (req.dexterity, "Dex"),
            (req.intelligence, "Int"),
        )
        if value
    ]
    # Item Level shares the property section. The parser then never reads an unknown
    # property as a modifier.
    facts = _property_lines(item_obj)
    if parsed.item_level:
        facts.append(f"Item Level: {parsed.item_level}")
    if parsed.rarity == ItemRarity.CURRENCY:
        facts = [f"Stack Size: {int(item_obj.get('stackSize') or 1)}"]
    if parsed.rarity == ItemRarity.GEM and parsed.gem_sockets:
        facts.append(f"Sockets: {parsed.gem_sockets}")
    sections.append(facts)
    if needs:
        sections.append(["Requires: " + ", ".join(needs)])
    if parsed.rune_sockets:
        sections.append(["Sockets: " + " ".join(["S"] * parsed.rune_sockets)])

    for domains in _SECTION_ORDER:
        lines = [
            line + _DOMAIN_SUFFIX.get(mod.domain, "")
            for mod in parsed.mods
            if mod.domain in domains
            for line in mod.raw_text.splitlines()
        ]
        if ModDomain.EXPLICIT in domains:
            lines += [
                f"Desecrated {side.value.title()}"
                for side in parsed.veiled_sides
                if side in (AffixSide.PREFIX, AffixSide.SUFFIX)
            ]
        sections.append(lines)

    _, runes = extract_socketed_rune_names(item_obj, parsed.rune_sockets)
    sections.append([f"Rune: {name}" for name in runes if name != "None"])
    if not parsed.identified:
        sections.append(["Unidentified"])
    if item_obj.get("doubleCorrupted"):
        sections.append(["Twice Corrupted"])
    elif parsed.corrupted:
        sections.append(["Corrupted"])
    for flag, label in (
        (parsed.sanctified, "Sanctified"),
        (parsed.mirrored, "Mirrored"),
        (parsed.fractured, "Fractured Item"),
        (str(item_obj.get("rarity") or "").lower() == "uniquefoil", "Foil Unique"),
    ):
        if flag:
            sections.append([label])
    return "\n--------\n".join("\n".join(lines) for lines in sections if lines)


def _to_int(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def parse_stash_entry(
    entry: Mapping[str, Any],
    *,
    client: Trade2Client,
    league: str = DEFAULT_LEAGUE,
    bundle: EE2Bundle | None = None,
) -> StashItem | None:
    """Read one raw `/api/trade2/fetch` row. An item without a price is kept."""
    listing, item_obj = entry.get("listing"), entry.get("item")
    if not isinstance(listing, Mapping) or not isinstance(item_obj, Mapping):
        return None
    item_obj = _with_rarity(item_obj)
    parsed = parse_fetch_item(item_obj)
    pob_text = format_parsed_item_for_pob2(parsed, item_obj=item_obj)
    parsed.raw_text = fetch_item_to_clipboard_text(parsed, item_obj, bundle=bundle)

    account = listing.get("account")
    account = account if isinstance(account, Mapping) else {}
    name = str(account.get("name") or "").strip()
    discriminator = str(account.get("discriminator") or "").strip()
    if name and discriminator and "#" not in name:
        name = f"{name}#{discriminator}"
    stash = listing.get("stash")
    stash = stash if isinstance(stash, Mapping) else {}

    price = listing.get("price")
    price = price if isinstance(price, Mapping) else {}
    amount = price.get("amount")
    amount = float(amount) if isinstance(amount, (int, float)) and amount > 0 else None
    currency = str(price.get("currency") or "").strip().lower() or None
    exalted = None
    if amount is not None and currency == "exalted":
        exalted = amount
    elif amount is not None and currency:
        # Reuse the client's currency table and conversion for every other currency.
        priced = client.parse_listing(entry, league=league)
        exalted = priced.price_exalted if priced is not None else None

    return StashItem(
        source="public_stash",
        listing_id=str(entry.get("id") or item_obj.get("id") or "") or None,
        account_name=name or None,
        stash_name=str(stash["name"]) if stash.get("name") else None,
        stash_x=_to_int(stash.get("x")),
        stash_y=_to_int(stash.get("y")),
        indexed_at=str(listing["indexed"]) if listing.get("indexed") else None,
        listed_price_amount=amount,
        listed_price_currency=currency if amount is not None else None,
        listed_price_exalted=exalted,
        stack_size=max(1, _to_int(item_obj.get("stackSize")) or 1),
        parsed_item=parsed,
        raw_text=pob_text,
        pob_item_text=pob_text,
    )


def build_account_stash_query(
    account: str, *, sale_type: str = "any", rarity: str | None = None
) -> dict[str, Any]:
    from poe2brain.trade.link_builder import VALID_SALE_TYPE_OPTIONS

    if not account.strip():
        raise ValueError("Give the account name, for example AccountName#1234.")
    if sale_type not in VALID_SALE_TYPE_OPTIONS:
        raise ValueError(
            f"Invalid sale_type {sale_type!r}; expected one of {sorted(VALID_SALE_TYPE_OPTIONS)}"
        )
    filters: dict[str, Any] = {
        "trade_filters": {
            "filters": {"account": {"input": account.strip()}, "sale_type": {"option": sale_type}}
        }
    }
    if rarity:
        filters["type_filters"] = {"filters": {"rarity": {"option": rarity}}}
    return {
        "query": {
            "status": {"option": "any"},
            "stats": [{"type": "and", "filters": []}],
            "filters": filters,
        },
        "sort": {"indexed": "desc"},
    }


def fetch_account_stash_items(
    account: str,
    *,
    client: Trade2Client,
    league: str = DEFAULT_LEAGUE,
    tab: str | None = None,
    rares_only: bool = True,
    max_fetch: int = DEFAULT_MAX_FETCH,
    sale_type: str = "any",
    bundle: EE2Bundle | None = None,
) -> StashFetchResult:
    """Read an account's public tabs through the official trade search, priced or not."""
    if max_fetch < 1:
        raise ValueError("max_fetch must be at least 1.")
    bundle = bundle or get_default_bundle()
    league = normalize_league_name(league)
    query = build_account_stash_query(account, sale_type=sale_type)
    found = client.search(query, league=league, status_option="any")
    ids = [(item_id, found.id) for item_id in found.result]
    notes: list[str] = []
    if rares_only and found.total > max_fetch:
        # Currency can fill the first page of a large stash. Put the Rares in front.
        rares = client.search(
            build_account_stash_query(account, sale_type=sale_type, rarity="rare"),
            league=league,
            status_option="any",
        )
        ids = [(item_id, rares.id) for item_id in rares.result] + ids
    query_of = {item_id: query_id for item_id, query_id in reversed(ids)}
    wanted = list(dict.fromkeys(item_id for item_id, _ in ids))[:max_fetch]

    rows: list[dict[str, Any]] = []
    for query_id in dict.fromkeys(query_of[item_id] for item_id in wanted):
        batch = [item_id for item_id in wanted if query_of[item_id] == query_id]
        for start in range(0, len(batch), TRADE2_MAX_FETCH_BATCH):
            rows += client.fetch(
                batch[start : start + TRADE2_MAX_FETCH_BATCH],
                query_id=query_id,
                browser_url=found.trade_url,
            )

    parsed = [
        item
        for row in rows
        if (item := parse_stash_entry(row, client=client, league=league, bundle=bundle))
    ]
    kept = parsed
    if tab:
        needle = tab.casefold()
        kept = [item for item in kept if needle in (item.stash_name or "").casefold()]
        if parsed and not kept:
            seen = sorted({item.stash_name for item in parsed if item.stash_name})
            notes.append(f"No fetched item is in a tab matching {tab!r}. Tabs seen: {seen}.")
    if rares_only:
        kept = [item for item in kept if rare_scan_skip_reason(item.parsed_item, bundle) is None]
    if found.total > len(wanted):
        notes.append(
            f"Read {len(wanted)} of {found.total} public listings. Raise max_fetch to read more; "
            "one trade search returns at most 100."
        )
    if not found.total:
        notes.append(
            "No public listing found. Check the account name with its #1234 suffix, the league, "
            "and that the tab is public. Use `poe2 trade stash collect` for a private tab."
        )
    return StashFetchResult(
        account=account.strip(),
        league=league,
        search_url=found.trade_url,
        total_listings=found.total,
        fetched_count=len(parsed),
        items=kept,
        notes=notes,
    )


def stash_item_from_clipboard(raw_text: str, *, bundle: EE2Bundle | None = None) -> StashItem:
    parsed = parse_clipboard_item(raw_text, bundle=bundle or get_default_bundle())
    return StashItem(
        stack_size=extract_stack_size(parsed.raw_text)[0],
        parsed_item=parsed,
        raw_text=raw_text,
        pob_item_text=parsed_item_to_pob2_text(parsed),
    )


def stash_items_from_dump(
    text: str, *, bundle: EE2Bundle | None = None
) -> tuple[list[StashItem], list[str]]:
    """Split a saved dump. Report a block that cannot be read instead of failing the scan."""
    items, notes = [], []
    for index, block in enumerate(split_multi_item_clipboard_dump(text), start=1):
        try:
            items.append(stash_item_from_clipboard(block, bundle=bundle))
        except ValueError as exc:
            notes.append(f"Item {index} in the dump could not be read: {exc}")
    return items, notes


# --------------------------------------------------------------------------------------
# Stage 1: local score
# --------------------------------------------------------------------------------------

_CRAFTABLE_PREFIXES = ("armour.", "weapon.", "accessory.", "jewel")
_ONE_HAND_DPS = (200.0, 420.0)
_TWO_HAND_DPS = (300.0, 650.0)
_MARTIAL_DPS_RANGE = {
    **dict.fromkeys(
        (
            "weapon.claw",
            "weapon.dagger",
            "weapon.runedagger",
            "weapon.spear",
            "weapon.flail",
            "weapon.onemace",
            "weapon.onesword",
            "weapon.oneaxe",
        ),
        _ONE_HAND_DPS,
    ),
    **dict.fromkeys(
        (
            "weapon.bow",
            "weapon.crossbow",
            "weapon.warstaff",
            "weapon.twomace",
            "weapon.twosword",
            "weapon.twoaxe",
            "weapon.talisman",
        ),
        _TWO_HAND_DPS,
    ),
}
# (no bonus, full bonus) for energy shield and for evasion or armour.
_DEFENCE_RANGE = {
    "armour.chest": ((250, 600), (800, 2000)),
    "armour.helmet": ((120, 300), (300, 900)),
    "armour.gloves": ((80, 220), (200, 600)),
    "armour.boots": ((80, 220), (200, 600)),
    "armour.shield": ((120, 350), (400, 1200)),
    "armour.buckler": ((120, 350), (300, 900)),
    "armour.focus": ((100, 280), (300, 900)),
}
_TIER_POINTS = {3: 26.0, 2: 13.0, 1: 5.0, 0: -6.0}
_TABLET_SCALE = 1.6
_ROLL_QUALITY = {1: 1.0, 2: 0.92, 3: 0.78, 4: 0.6, 5: 0.42, 6: 0.28}


def _ramp(value: float | None, bounds: tuple[float, float]) -> float:
    low, high = bounds
    return min(1.0, max(0.0, ((value or 0.0) - low) / (high - low)))


def _roll_quality(sm: ScoredItemMod) -> float:
    """A top stat with a low roll is still vendor trash, so weigh it by its tier."""
    tier = sm.mod.display_tier
    quality = 0.55 if tier is None else _ROLL_QUALITY.get(tier, 0.15)
    if sm.mod.roll_percentile is not None:
        quality *= 0.85 + 0.15 * min(100.0, max(0.0, sm.mod.roll_percentile)) / 100.0
    return quality


def _category(item: ParsedItem, bundle: EE2Bundle) -> str:
    """Trade rows have no item class, and the base data does not map these two."""
    category = resolve_trade_category(item, bundle) or ""
    if category in ("", "map"):
        base = item.base_type.lower()
        if base.startswith("waystone"):
            return "map.waystone"
        if base.endswith("tablet"):
            return "map.tablet"
    return category


def _is_commodity(item: ParsedItem, category: str) -> bool:
    return item.rarity == ItemRarity.CURRENCY or category.startswith(("currency", "card"))


def _has_variable_rolls(item: ParsedItem) -> bool:
    return any(
        r.min != r.max for m in item.mods if m.domain != ModDomain.RUNE for r in m.roll_ranges
    )


def rare_scan_skip_reason(item: ParsedItem, bundle: EE2Bundle | None = None) -> str | None:
    """Return why the Rare-first scan ignores an item, or None when it belongs in the scan."""
    category = _category(item, bundle or get_default_bundle())
    if _is_commodity(item, category):
        return "stackable for the currency exchange"
    if item.rarity == ItemRarity.GEM or category.startswith("gem"):
        return "gem"
    if category in ("map.tablet", "map.waystone") or item.rarity == ItemRarity.RARE:
        return None
    if item.rarity == ItemRarity.UNIQUE:
        return None if _has_variable_rolls(item) else "unique without visible roll ranges"
    craftable = category.startswith(_CRAFTABLE_PREFIXES) and not (item.corrupted or item.mirrored)
    special = (
        item.fractured
        or item.veiled_desecrated
        or any(mod.domain == ModDomain.DESECRATED for mod in item.mods)
    )
    return None if craftable and special else "ordinary Normal or Magic item"


def _score_waystone(item: ParsedItem) -> LocalRareScore:
    tier = item.waystone_tier or 0
    score = 50.0 if tier >= 16 else 35.0 if tier == 15 else 10.0
    reasons = [f"Tier {tier} Waystone"]
    if (item.waystone_drop_chance_pct or 0) >= 100:
        score += 10
        reasons.append(f"+{item.waystone_drop_chance_pct}% Waystone drop chance")
    if any("delirious" in mod.raw_text.lower() for mod in item.mods):
        score += 20
        reasons.append("Delirious")
    if item.waystone_revives == 0:
        score -= 5
        reasons.append("no revives")
    return LocalRareScore(local_score=score, score_reasons=reasons)


def score_rare_item_locally(
    item: ParsedItem, *, bundle: EE2Bundle | None = None
) -> LocalRareScore:
    """Score resale potential from 0 to 100 without a network call.

    The thresholds are heuristics that decide which items deserve a live price check. They
    are not prices.
    """
    bundle = bundle or get_default_bundle()
    category = _category(item, bundle)
    if _is_commodity(item, category):
        return LocalRareScore(local_score=0, score_reasons=["exchange stackable, not scored"])
    if category == "map.waystone":
        return _score_waystone(item)

    reasons: list[tuple[float, str]] = []
    score = 0.0

    def add(points: float, reason: str) -> None:
        nonlocal score
        score += points
        if reason and abs(points) >= 1:
            reasons.append((points, reason))

    veiled = sum(extract_unrevealed_desecrated_sides(item.raw_text)) or int(item.veiled_desecrated)
    if veiled:
        add(14, "unrevealed Desecrated modifier")
    if not item.identified:
        tier = item.unidentified_tier or 0
        add(30 + max(0, tier - 2) * 8, f"unidentified Tier {tier}" if tier else "unidentified")
        if (item.item_level or 0) >= 81:
            add(6, f"item level {item.item_level}")

    explicit_count = sum(mod.domain in EXPLICIT_DOMAINS for mod in item.mods)
    pairs = match_item_trade_mods(
        item, trade_category=category or None, explicit_like_count=explicit_count, bundle=bundle
    )
    scored = [
        sm
        for sm in score_item_mods(item, pairs, trade_category=category or None)
        if sm.mod.domain in EXPLICIT_DOMAINS or sm.is_uses_anchor
    ]

    if item.rarity == ItemRarity.UNIQUE:
        rolls = [m.roll_percentile for m in item.mods if m.roll_percentile is not None]
        average = sum(rolls) / len(rolls) if rolls else 0.0
        add(38, "variable-roll Unique")
        add(0.14 * average, f"rolls average {average:.0f}%")
        return _finish_score(score, reasons)

    dps_range = _MARTIAL_DPS_RANGE.get(category) if item.total_dps else None
    scale = _TABLET_SCALE if category == "map.tablet" else 1.0
    fillers = counted = top_drivers = 0
    elemental = 0.0
    for sm in scored:
        if sm.is_uses_anchor:
            if (sm.matched.value or 0) <= 3:
                add(-25, "depleted Tablet")
            continue
        counted += 1
        if dps_range and _is_weapon_local_damage_mod(sm):
            continue  # The weapon's DPS already contains this roll.
        tier, fractured = sm.tier, sm.mod.domain == ModDomain.FRACTURED
        if fractured:
            # Every fractured line is a "top driver" upstream. Judge the stat it locks in.
            plain = sm.mod.model_copy(update={"domain": ModDomain.EXPLICIT})
            tier = score_item_mods(item, [(plain, sm.matched)], trade_category=category or None)[
                0
            ].tier
        fillers += tier == 0
        quality = _roll_quality(sm) if tier else 1.0
        points = _TIER_POINTS[min(tier, 3)] * quality * scale
        label = f"T{sm.mod.display_tier} " if sm.mod.display_tier else ""
        if tier >= 3 and quality >= 0.55:
            top_drivers += 1
        if fractured and tier >= 2:
            points += (25.0 if tier >= 3 else 12.0) * quality
            label = f"fractured {label}"
        add(points, f"{label}{sm.display_label}")
        elemental += _classify_resist_contribution(sm)[0]
    if elemental >= 75:
        add(12 if elemental >= 100 else 8, f"{elemental:g}% total Elemental Resistance")
    if counted and fillers * 2 >= counted:
        add(-15, "mostly filler modifiers")

    if dps_range:
        kind = "pDPS" if (item.physical_dps or 0) >= 0.75 * (item.total_dps or 0) else "DPS"
        strength = _ramp(item.total_dps, dps_range)
        top_drivers += (strength >= 0.4) + (strength >= 0.8)
        add(60 * strength, f"{item.total_dps:g} {kind}")
        crit = item.critical_hit_chance or 0.0
        add(8 if crit >= 15 else 4 if crit >= 10 else 0, f"{crit:g}% Critical Hit Chance")
    if category in _DEFENCE_RANGE:
        shield_range, rating_range = _DEFENCE_RANGE[category]
        value, name, fraction = max(
            (item.energy_shield, "Energy Shield", _ramp(item.energy_shield, shield_range)),
            (item.evasion, "Evasion", _ramp(item.evasion, rating_range)),
            (item.armour, "Armour", _ramp(item.armour, rating_range)),
            key=lambda row: row[2],
        )
        add(12 * fraction, f"{value} {name}")

    if item.identified and (item.item_level or 0) >= 80:
        add(3, f"item level {item.item_level}")
    craftable = category.startswith(_CRAFTABLE_PREFIXES) and not (
        item.corrupted or item.mirrored or item.sanctified
    )
    open_slots = (item.open_prefixes or 0) + (item.open_suffixes or 0)
    if craftable and top_drivers and (item.fractured or (open_slots and top_drivers >= 2)):
        # A fractured Magic base can still become a Rare with every other slot free.
        add(15 if item.fractured else 6, "craftable with a strong core")
    return _finish_score(score, reasons, top_drivers)


def _finish_score(
    score: float, reasons: list[tuple[float, str]], top_drivers: int = 0
) -> LocalRareScore:
    ranked = sorted(reasons, key=lambda row: abs(row[0]), reverse=True)
    return LocalRareScore(
        local_score=round(min(100.0, max(0.0, score)), 1),
        score_reasons=[f"{text} ({points:+.0f})" for points, text in ranked[:6]],
        top_driver_count=top_drivers,
    )


# --------------------------------------------------------------------------------------
# Stage 2: live comparables, build check and triage
# --------------------------------------------------------------------------------------


def _scoring_view(stash_item: StashItem, bundle: EE2Bundle) -> ParsedItem:
    """Fetch rows carry no tier, open affix or Waystone data. The Ctrl+C parser adds them."""
    item = stash_item.parsed_item
    if stash_item.source != "public_stash":
        return item
    view = parse_clipboard_item(item.raw_text, bundle=bundle)
    view.veiled_desecrated = view.veiled_desecrated or item.veiled_desecrated
    return view


def _without_own_listings(
    result: PriceCheckResult, account: str | None, *, league: str, divine_rate: float | None
) -> PriceCheckResult:
    """A 1 Ex listing matches its own search. Left in, it would drag its own estimate down."""
    if not account:
        return result
    own = account.casefold()
    others = [row for row in result.listings if row.account_name.casefold() != own]
    removed = len(result.listings) - len(others)
    if not removed:
        return result
    clean = summarize_price_check(
        others,
        league=league,
        query_id=result.query_id,
        trade_url=result.trade_url,
        total_matches=max(0, result.total_matches - removed),
        divine_exalted=divine_rate,
    )
    clean.fixer_warnings = list(dict.fromkeys([*result.fixer_warnings, *clean.fixer_warnings]))
    return clean


def _apply_price(
    entry: StashScanEntry,
    stash_item: StashItem,
    result: PriceCheckResult,
    *,
    min_exalted: float,
    divine_rate: float | None,
) -> None:
    unit = result.recommended_market_value_exalted or result.estimated_exalted
    dist = result.distribution
    entry.live_priced = True
    entry.trade_url = result.trade_url
    entry.securable_min_exalted = dist.securable_min_exalted
    entry.comparable_count = dist.count_securable or dist.count_deduplicated
    entry.fixer_warnings = list(result.fixer_warnings)
    if unit is None:
        return
    estimate = round(unit * stash_item.stack_size, 4)
    entry.estimated_exalted = estimate
    if divine_rate:
        entry.estimated_divine = round(estimate / divine_rate, 4)
    elif result.estimated_divine and result.estimated_exalted:
        ratio = result.estimated_divine / result.estimated_exalted
        entry.estimated_divine = round(estimate * ratio, 4)
    listed = entry.listed_price_exalted
    # A stack can be listed per unit or as a whole, so its asking price is not comparable.
    if listed and stash_item.stack_size == 1:
        entry.underpriced_alert = estimate >= max(listed * UNDERPRICED_RATIO, min_exalted)


def _assign_bucket(
    entry: StashScanEntry,
    item: ParsedItem,
    score: LocalRareScore,
    *,
    offline: TradeAdvisor,
    commodity: bool,
    min_exalted: float,
) -> None:
    estimate = entry.estimated_exalted
    price = f"~{estimate:.1f} Ex" if estimate is not None else "not priced"
    comps = f"{price} from {entry.comparable_count} comparable listing(s)"
    why = "; ".join(entry.score_reasons[:3])

    if commodity:
        entry.bucket = "sell_instant"
        entry.recommended_next_step = "Sell on Alva's Currency Exchange."
        entry.rationale = f"Exchange stackable, {price}."
        return

    triage = offline.triage_clipboard_dump([item.raw_text], live_trade=False).entries[0]
    entry.open_prefixes, entry.open_suffixes = triage.open_prefixes, triage.open_suffixes
    open_slots = triage.open_prefixes + triage.open_suffixes
    # The offline triage has no price, so add its rule for strong items that already sell.
    craft = triage.bucket == "craft_finish_ev" or (
        item.rarity == ItemRarity.RARE
        and item.identified
        and not (item.corrupted or item.mirrored or item.sanctified)
        and open_slots > 0
        and score.top_driver_count >= 2
        and (estimate or 0.0) >= max(25.0, min_exalted * 3)
    )

    if entry.underpriced_alert:
        entry.bucket = "jackpot_underpriced"
        entry.recommended_next_step = (
            f"Pull it from the tab now and relist near {estimate:.1f} Ex "
            f"(listed at {entry.listed_price_exalted:g} Ex)."
        )
        entry.rationale = f"{comps}. {why}."
    elif triage.bucket == "high_variance_id_or_unveil":
        entry.bucket = triage.bucket
        entry.recommended_next_step = triage.recommended_next_step
        entry.rationale = triage.rationale
    elif craft:
        entry.bucket = "craft_finish_ev"
        entry.recommended_next_step = (
            triage.recommended_next_step
            if triage.bucket == "craft_finish_ev"
            else f"Finish the open slot(s) ({triage.open_prefixes}P/{triage.open_suffixes}S) "
            "with a Desecration or a Greater Exalted Orb before selling."
        )
        entry.rationale = f"Strong core with {open_slots} open slot(s), {comps}. {why}."
    elif estimate is None:
        entry.bucket = "sell_instant"
        entry.recommended_next_step = (
            "Check the trade link by hand before listing."
            if entry.live_priced
            else "Price-check it live before listing."
        )
        entry.rationale = (
            f"No comparable listing to price it. {why}."
            if entry.live_priced
            else f"Passed the local score only, not priced live. {why}."
        )
    elif estimate >= min_exalted:
        entry.bucket = "sell_instant"
        entry.recommended_next_step = f"List on trade near {estimate:.1f} Ex."
        entry.rationale = f"{comps}. {why}."
    else:
        entry.bucket = "salvage_or_vendor"
        entry.recommended_next_step = "Leave it in the bulk tab, salvage it or vendor it."
        entry.rationale = f"{comps}, below the {min_exalted:g} Ex threshold."


class _BuildCheck:
    """Compare items with a PoB2 build. A missing runtime or build becomes a note."""

    def __init__(
        self, service: Callable[[], BuildService] | None, build_path: str | Path | None
    ) -> None:
        self.note: str | None = None
        self.slot = BUILD_SCAN_SLOT if build_path else "main"
        self.service: BuildService | None = None
        try:
            if service is None:
                from poe2brain.pob.service import get_default_build_service as service
            svc = service()
            if not svc.bridge.paths.is_ready:
                raise ValueError("Run 'poe2 bootstrap pob2' first.")
            if build_path:
                # A separate slot keeps the player's loaded build untouched.
                svc.load_build(build_path, slot=self.slot)
            else:
                from poe2brain.pob.slot_state import ensure_pob_slot_loaded

                ensure_pob_slot_loaded(svc, slot=self.slot, require_existing=True)
            self.service = svc
        except (RuntimeError, ValueError, OSError, LookupError, httpx.HTTPError) as exc:
            self.note = f"Build comparison skipped: {exc}"

    def apply(self, entry: StashScanEntry, item: ParsedItem, category: str) -> None:
        if self.service is None:
            return
        if not item.identified or not category.startswith(_CRAFTABLE_PREFIXES):
            return
        try:
            diff = self.service.diff_item(
                entry.pob_item_text, slot=self.slot, price_exalted=entry.estimated_exalted
            )
        except (RuntimeError, ValueError, OSError, LookupError) as exc:
            entry.build_note = f"PoB2 could not evaluate this item: {exc}"
            return
        entry.build_dps_pct = round(diff.full_dps_pct, 2)
        entry.build_ehp_pct = round(diff.total_ehp_pct, 2)
        gains = diff.full_dps_pct >= 1.0 or diff.total_ehp_pct >= 3.0
        worst = min(diff.full_dps_pct, diff.total_ehp_pct)
        entry.is_build_upgrade = gains and not diff.is_brick and worst > CATASTROPHIC_LOSS_PCT
        if gains and not entry.is_build_upgrade:
            entry.build_note = "Gains are cancelled by broken requirements or a large loss."


_BUCKET_ORDER = {"jackpot_underpriced": 0, "salvage_or_vendor": 2}


def _entry_sort_key(entry: StashScanEntry) -> tuple[Any, ...]:
    return (
        _BUCKET_ORDER.get(entry.bucket, 1),
        not entry.is_build_upgrade,
        -(entry.estimated_exalted or 0.0),
        -entry.local_score,
    )


def scan_stash_items(
    items: Sequence[StashItem],
    *,
    advisor: TradeAdvisor | None = None,
    league: str = DEFAULT_LEAGUE,
    rares_only: bool = True,
    min_exalted: float = DEFAULT_MIN_EXALTED,
    min_local_score: float = DEFAULT_MIN_LOCAL_SCORE,
    top_n: int = DEFAULT_TOP_N,
    live_trade: bool = True,
    eval_build: bool = False,
    build_path: str | Path | None = None,
    build_service: Callable[[], BuildService] | None = None,
    own_account: str | None = None,
    rate_limit_wait_seconds: float = 0.0,
    sleep: Callable[[float], None] = time.sleep,
    bundle: EE2Bundle | None = None,
) -> StashScanReport:
    """Score every item locally, then price only the best `top_n` with live comparables.

    `live_trade=False` makes no network call. When Trade2 asks for a pause, the scan waits up to
    `rate_limit_wait_seconds` in total and then returns the unpriced rest as such.
    """
    if top_n < 0:
        raise ValueError("top_n cannot be negative.")
    bundle = bundle or get_default_bundle()
    league = normalize_league_name(league)
    offline = TradeAdvisor(bundle=bundle)
    report = StashScanReport(
        league=league,
        live_trade=live_trade,
        rares_only=rares_only,
        min_exalted=min_exalted,
        min_local_score=min_local_score,
        fetched_count=len(items),
    )

    skipped: dict[str, int] = {}
    candidates: list[tuple[StashScanEntry, StashItem, ParsedItem, LocalRareScore, str]] = []
    for stash_item in items:
        item = _scoring_view(stash_item, bundle)
        reason = rare_scan_skip_reason(item, bundle) if rares_only else None
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        report.scanned_count += 1
        category = _category(item, bundle)
        score = score_rare_item_locally(item, bundle=bundle)
        label = offline._format_triage_label(item, stash_item.stack_size)
        if score.local_score < min_local_score and not _is_commodity(item, category):
            report.culled.append(
                CulledStashItem(
                    item_label=label,
                    stash_name=stash_item.stash_name,
                    stash_x=stash_item.stash_x,
                    stash_y=stash_item.stash_y,
                    local_score=score.local_score,
                )
            )
            continue
        position = stash_item.model_dump(
            include={
                "listing_id",
                "stash_name",
                "stash_x",
                "stash_y",
                "indexed_at",
                "listed_price_amount",
                "listed_price_currency",
                "listed_price_exalted",
                "stack_size",
                "pob_item_text",
            }
        )
        entry = StashScanEntry(
            **position,
            item_label=label,
            base_type=item.base_type,
            item_class=item.item_class,
            rarity=item.rarity,
            item_level=item.item_level,
            local_score=score.local_score,
            score_reasons=score.score_reasons,
            bucket="sell_instant",
            recommended_next_step="",
            rationale="",
        )
        candidates.append((entry, stash_item, item, score, category))

    report.skipped_count = sum(skipped.values())
    if skipped:
        detail = ", ".join(f"{count} {reason}" for reason, count in sorted(skipped.items()))
        report.notes.append(f"Ignored by the Rare-first filter: {detail}.")
    # Rares first. Stackables use what is left of the live budget.
    candidates.sort(key=lambda row: (_is_commodity(row[2], row[4]), -row[0].local_score))
    shortlist = candidates[:top_n]

    if live_trade and shortlist:
        advisor = advisor or TradeAdvisor(bundle=bundle)
        divine_rate = advisor._divine_rate_exalted(league)
        wait_budget = rate_limit_wait_seconds
        queue = list(shortlist)
        while queue:
            entry, stash_item, item, _, _ = queue[0]
            try:
                result = advisor.price_check_item(item.raw_text, league=league)
            except TradeRateLimited as exc:
                if exc.retry_after <= wait_budget:
                    wait_budget -= max(1, exc.retry_after)
                    sleep(exc.retry_after)
                    continue
                report.retry_after_seconds = exc.retry_after
                report.notes.append(
                    f"Trade2 rate limit: {len(queue)} item(s) left unpriced. "
                    f"Retry in {exc.retry_after}s."
                )
                break
            except BrowserVerificationRequired as exc:
                report.notes.append(
                    f"{len(queue)} item(s) left unpriced. {exc.hint} {exc.browser_url}"
                )
                break
            except (httpx.HTTPError, OSError, ValueError) as exc:
                queue.pop(0)
                report.notes.append(f"Could not price {entry.item_label}: {exc}")
                continue
            queue.pop(0)
            own = stash_item.account_name or own_account
            result = _without_own_listings(
                result, own, league=league, divine_rate=divine_rate
            )
            _apply_price(
                entry, stash_item, result, min_exalted=min_exalted, divine_rate=divine_rate
            )
            report.live_priced_count += 1
    if live_trade and len(candidates) > top_n:
        report.notes.append(
            f"{len(candidates) - top_n} item(s) passed the local score but not the top {top_n} "
            "live price checks."
        )

    if (eval_build or build_path) and shortlist:
        check = _BuildCheck(build_service, build_path)
        if check.note:
            report.notes.append(check.note)
        for entry, _, item, _, category in shortlist:
            check.apply(entry, item, category)

    for entry, _, item, score, category in candidates:
        _assign_bucket(
            entry,
            item,
            score,
            offline=offline,
            commodity=_is_commodity(item, category),
            min_exalted=min_exalted,
        )
        if entry.is_build_upgrade:
            entry.recommended_next_step = (
                f"Try it on your build first (DPS {entry.build_dps_pct:+.1f}%, "
                f"EHP {entry.build_ehp_pct:+.1f}%). {entry.recommended_next_step}"
            )
        report.counts_by_bucket[entry.bucket] = report.counts_by_bucket.get(entry.bucket, 0) + 1

    candidates.sort(key=lambda row: (_is_commodity(row[2], row[4]), *_entry_sort_key(row[0])))
    report.entries = [row[0] for row in candidates]
    for rank, entry in enumerate(report.entries, start=1):
        entry.rank = rank
    report.culled.sort(key=lambda row: -row.local_score)
    return report


def scan_public_stash(
    account: str,
    *,
    client: Trade2Client,
    advisor: TradeAdvisor | None = None,
    league: str = DEFAULT_LEAGUE,
    tab: str | None = None,
    rares_only: bool = True,
    max_fetch: int = DEFAULT_MAX_FETCH,
    sale_type: str = "any",
    bundle: EE2Bundle | None = None,
    **scan_options: Any,
) -> StashScanReport:
    """Fetch an account's public tabs and run both scan stages on them."""
    fetched = fetch_account_stash_items(
        account,
        client=client,
        league=league,
        tab=tab,
        rares_only=rares_only,
        max_fetch=max_fetch,
        sale_type=sale_type,
        bundle=bundle,
    )
    report = scan_stash_items(
        fetched.items,
        advisor=advisor,
        league=league,
        rares_only=rares_only,
        own_account=fetched.account,
        bundle=bundle,
        **scan_options,
    )
    report.account = fetched.account
    report.tab = tab
    report.search_url = fetched.search_url
    report.total_listings = fetched.total_listings
    report.fetched_count = fetched.fetched_count
    report.skipped_count = fetched.fetched_count - report.scanned_count
    report.notes = [*fetched.notes, *report.notes]
    return report


# --------------------------------------------------------------------------------------
# Private tabs: items the player copies by hand
# --------------------------------------------------------------------------------------


def _looks_like_item(text: str) -> bool:
    from poe2brain.trade.item_parser import _ITEM_CLASS_HEADER_RE, _RARITY_HEADER_RE

    return any(
        _ITEM_CLASS_HEADER_RE.match(line.strip()) or _RARITY_HEADER_RE.match(line.strip())
        for line in text.strip().splitlines()[:3]
    )


def _system_clipboard_reader() -> Callable[[], str | None]:
    """Start a reader process only after the clipboard has changed."""
    from poe2brain.cli import _system_clipboard as clipboard

    clipboard._clipboard_command()  # Fail now when Linux has no clipboard tool.
    last: int | None = None

    def read() -> str | None:
        nonlocal last
        token = clipboard.clipboard_change_token()
        if token is not None and token == last:
            return None
        last = token
        try:
            return clipboard.read_system_clipboard()
        except ValueError as exc:
            if exc.__cause__ is not None:
                last = None  # The clipboard was busy. Read the same copy again.
            raise

    return read


def collect_clipboard_items(
    *,
    reader: Callable[[], str | None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    on_item: Callable[[int, StashItem, LocalRareScore], None] | None = None,
    max_items: int | None = None,
    idle_timeout: float | None = None,
    poll_interval: float = 0.5,
    bundle: EE2Bundle | None = None,
) -> list[StashItem]:
    """Collect the items a player copies with Ctrl+C until they stop, idle or reach a limit.

    This only reads the clipboard. Text that is not a PoE2 item is ignored and never kept.
    """
    if max_items is not None and max_items < 1:
        raise ValueError("max_items must be at least 1.")
    bundle = bundle or get_default_bundle()
    reader = reader or _system_clipboard_reader()
    collected: list[StashItem] = []
    seen: set[str] = set()
    idle = 0.0
    try:
        while True:
            try:
                text = reader()
            except ValueError:
                text = None  # An image or an empty clipboard.
            key = "\n".join(line.strip() for line in (text or "").strip().splitlines())
            if text and key not in seen and _looks_like_item(text):
                seen.add(key)
                try:
                    item = stash_item_from_clipboard(text, bundle=bundle)
                except ValueError:
                    item = None
                if item is not None:
                    idle = 0.0
                    collected.append(item)
                    if on_item is not None:
                        score = score_rare_item_locally(item.parsed_item, bundle=bundle)
                        on_item(len(collected), item, score)
                    if max_items is not None and len(collected) >= max_items:
                        break
            if idle_timeout is not None and idle >= idle_timeout:
                break
            sleep(poll_interval)
            idle += poll_interval
    except KeyboardInterrupt:
        pass
    return collected
