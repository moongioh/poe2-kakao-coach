# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
"""Rare-first stash scanner: fetch, local score, live triage, collector, CLI and MCP.

The Trade2 rows are written by hand after the shapes the other trade tests use. No test calls the
real API or the real clipboard.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from poe2brain.cli import _system_clipboard, app
from poe2brain.http import GGGRateLimiter, Poe2HttpClient, TradeRateLimited
from poe2brain.mcp import common, trade_tools
from poe2brain.trade import stash_scanner as scanner
from poe2brain.trade.advisor import TradeAdvisor
from poe2brain.trade.item_parser import parse_clipboard_item
from poe2brain.trade.trade2_client import Trade2Client

LEAGUE = "Conquerors of Wraeclast"
ACCOUNT = "DumpTab#1234"
DIVINE = 100.0


def _mod(text: str, tier: str | None = None, domain: str = "explicit") -> dict[str, Any]:
    sub = [{"name": "Affix", "tier": tier, "level": 80, "magnitudes": []}] if tier else []
    return {"description": text, "domain": domain, "hash": f"stat.{domain}.x", "mods": sub}


def _prop(name: str, value: str | None = None) -> dict[str, Any]:
    return {"name": name, "values": [[value, 1]] if value else []}


def _item(base: str, *, name: str = "Grim Fang", rarity: str = "Rare", **fields: Any) -> dict:
    return {
        "name": name if rarity in ("Rare", "Unique") else "",
        "baseType": base,
        "typeLine": base,
        "rarity": rarity,
        "ilvl": 82,
        "identified": True,
        **fields,
    }


GREAT_DAGGER = _item(
    "Spectral Kris",
    name="Dusk Fang",
    properties=[
        _prop("Daggers"),
        _prop("[Physical] Damage", "138-314"),
        _prop("[CriticalHit|Critical Hit Chance]", "22.80%"),
        _prop("Attacks per Second", "1.75"),
    ],
    requirements=[_prop("Level", "76"), _prop("[Dexterity|Dex]", "96")],
    sockets=[{"group": 0, "type": "rune"}],
    fracturedMods=[_mod("38% increased [CriticalHit|Critical Hit Chance]", "S1", "fractured")],
    explicitMods=[
        _mod("Adds 26 to 45 [Physical] Damage", "P2"),
        _mod("162% increased [Physical] Damage", "P2"),
        _mod("24% increased [Attack] Speed", "S2"),
    ],
)
GREAT_BOOTS = _item(
    "Wrapped Sandals",
    name="Wind Stride",
    properties=[_prop("Boots"), _prop("[EnergyShield|Energy Shield]", "180")],
    explicitMods=[
        _mod("35% increased [MovementSpeed|Movement Speed]", "P1"),
        _mod("+140 to maximum Life", "P2"),
        _mod("+42% to [Resistances|Fire Resistance]", "S1"),
        _mod("+41% to [Resistances|Lightning Resistance]", "S1"),
    ],
)
GREAT_AMULET = _item(
    "Solar Amulet",
    name="Storm Torc",
    implicitMods=[_mod("+15 to [Spirit]", None, "implicit")],
    explicitMods=[
        _mod("+3 to Level of all Spell Skills", "S1"),
        _mod("+48 to [Spirit]", "P1"),
        _mod("+115 to maximum Life", "P2"),
        _mod("28% increased [CriticalHit|Critical Hit Chance]", "S2"),
    ],
)
FRACTURED_BASE = _item(
    "Spectral Kris",
    rarity="Magic",
    properties=[_prop("Daggers")],
    fracturedMods=[_mod("59% increased [CriticalHit|Critical Hit Chance]", "S1", "fractured")],
)
GREAT_JEWEL = _item(
    "Emerald",
    name="Viper Eye",
    properties=[_prop("Jewels")],
    explicitMods=[
        _mod("20% increased Critical Damage Bonus", "P1"),
        _mod("4% increased [Attack] Speed", "S1"),
        _mod("15% increased [CriticalHit|Critical Hit Chance]", "S1"),
    ],
)
TRASH_RING = _item(
    "Iron Ring",
    name="Rat Band",
    ilvl=34,
    properties=[_prop("Rings")],
    explicitMods=[
        _mod("+12 to maximum Life", "P10"),
        _mod("5 to 8 Physical Thorns damage", "P7"),
        _mod("10% increased Light Radius", "S3"),
        _mod("+7% to [Resistances|Cold Resistance]", "S8"),
    ],
)
DIVINE_ORB = {
    "name": "",
    "baseType": "Divine Orb",
    "typeLine": "Divine Orb",
    "frameType": 5,
    "stackSize": 7,
    "maxStackSize": 10,
}


def _entry(
    listing_id: str,
    item: dict[str, Any],
    *,
    tab: str | None = "덤프 1ex",
    at: tuple[int, int] = (0, 0),
    price: tuple[float, str] | None = None,
    account: str = "DumpTab",
    discriminator: str | None = "1234",
) -> dict[str, Any]:
    listing: dict[str, Any] = {
        "indexed": "2026-12-28T01:00:00Z",
        "account": {"name": account, "discriminator": discriminator, "online": None},
        "price": None,
    }
    if tab is not None:
        listing["stash"] = {"name": tab, "x": at[0], "y": at[1]}
    if price is not None:
        listing["price"] = {"type": "~price", "amount": price[0], "currency": price[1]}
        listing["fee"] = 1200
    return {"id": listing_id, "listing": listing, "item": {"league": LEAGUE, **item}}


DUMP = [
    _entry("dagger", GREAT_DAGGER, at=(3, 7), price=(1, "exalted")),
    _entry("boots", GREAT_BOOTS, at=(5, 1)),
    _entry("ring", TRASH_RING, at=(0, 2), price=(1, "exalted")),
    _entry("orb", DIVINE_ORB, tab="Currency", price=(2, "divine")),
    _entry("jewel", GREAT_JEWEL, tab="Jewels", at=(9, 9), price=(2, "divine")),
]


class StubEconomy:
    def get_price(self, query: str, league: str = LEAGUE) -> None:
        return None

    def get_reference_rates(self, league: str = LEAGUE) -> Any:
        return SimpleNamespace(
            divine_exalted=DIVINE, rates_in_exalted={"exalted": 1.0, "divine": DIVINE}
        )

    def convert_to_exalted(self, amount: float, currency: str, league: str = LEAGUE) -> float:
        return amount


class FakeTrade:
    """Serve an account search from `stash` and any other search from `comparables`."""

    def __init__(self, stash: list[dict[str, Any]], comparables: list[dict[str, Any]]):
        self.rows = {row["id"]: row for row in [*stash, *comparables]}
        self.stash = [row["id"] for row in stash]
        self.comparables = [row["id"] for row in comparables]
        self.total: int | None = None
        self.searches: list[dict[str, Any]] = []
        self.fetches: list[list[str]] = []
        self.cookies: list[str | None] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.cookies.append(request.headers.get("cookie"))
        if request.method == "POST":
            body = json.loads(request.content)
            self.searches.append(body)
            filters = body["query"].get("filters", {})
            by_account = "account" in filters.get("trade_filters", {}).get("filters", {})
            ids = self.stash if by_account else self.comparables
            rarity = filters.get("type_filters", {}).get("filters", {}).get("rarity")
            if by_account and rarity:
                wanted = rarity["option"]
                ids = [i for i in ids if self.rows[i]["item"].get("rarity", "").lower() == wanted]
            total = self.total if by_account and self.total else len(ids)
            query_id = f"q{len(self.searches)}"
            return httpx.Response(200, json={"id": query_id, "total": total, "result": ids})
        ids = request.url.path.rsplit("/", 1)[-1].split(",")
        self.fetches.append(ids)
        return httpx.Response(200, json={"result": [self.rows[i] for i in ids]})

    @property
    def comparable_searches(self) -> list[dict[str, Any]]:
        return [
            body
            for body in self.searches
            if "account"
            not in body["query"].get("filters", {}).get("trade_filters", {}).get("filters", {})
        ]


def _comparables(*prices: float) -> list[dict[str, Any]]:
    return [
        _entry(
            f"comp{i}",
            GREAT_DAGGER,
            tab=None,
            price=(price, "exalted"),
            account=f"Seller{i}",
            discriminator="1",
        )
        for i, price in enumerate(prices)
    ]


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("POE2BRAIN_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("POE2BRAIN_NO_UPDATE_CHECK", "1")
    monkeypatch.setenv("POE2_REALM", "international")
    monkeypatch.setenv("POE2BRAIN_LANG", "en")


@pytest.fixture
def trade(isolated, monkeypatch) -> Callable[..., tuple[FakeTrade, Trade2Client, TradeAdvisor]]:
    opened = []

    def build(stash=DUMP, comparables=None):
        server = FakeTrade(stash, comparables or _comparables(210, 230, 250))
        limiter = GGGRateLimiter(sleep_sync=lambda _s: None)
        monkeypatch.setattr("poe2brain.http.TRADE_SEARCH_INTERVAL", 0.0)
        http = Poe2HttpClient(sync_transport=httpx.MockTransport(server), rate_limiter=limiter)
        opened.append(http)
        client = Trade2Client(http_client=http, economy=StubEconomy())
        advisor = TradeAdvisor(economy=StubEconomy(), trade2=client)
        monkeypatch.setattr(common, "get_trade2_client", lambda: client)
        monkeypatch.setattr(common, "get_trade_advisor", lambda: advisor)
        return server, client, advisor

    yield build
    for http in opened:
        http.close()


def _stash_item(item: dict[str, Any], **listing: Any) -> scanner.StashItem:
    parsed = scanner.parse_stash_entry(_entry("one", item, **listing), client=None)
    assert parsed is not None
    return parsed


def _score(item: dict[str, Any]) -> scanner.LocalRareScore:
    view = parse_clipboard_item(_stash_item(item).parsed_item.raw_text)
    return scanner.score_rare_item_locally(view)


def _by_label(report: scanner.StashScanReport, text: str) -> scanner.StashScanEntry:
    return next(entry for entry in report.entries if text in entry.item_label)


# ---------------------------------------------------------------- public stash fetch


def test_account_query_asks_for_priced_and_unpriced_listings(trade):
    server, client, _ = trade()
    scanner.fetch_account_stash_items(f" {ACCOUNT} ", client=client, league="정복자")

    (body,) = server.searches
    assert body["query"]["filters"] == {
        "trade_filters": {
            "filters": {"account": {"input": ACCOUNT}, "sale_type": {"option": "any"}}
        }
    }
    # The default "securable" status would hide unpriced items and offline sellers.
    assert body["query"]["status"] == {"option": "any"}
    assert server.cookies == [None] * len(server.cookies)

    scanner.fetch_account_stash_items(ACCOUNT, client=client, sale_type="unpriced")
    sale_type = server.searches[-1]["query"]["filters"]["trade_filters"]["filters"]["sale_type"]
    assert sale_type == {"option": "unpriced"}
    with pytest.raises(ValueError, match="sale_type"):
        scanner.build_account_stash_query(ACCOUNT, sale_type="securable")
    with pytest.raises(ValueError, match="account name"):
        scanner.build_account_stash_query("  ")


def test_fetch_keeps_unpriced_items_prices_and_coordinates(trade):
    _, client, _ = trade()
    result = scanner.fetch_account_stash_items(ACCOUNT, client=client, league=LEAGUE)
    items = {item.listing_id: item for item in result.items}

    dagger = items["dagger"]
    assert (dagger.stash_name, dagger.stash_x, dagger.stash_y) == ("덤프 1ex", 3, 7)
    assert (dagger.listed_price_amount, dagger.listed_price_currency) == (1, "exalted")
    assert dagger.listed_price_exalted == 1
    assert dagger.account_name == ACCOUNT
    assert dagger.indexed_at == "2026-12-28T01:00:00Z"
    assert dagger.raw_text == dagger.pob_item_text
    assert "{fractured}38% increased Critical Hit Chance" in dagger.pob_item_text

    boots = items["boots"]
    assert boots.listed_price_amount is None
    assert boots.listed_price_currency is None
    assert boots.listed_price_exalted is None
    assert boots.parsed_item.name == "Wind Stride"

    assert items["jewel"].listed_price_exalted == 2 * DIVINE


def test_tab_and_currency_filters(trade):
    _, client, _ = trade()

    def ids(**options: Any) -> set[str | None]:
        found = scanner.fetch_account_stash_items(ACCOUNT, client=client, **options)
        return {item.listing_id for item in found.items}

    assert ids() == {"dagger", "boots", "ring", "jewel"}
    assert ids(rares_only=False) == {"dagger", "boots", "ring", "jewel", "orb"}
    assert ids(tab="덤프") == {"dagger", "boots", "ring"}
    assert ids(tab="JEWEL") == {"jewel"}
    assert ids(tab="currency", rares_only=False) == {"orb"}
    missing = scanner.fetch_account_stash_items(ACCOUNT, client=client, tab="nope")
    assert missing.items == []
    assert "덤프 1ex" in missing.notes[0]


@pytest.mark.parametrize(
    ("item", "kept"),
    [
        (GREAT_DAGGER, True),
        (FRACTURED_BASE, True),
        (GREAT_JEWEL, True),
        (_item("Spectral Kris", rarity="Normal"), False),
        ({**FRACTURED_BASE, "corrupted": True}, False),
        (_item("Waystone (Tier 16)", name="Doomed Trail"), True),
        (_item("Breach Tablet", rarity="Magic"), True),
        (DIVINE_ORB, False),
        ({**DIVINE_ORB, "baseType": "Omen of Whittling", "typeLine": "Omen of Whittling"}, False),
        (_item("Spark", rarity="Gem"), False),
        (_item("Heavy Belt", name="Headhunter", rarity="Unique"), False),
    ],
)
def test_rare_first_filter(item, kept):
    reason = scanner.rare_scan_skip_reason(_stash_item(item).parsed_item)
    assert (reason is None) == kept, reason


def test_variable_unique_and_unrevealed_magic_base_are_kept():
    unique = _item(
        "Heavy Belt",
        name="Headhunter",
        rarity="Unique",
        explicitMods=[
            {
                "description": "+50 to maximum Life",
                "mods": [{"magnitudes": [{"min": "40", "max": "60"}]}],
            }
        ],
    )
    veiled = _item("Spectral Kris", rarity="Magic", veiledMods=["Prefix01"])
    assert scanner.rare_scan_skip_reason(_stash_item(unique).parsed_item) is None
    parsed = _stash_item(veiled).parsed_item
    assert scanner.rare_scan_skip_reason(parsed) is None
    assert "Desecrated Prefix" in parsed.raw_text


def test_large_stash_reads_rares_first_in_batches_of_ten(trade):
    orbs = [_entry(f"orb{i}", DIVINE_ORB, tab="Currency") for i in range(60)]
    rares = [_entry(f"rare{i}", GREAT_BOOTS, at=(i, 0)) for i in range(12)]
    server, client, _ = trade(stash=[*orbs, *rares])
    result = scanner.fetch_account_stash_items(ACCOUNT, client=client, max_fetch=25)

    assert len(result.items) == 12
    assert result.total_listings == 72
    assert sum(map(len, server.fetches)) == 25
    assert max(map(len, server.fetches)) <= 10
    assert "Read 25 of 72" in result.notes[0]


# ---------------------------------------------------------------- stage 1


@pytest.mark.parametrize(
    "item", [GREAT_DAGGER, GREAT_BOOTS, GREAT_AMULET, FRACTURED_BASE, GREAT_JEWEL]
)
def test_valuable_rares_score_high(item):
    score = _score(item)
    assert score.local_score > 60, score
    assert score.score_reasons


def test_vendor_rare_scores_low():
    score = _score(TRASH_RING)
    assert score.local_score < 35, score
    assert any("filler" in reason for reason in score.score_reasons)


def test_a_top_stat_with_a_low_roll_is_not_valuable():
    low = {**GREAT_BOOTS, "ilvl": 40, "properties": [_prop("Boots")]}
    low["explicitMods"] = [
        _mod("10% increased Movement Speed"),
        _mod("+15 to maximum Life"),
        _mod("+8% to Fire Resistance"),
    ]
    assert _score(low).local_score < 35


def test_fractured_filler_is_not_a_strong_core():
    base = {**FRACTURED_BASE, "fracturedMods": [_mod("10% increased Light Radius", "S3")]}
    assert _score(base).local_score < 35


def test_waystones_and_unidentified_items_score_by_tier():
    def waystone(tier: int, *mods: str) -> float:
        enchants = [_mod(text, None, "enchant") for text in mods]
        return _score(_item(f"Waystone (Tier {tier})", enchantMods=enchants)).local_score

    assert waystone(16) >= 45 > waystone(15) > waystone(8)
    assert waystone(15, "Players in Area are 30% Delirious") >= 45
    text = "Item Class: Boots\nRarity: Rare\nWrapped Sandals\n--------\nItem Level: 82\n--------\n"
    tier_five = parse_clipboard_item(text + "Unidentified (Tier 5)")
    plain = parse_clipboard_item(text + "Unidentified")
    high = scanner.score_rare_item_locally(tier_five).local_score
    assert high >= 45 > scanner.score_rare_item_locally(plain).local_score


def test_fetch_item_survives_the_clipboard_round_trip():
    """PoB2 text would lose every modifier here and price the item as a blank base."""
    fetched = _stash_item(GREAT_DAGGER).parsed_item
    view = parse_clipboard_item(fetched.raw_text)
    assert (view.item_class, view.base_type, view.item_level) == ("Daggers", "Spectral Kris", 82)
    assert view.total_dps == fetched.total_dps == 395.5
    assert view.critical_hit_chance == 22.8
    assert view.rune_sockets == 1
    assert view.fractured
    assert {(m.raw_text, m.domain) for m in view.mods} == {
        (m.raw_text, m.domain) for m in fetched.mods
    }


# ---------------------------------------------------------------- stage 2


def test_scan_flags_the_one_exalt_jackpot_and_culls_trash_before_pricing(trade):
    server, client, advisor = trade()
    report = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor, league=LEAGUE)

    dagger = _by_label(report, "Dusk Fang")
    assert dagger.rank == 1
    assert dagger.underpriced_alert is True
    assert dagger.bucket == "jackpot_underpriced"
    assert dagger.estimated_exalted == 230
    assert dagger.estimated_divine == 2.3
    assert dagger.securable_min_exalted == 210
    assert dagger.comparable_count == 3
    assert (dagger.stash_name, dagger.stash_x, dagger.stash_y) == ("덤프 1ex", 3, 7)

    boots = _by_label(report, "Wind Stride")
    assert boots.listed_price_exalted is None
    assert boots.underpriced_alert is False
    assert boots.estimated_exalted == 230
    # Listed at 200 Ex and worth 230: a fair price, not a jackpot.
    assert _by_label(report, "Viper Eye").underpriced_alert is False

    assert [row.item_label for row in report.culled] == ["Rat Band (Iron Ring)"]
    assert report.live_priced_count == 3
    queries = json.dumps(server.comparable_searches)
    assert "accessory.ring" not in queries
    # The live query carries the item's own rolls.
    assert '"pdps": {"min": 355.9}' in queries


def test_own_listing_does_not_lower_its_own_estimate(trade):
    own = _entry("self", GREAT_DAGGER, price=(1, "exalted"))
    _, client, advisor = trade(stash=DUMP[:1], comparables=[own, *_comparables(210, 230, 250)])
    report = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor)
    assert report.entries[0].securable_min_exalted == 210
    assert report.entries[0].estimated_exalted == 230

    corrupted = _entry("dagger", {**GREAT_DAGGER, "corrupted": True}, price=(1, "exalted"))
    _, client, advisor = trade(stash=[corrupted], comparables=[own])
    entry = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor).entries[0]
    assert entry.live_priced is True
    assert entry.estimated_exalted is None
    assert entry.comparable_count == 0
    assert "by hand" in entry.recommended_next_step


def test_underpriced_needs_both_the_ratio_and_the_minimum(trade):
    _, client, advisor = trade(stash=DUMP[:1], comparables=_comparables(9, 10, 11))
    report = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor)
    assert report.entries[0].estimated_exalted == 10
    assert report.entries[0].underpriced_alert is False
    report = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor, min_exalted=5)
    assert report.entries[0].underpriced_alert is True


def test_strong_open_affix_rare_is_a_craft_candidate(trade):
    open_boots = {**GREAT_BOOTS, "explicitMods": GREAT_BOOTS["explicitMods"][:3]}
    _, client, advisor = trade(stash=[_entry("open", open_boots)])
    entry = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor).entries[0]
    assert entry.bucket == "craft_finish_ev"
    assert entry.open_prefixes + entry.open_suffixes >= 1
    assert entry.recommended_next_step.startswith("Finish")

    corrupted = {**open_boots, "corrupted": True}
    _, client, advisor = trade(stash=[_entry("open", corrupted)])
    entry = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor).entries[0]
    assert entry.bucket == "sell_instant"


def test_unrevealed_item_goes_to_the_unveil_bucket(trade):
    veiled = {**GREAT_BOOTS, "veiledMods": ["Suffix01"]}
    veiled["explicitMods"] = GREAT_BOOTS["explicitMods"][:3]
    _, client, advisor = trade(stash=[_entry("veiled", veiled)])
    entry = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor).entries[0]
    assert entry.bucket == "high_variance_id_or_unveil"
    assert "Well of Souls" in entry.recommended_next_step


def test_kakao_realm_links_to_the_kakao_trade_site(trade, monkeypatch):
    monkeypatch.setenv("POE2_REALM", "kakao")
    _, client, advisor = trade()
    report = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor, league="정복자")
    prefix = "https://poe.kakaogames.com/trade2/search/poe2/Conquerors%20of%20Wraeclast/"
    assert report.search_url.startswith(prefix)
    assert all(entry.trade_url.startswith(prefix) for entry in report.entries)


def test_top_n_and_offline_mode_limit_network_use(trade):
    server, client, advisor = trade()
    report = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor, top_n=1)
    assert report.live_priced_count == 1
    assert sum(entry.live_priced for entry in report.entries) == 1
    assert any("top 1" in note for note in report.notes)

    fetched = scanner.fetch_account_stash_items(ACCOUNT, client=client)
    before = len(server.cookies)

    class NoNetwork(TradeAdvisor):
        def price_check_item(self, *args: Any, **kwargs: Any) -> Any:
            raise AssertionError("offline scans must not price")

        _get_economy = _get_trade2 = price_check_item

    offline = scanner.scan_stash_items(fetched.items, advisor=NoNetwork(), live_trade=False)
    assert len(server.cookies) == before
    assert [e.local_score for e in offline.entries] == sorted(
        (e.local_score for e in offline.entries), reverse=True
    )
    assert all(e.estimated_exalted is None and not e.live_priced for e in offline.entries)
    assert len(offline.culled) == 1


def test_currency_is_priced_after_rares(trade):
    _, client, advisor = trade()
    report = scanner.scan_public_stash(ACCOUNT, client=client, advisor=advisor, rares_only=False)
    orb = report.entries[-1]
    assert "Divine Orb" in orb.item_label
    assert orb.stack_size == 7
    # The whole stack is worth more than any Rare here and still ranks below them.
    assert orb.estimated_exalted == 7 * 230
    assert orb.underpriced_alert is False
    assert orb.bucket == "sell_instant"
    assert "Currency Exchange" in orb.recommended_next_step


def test_rate_limit_waits_within_budget_then_returns_partial_results(trade):
    _, client, advisor = trade()
    items = scanner.fetch_account_stash_items(ACCOUNT, client=client).items
    real = advisor.price_check_item
    calls = []

    def limited(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        if len(calls) == 2:
            raise TradeRateLimited(40)
        return real(*args, **kwargs)

    advisor.price_check_item = limited
    report = scanner.scan_stash_items(items, advisor=advisor)
    assert report.live_priced_count == 1
    assert report.retry_after_seconds == 40
    assert len(report.entries) == 3

    calls.clear()
    slept: list[float] = []
    report = scanner.scan_stash_items(
        items, advisor=advisor, rate_limit_wait_seconds=60, sleep=slept.append
    )
    assert slept == [40]
    assert report.live_priced_count == 3
    assert report.retry_after_seconds is None


# ---------------------------------------------------------------- build comparison


class FakeBuildService:
    def __init__(self, dps: float, ehp: float, *, brick: bool = False, ready: bool = True):
        self.bridge = SimpleNamespace(paths=SimpleNamespace(is_ready=ready))
        self.result = SimpleNamespace(full_dps_pct=dps, total_ehp_pct=ehp, is_brick=brick)
        self.loaded: list[tuple[Any, str]] = []
        self.evaluated: list[str] = []

    def load_build(self, source: Any, *, slot: str) -> None:
        self.loaded.append((source, slot))

    def diff_item(self, text: str, *, slot: str, price_exalted: float | None) -> Any:
        assert slot == scanner.BUILD_SCAN_SLOT
        self.evaluated.append(text)
        return self.result


def _build_scan(service: Any, items: list[dict[str, Any]], **options: Any) -> Any:
    return scanner.scan_stash_items(
        [_stash_item(item) for item in items],
        live_trade=False,
        eval_build=True,
        build_service=service if callable(service) else lambda: service,
        **options,
    )


@pytest.mark.parametrize(
    ("dps", "ehp", "brick", "upgrade"),
    [
        (4.2, 0.5, False, True),
        (0.0, 3.0, False, True),
        (0.9, 2.9, False, False),
        (30.0, -25.0, False, False),
        (12.0, 5.0, True, False),
    ],
)
def test_build_upgrade_flag(dps, ehp, brick, upgrade):
    service = FakeBuildService(dps, ehp, brick=brick)
    report = _build_scan(service, [GREAT_BOOTS], build_path="build.xml")
    entry = report.entries[0]
    # The supplied build is loaded beside the player's own slot, never over it.
    assert service.loaded == [("build.xml", "stash_scan")]
    assert (entry.build_dps_pct, entry.build_ehp_pct) == (dps, ehp)
    assert entry.is_build_upgrade is upgrade
    assert entry.recommended_next_step.startswith("Try it on your build") is upgrade


def test_build_check_skips_items_that_cannot_be_worn():
    service = FakeBuildService(5, 5)
    waystone = _item("Waystone (Tier 16)", name="Doomed Trail")
    report = _build_scan(service, [GREAT_BOOTS, waystone], build_path="build.xml")
    assert len(service.evaluated) == 1
    assert _by_label(report, "Doomed Trail").build_dps_pct is None


def test_missing_pob_or_build_becomes_a_note(isolated):
    def broken() -> Any:
        raise RuntimeError("no runtime")

    not_ready = FakeBuildService(5, 5, ready=False)
    not_loaded = FakeBuildService(5, 5)
    for service, message in (
        (broken, "no runtime"),
        (not_ready, "bootstrap pob2"),
        (not_loaded, "No PoB2 build loaded"),
    ):
        report = _build_scan(service, [GREAT_BOOTS])
        assert len(report.entries) == 1
        assert report.entries[0].is_build_upgrade is False
        assert any(message in note for note in report.notes)


# ---------------------------------------------------------------- clipboard collector

KOREAN_KRIS = """아이템 종류: 단검
아이템 희귀도: 희귀
황혼 송곳니
영체 크리스
--------
물리 피해: 138~314 (증강)
치명타 명중 확률: 22.80% (증강)
초당 공격 횟수: 1.75
--------
아이템 레벨: 82
--------
물리 피해 26~45 추가
물리 피해 162% 증가
치명타 확률 38% 증가 (분열)
공격 속도 24% 증가
--------
분열된 아이템
"""
ENGLISH_BOOTS = """Item Class: Boots
Rarity: Rare
Wind Stride
Wrapped Sandals
--------
Energy Shield: 180 (augmented)
--------
Item Level: 82
--------
35% increased Movement Speed
+140 to maximum Life
+42% to Fire Resistance
+41% to Lightning Resistance
"""


def _reader(*texts: str | None) -> Callable[[], str | None]:
    queue = list(texts)

    def read() -> str | None:
        if not queue:
            raise KeyboardInterrupt
        text = queue.pop(0)
        if text == "<image>":
            raise ValueError("The clipboard has no text.")
        return text

    return read


def test_collector_reads_both_languages_and_drops_repeats():
    seen = []
    items = scanner.collect_clipboard_items(
        reader=_reader(
            "my password", KOREAN_KRIS, KOREAN_KRIS, None, "<image>", ENGLISH_BOOTS,
            KOREAN_KRIS.replace("\n", "\r\n"),
        ),
        sleep=lambda _s: None,
        on_item=lambda number, item, score: seen.append((number, item, score)),
    )  # fmt: skip
    assert [item.parsed_item.base_type for item in items] == ["Spectral Kris", "Wrapped Sandals"]
    assert items[0].raw_text == KOREAN_KRIS
    assert [number for number, _, _ in seen] == [1, 2]
    assert all(score.local_score > 60 for _, _, score in seen)

    report = scanner.scan_stash_items(items, live_trade=False)
    assert len(report.entries) == 2


def test_collector_stop_conditions():
    copies = [ENGLISH_BOOTS.replace("+140", f"+{n}") for n in range(100, 110)]
    few = scanner.collect_clipboard_items(
        reader=_reader(*copies), sleep=lambda _s: None, max_items=3
    )
    assert len(few) == 3

    slept: list[float] = []
    idle = scanner.collect_clipboard_items(
        reader=lambda: ENGLISH_BOOTS, sleep=slept.append, idle_timeout=2, poll_interval=0.5
    )
    assert len(idle) == 1
    assert sum(slept) == 2

    def interrupted(_seconds: float) -> None:
        raise KeyboardInterrupt

    stopped = scanner.collect_clipboard_items(reader=_reader(ENGLISH_BOOTS), sleep=interrupted)
    assert len(stopped) == 1


def test_system_reader_starts_a_process_only_after_a_change(monkeypatch):
    tokens = iter([1, 1, 2, 2, 3])
    reads = []
    monkeypatch.setattr(_system_clipboard, "_clipboard_command", lambda: ["clip"])
    monkeypatch.setattr(_system_clipboard, "clipboard_change_token", lambda: next(tokens))

    def read_system_clipboard() -> str:
        reads.append(1)
        if len(reads) == 2:
            raise ValueError("Could not read the system clipboard") from OSError("busy")
        return "text"

    monkeypatch.setattr(_system_clipboard, "read_system_clipboard", read_system_clipboard)
    read = scanner._system_clipboard_reader()
    assert read() == "text"
    assert read() is None
    with pytest.raises(ValueError):
        read()
    assert read() == "text"  # Same copy, read again after the failure.
    assert read() == "text"


# ---------------------------------------------------------------- CLI and MCP


def _invoke(*args: str) -> Any:
    return CliRunner().invoke(app, ["trade", "stash", *args], env={"COLUMNS": "200"})


@pytest.mark.parametrize("command", ["scan", "collect"])
def test_cli_help(command):
    result = _invoke(command, "--help")
    assert result.exit_code == 0
    for option in ("--min-score", "--include-currency", "--eval-build", "--no-live-trade"):
        assert option in result.output


def test_cli_scan_json_and_table(trade):
    trade()
    result = _invoke("scan", "--account", ACCOUNT, "--tab", "덤프", "--league", "정복자", "--json")
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["account"] == ACCOUNT
    assert data["league"] == LEAGUE
    assert data["entries"][0]["bucket"] == "jackpot_underpriced"
    assert data["counts_by_bucket"]["jackpot_underpriced"] == 1

    table = _invoke("scan", "--account", ACCOUNT)
    assert table.exit_code == 0, table.output
    assert "🔥저평가" in table.output
    assert "덤프 1ex (3, 7)" in table.output
    assert "https://www.pathofexile.com/trade2/search/poe2/" in table.output


def test_cli_scan_reads_a_saved_dump(trade, tmp_path):
    server, _, _ = trade()
    dump = tmp_path / "dump.txt"
    dump.write_text(f"{KOREAN_KRIS}\n\n{ENGLISH_BOOTS}", encoding="utf-8")
    result = _invoke("scan", "--file", str(dump), "--no-live-trade", "--json")
    assert result.exit_code == 0, result.output
    assert len(json.loads(result.stdout)["entries"]) == 2
    assert not server.searches

    assert _invoke("scan", "--json").exit_code == 1
    assert _invoke("scan", "--file", str(dump), "--tab", "x", "--json").exit_code == 1


def test_cli_collect_scores_saves_and_scans(trade, tmp_path, monkeypatch):
    trade()
    read = _reader(KOREAN_KRIS, ENGLISH_BOOTS)
    monkeypatch.setattr(scanner, "_system_clipboard_reader", lambda: read)
    monkeypatch.setattr(scanner.time, "sleep", lambda _s: None)
    saved = tmp_path / "items.txt"
    result = _invoke("collect", "--max-items", "2", "--save", str(saved), "--json")
    assert result.exit_code == 0, result.output
    assert len(json.loads(result.stdout)["entries"]) == 2
    assert "[1] " in result.stderr and "점 | Rare" in result.stderr
    items, notes = scanner.stash_items_from_dump(saved.read_text(encoding="utf-8"))
    assert len(items) == 2
    assert notes == []


def test_mcp_tool_scans_a_public_stash(trade):
    trade()
    result = trade_tools.poe2_scan_public_stash(ACCOUNT, tab="덤프", top_n=1)
    assert result["entries"][0]["bucket"] == "jackpot_underpriced"
    assert result["live_priced_count"] == 1

    failed = trade_tools.poe2_scan_public_stash("  ")
    assert failed["ok"] is False
