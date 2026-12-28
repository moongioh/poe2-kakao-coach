---
name: poe2brain
description: Ground PoE2 mechanics, PoB2 builds, trade, crafting, poe.ninja and loot filters in tool results.
license: MIT
---

# poe2brain

Trade2 defaults to Instant Buyout Only (`status="securable"`) unless the user opts out.

Start with `poe2_status`. Honor `_runtime_notices` and relay upgrade/reload hints. If realm is unset, ask `kakao` (`poe.kakaogames.com/trade2`), `international`, or `cn` (国服), then call `knowledge` → `poe2_init(realm=...)`. `kakao` defaults `lang=ko` and uses live Trade2; use `names_zh` for `cn` and skip international markets.

Search data/wiki/campaign via `poe2_search_knowledge`. Default **Softcore Trade** unless HC/SSF. Scan sleepers via `knowledge` → `poe2_scan_sleepers`. Audit builds via `poe2_pob_audit(source=...)` (never rank `sheet_dps_unreliable: true` by raw DPS alone), search `poe2_ninja_search`, scan public stashes via `poe2_scan_public_stash`, and curate Top 2–3 buys via `poe2_trade_link(curate=true, top_k=3)` (or `shopping_list=[...]`). For `kakao`/international buys, show Top 2–3 value picks (`item_name`, `seller_account`, all mod layers incl. `runeMods`/`enchantMods`/sockets/quality, price, rationale, account-pinned `buy_url` + `fallback_search_url`, verify before buying) via dual-pass (relay pass-2 warnings; never dump raw lists or invent picks when 0–1 match). For `cn` (`top_picks=[]`), rank copied items offline (`poe2_parse_item` / `poe2 trade import-text` / `poe2_plan_upgrades`) and note missing links. Keep missing values null. No POESESSID, memory reads, or input automation.

Use `poe2_module(action="list")`, then `action="describe", module="pob"`. Try `poe2_module(action="call", module="pob", tool="poe2_pob_stats", args={"slot":"main"})`. In `full`, use MCP `tools/list` and call tools directly. Read only the matching workflow.

| Module | When to read |
|---|---|
| [knowledge](references/knowledge.md) | Rules, gems, items, ladder, regex, tablets and relics |
| [pob](references/pob.md) | Imports, defenses, tree, supports, comparisons and exports |
| [trade](references/trade.md) | Pricing, farming, arbitrage and upgrades |
| [crafting](references/crafting.md) | Odds, costs and next steps |
| [ninja](references/ninja.md) | Snapshots and character imports |
| [filter](references/filter.md) | Generate, restyle, validate or repair loot filters |

Run `poe2 --help`. Use `--json` with wiki, campaign, pob, econ, trade, craft, ninja, filter, auth, sync and bootstrap.
