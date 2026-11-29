"""Generate the agents' reference files from data/ (D-14, D-15, D-31).

    python scripts/build_cheat_sheet.py          # write prompts/
    python scripts/build_cheat_sheet.py --check  # fail if prompts/ is stale

Writes, deterministically:
- prompts/cheat_sheet_sol.md   the planner's sheet, with augments by tier,
                               the gold and HP rules, the strategy primer
                               (strategy_primer.md), the utility items and the
                               live-game meta snapshot (meta_comps.toml)
- prompts/cheat_sheet_jev.json the same facts minus augments, as JSON for Jev
- prompts/plan_menus.toml      the menus DecisionPlanner chooses from

Never edit those files by hand. Which traits the engine models comes from
engine.trait_capabilities, so it can't drift from the simulator.
"""

import argparse
import json
import logging
import sys
import tomllib
from collections import defaultdict
from difflib import unified_diff
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA = REPO_ROOT / "data"
PROMPTS = REPO_ROOT / "prompts"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Conditions DecisionPlanner may put in a plan's replan_if (D-31). Plain
# language, because the executor turns each one into a yes/no question (D-28).
REPLAN_MENU = (
    "HP is below 40",
    "HP is below 20",
    "We have lost 3 or more fights in a row",
    "The carry is still 1-star at stage 4",
    "Fewer than 2 of the target units are on the board at stage 4",
    "Gold is below 10 at the level target round",
    "Two or more opponents are building the same target units",
    "The board is weaker than most opponents' boards",
)

MECHANICS = (
    "Lucky Item Chest: when a chest is offered, actions labelled "
    "'Take <item> from the Lucky Item Chest' pick its reward. The choice is "
    "required before planning can end.",
    "Elderwood: Elderwood plants sit on the board; actions labelled "
    "'Move Elderwood <plant> from (q,r) to (q,r)' reposition them.",
    "AUTO_PLACE fills the board from the bench with the strongest units, "
    "using the engine's placement rules. Prefer it to hand placement.",
    "Placing a unit by hand is two actions: 'Select' the unit, then 'Place' it.",
)


def load(name: str):
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


def engine_status() -> dict[str, str]:
    """Trait id -> support mode, from the engine itself."""
    logging.getLogger("engine.loader").setLevel(logging.ERROR)
    from engine.loader import load_all
    from engine.trait_capabilities import trait_capability
    from systft.env.tft import TftEnvironment

    # Some traits (Coven, Elderwood, Greenfather) register their behaviour
    # only when a game is built, so ask after one exists.
    TftEnvironment(clock_mode="sim").reset(0)
    data = load_all(DATA)
    return {tid: trait_capability(data, tid).mode for tid in sorted(data.traits)}


# Utility items the primer explains (D-57), by display name in
# data/native_items183.json. What each does comes from its InstantUse there.
UTILITY_ITEMS = (
    "Item Remover",
    "Golden Item Remover",
    "Reforger",
    "Champion Duplicator",
    "Lesser Champion Duplicator",
    "Tiny Champion Duplicator",
)
_UTILITY_EFFECTS = {
    "remove_items": "returns every removable item on the unit to the bag, "
    "so it can go on another unit",
    "reforge_items": "swaps each item on the unit for a random item of the same "
    "kind (component for component, completed for completed)",
    "duplicate_champion": "adds a copy of that champion from the shared pool",
}


def gold_hp_rules() -> list[str]:
    """The economy and damage rules behind the primer, from config.json (D-57)."""
    c = load("config")
    interest_every, cap = c["interest_per_gold"], c["interest_cap"]
    breakpoints = ", ".join(str(interest_every * n) for n in range(1, cap + 1))
    ramp = ", ".join(f"{r}: {g}" for r, g in c["income_ramp"].items())
    streak = ", ".join(f"{n} in a row +{g}" for n, g in c["streak_bonus"])
    damage = ", ".join(
        f"stage {s}: {d}" for s, d in c["stage_base_damage"].items() if 2 <= int(s) <= 7
    )
    augments = ", ".join(f"{s}-{r}" for s, r in c["augments"]["rounds"])
    rounds = c["round_structure"]
    return [
        "",
        "## Gold and HP rules",
        "",
        f"- Base income: {c['base_income']} gold a round, except {ramp}.",
        f"- Interest: +1 gold per {interest_every} held when planning ends, up to "
        f"+{cap}, so the breakpoints are {breakpoints}. It's paid before the "
        f"round's income, and gold above {interest_every * cap} earns nothing.",
        f"- Streaks: {streak} gold. Win streaks and loss streaks pay the same. "
        f"A PvP win also pays +{c['pvp_win_gold']}.",
        f"- Losing a fight costs the stage's base damage plus "
        f"{c['damage_per_surviving_unit']} per enemy unit still standing, at "
        f"least {c['minimum_round_damage']}. Base damage: {damage}. Everyone "
        f"starts at {c['starting_hp']} HP.",
        f"- Rounds: stage 1 has {rounds['stage_one_rounds']}, later stages "
        f"{rounds['rounds_per_stage']}. Augments are offered at {augments}; a "
        "carousel is offered at x-4 from 2-4 on.",
        f"- XP: +{c['passive_xp_per_round']} a round. Board slots equal your level; "
        f"the bench holds {c['bench_size']}; a unit holds up to "
        f"{c['max_items_per_unit']} items.",
    ]


def utility_section() -> list[str]:
    """What the utility items do in this simulator (D-57)."""
    native = load("native_items183")["items"]
    by_name = {
        i["display_name"]: i
        for i in (native.values() if isinstance(native, dict) else native)
    }
    lines = ["", "## Utility items", ""]
    for name in UTILITY_ITEMS:
        if name not in by_name:
            raise ValueError(f"utility item {name!r} is not in native_items183.json")
        params = by_name[name]["params"]
        effect = _UTILITY_EFFECTS[params["InstantUse"]]
        if "ChampionCosts" in params:
            costs = params["ChampionCosts"]
            effect += (
                " (any cost)"
                if len(costs) == 5
                else f" (costs {', '.join(map(str, costs))} only)"
            )
        reuse = " Reusable." if params.get("Reusable") else ""
        lines.append(f"- {name}: equip it on a unit; it {effect}.{reuse}")
    return lines


def strategy_primer() -> list[str]:
    """The hand-kept primer (prompts/strategy_primer.md) minus its header (D-57)."""
    text = (PROMPTS / "strategy_primer.md").read_text(encoding="utf-8")
    if text.startswith("<!--"):
        text = text.split("-->", 1)[1]
    return ["", "## Strategy primer", "", *text.strip().splitlines()]


def facts() -> dict:
    """Everything both sheets share, keyed and sorted for stable output."""
    config = load("config")
    traits = {t["id"]: t for t in load("traits")}
    items = {i["id"]: i for i in load("items")}
    status = engine_status()

    def trait_name(tid: str) -> str:
        return traits[tid]["display_name"] if tid in traits else tid

    champions = sorted(load("champions"), key=lambda c: (c["cost"], c["display_name"]))
    return {
        "version": {k: load("VERSION")[k] for k in ("set", "patch", "fetched_at")},
        "champions": [
            {
                "name": c["display_name"],
                "cost": c["cost"],
                "role": c.get("role"),
                "traits": [trait_name(t) for t in c["traits"]],
            }
            for c in champions
        ],
        "traits": [
            {
                "name": t["display_name"],
                "breakpoints": [b["count"] for b in t["breakpoints"]],
                "modelled": status.get(t["id"]) != "unimplemented",
            }
            for t in sorted(traits.values(), key=lambda t: t["display_name"])
        ],
        "items": [
            {
                "name": i["display_name"],
                "category": i["category"],
                "recipe": [items[part]["display_name"] for part in i["recipe"]],
            }
            for i in sorted(
                items.values(), key=lambda i: (i["category"], i["display_name"])
            )
            if i["category"] in ("component", "advanced", "emblem")
        ],
        "shop_odds": {
            level: dict(zip(("1", "2", "3", "4", "5"), odds, strict=True))
            for level, odds in sorted(
                config["shop_odds"].items(), key=lambda kv: int(kv[0])
            )
        },
        "xp_to_next_level": config["xp_to_next_level"],
        "economy": {
            "xp_purchase": f"{config['xp_purchase_gold']} gold buys {config['xp_purchase_amount']} XP",
            "reroll_cost": config["reroll_cost"],
            "interest": f"1 gold per {config['interest_per_gold']} gold held, up to {config['interest_cap']}",
            "max_level": config["max_level"],
        },
        "mechanics": list(MECHANICS),
    }


def meta_section() -> list[str]:
    """Render prompts/meta_comps.toml, refusing names the simulator lacks (D-50)."""
    path = PROMPTS / "meta_comps.toml"
    if not path.is_file():
        return []
    meta = tomllib.loads(path.read_text(encoding="utf-8"))
    champions = {c["display_name"] for c in load("champions")}
    items = {i["display_name"] for i in load("items")}
    unknown = []
    for comp in meta["comp"]:
        unknown += [u for u in [comp["carry"], *comp["units"]] if u not in champions]
        for unit, built in comp.get("items", {}).items():
            unknown += [unit] if unit not in champions else []
            unknown += [i for i in built if i not in items]
    if unknown:
        raise ValueError(
            f"meta_comps.toml names that aren't in data/: {sorted(set(unknown))}"
        )
    lines = [
        "",
        f"## Meta comps from the live game (patch {meta['live_patch']}, "
        f"snapshot {meta['snapshot_date']})",
        "",
        "The live stats come from ranked games. The simulator uses earlier "
        "Set 18 data and scripted opponents. Use these lineups as guides, "
        "and adapt to the shop, items and augments you get.",
        "",
    ]
    for comp in sorted(meta["comp"], key=lambda c: c["avg_place"]):
        lines.append(
            f"- {comp['name']} ({comp['style']}; avg place {comp['avg_place']:.2f}, "
            f"top 4 {comp['top4']:.0%}, {comp['games']:,} games, {comp['source']}). "
            f"Carry {comp['carry']}. Board: {', '.join(comp['units'])}."
        )
        for unit, built in comp.get("items", {}).items():
            lines.append(f"  - {unit}: {', '.join(built)}")
    sim_path = PROMPTS / "meta_sim_results.json"
    if sim_path.is_file():
        sim = json.loads(sim_path.read_text(encoding="utf-8"))
        lines.extend(sim_meta_section(meta["comp"], sim))
    return lines


def sim_meta_section(comps: list[dict], sim: dict) -> list[str]:
    names = {comp["name"] for comp in comps}
    if sim["comps"].keys() != names:
        raise ValueError("sim results must cover every comp in meta_comps.toml")
    lines = [
        "",
        "### Sim results",
        "",
        f"{sim['policy']}. Dev seeds {', '.join(map(str, sim['seeds']))}. "
        f"Simulator base git SHA `{sim['git_sha']}`.",
        "",
        "| Comp | Avg place | Top 4 | Games | Failed |",
        "|---|---:|---:|---:|---:|",
    ]
    for name, stats in sorted(sim["comps"].items()):
        avg = f"{stats['avg_place']:.2f}" if stats["games"] else "—"
        top4 = f"{stats['top4']:.0%}" if stats["games"] else "—"
        lines.append(
            f"| {name} | {avg} | {top4} | {stats['games']} | {stats['failed']} |"
        )
    return lines


def augments_by_tier() -> dict[str, list[str]]:
    tiers = defaultdict(set)
    for augment in load("augments"):
        tiers[augment["tier"]].add(augment["display_name"])
    order = ("silver", "gold", "prismatic")
    return {tier: sorted(tiers[tier]) for tier in order if tier in tiers}


def sol_sheet(f: dict) -> str:
    v = f["version"]
    lines = [
        "# TFT Set 18 cheat sheet (planner)",
        "",
        f"Generated by scripts/build_cheat_sheet.py from data/ (set {v['set']}, "
        f"patch {v['patch']}, fetched {v['fetched_at']}). Do not edit.",
        "",
        "## Champions (cost · role · traits)",
        "",
    ]
    for cost in sorted({c["cost"] for c in f["champions"]}):
        lines.append(f"### {cost}-cost")
        lines.extend(
            f"- {c['name']} · {c['role']} · {', '.join(c['traits'])}"
            for c in f["champions"]
            if c["cost"] == cost
        )
        lines.append("")
    lines += [
        "## Traits (breakpoints)",
        "",
        "[engine: not modelled] means the simulator gives the trait no effect yet, "
        "so don't build around it.",
        "",
    ]
    for t in f["traits"]:
        flag = "" if t["modelled"] else " [engine: not modelled]"
        lines.append(f"- {t['name']}: {' / '.join(map(str, t['breakpoints']))}{flag}")
    lines += ["", "## Items", ""]
    for category in ("component", "advanced", "emblem"):
        lines.append(f"### {category.title()}")
        for i in f["items"]:
            if i["category"] == category:
                recipe = f" = {' + '.join(i['recipe'])}" if i["recipe"] else ""
                lines.append(f"- {i['name']}{recipe}")
        lines.append("")
    lines += ["## Shop odds by level (chance of each cost)", ""]
    lines.append("| Level | 1 | 2 | 3 | 4 | 5 |")
    lines.append("|---|---|---|---|---|---|")
    for level, odds in f["shop_odds"].items():
        cells = " | ".join(f"{round(p * 100)}%" for p in odds.values())
        lines.append(f"| {level} | {cells} |")
    lines += ["", "## XP and economy", ""]
    lines.append(
        "- XP to next level: "
        + ", ".join(
            f"{lvl}→{int(lvl) + 1}: {xp}" for lvl, xp in f["xp_to_next_level"].items()
        )
    )
    lines.extend(f"- {k.replace('_', ' ')}: {v}" for k, v in f["economy"].items())
    lines += ["", "## Mechanics the agent can act on", ""]
    lines.extend(f"- {m}" for m in f["mechanics"])
    lines += gold_hp_rules()
    lines += strategy_primer()
    lines += utility_section()
    lines += meta_section()
    lines += ["", "## Augments by tier", ""]
    for tier, names in augments_by_tier().items():
        lines.append(f"- {tier.title()} ({len(names)}): {', '.join(names)}")
    return "\n".join(lines) + "\n"


def jev_sheet(f: dict) -> str:
    return json.dumps(f, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def plan_menus() -> str:
    """EconStrategy presets copied from rl/opponents.py, plus replan conditions."""
    from rl.opponents import STRATEGIES

    out = [
        "# Generated by scripts/build_cheat_sheet.py. Do not edit.",
        "# Economy presets are tft_rl's EconStrategy values (rl/opponents.py).",
        "",
        "replan_conditions = [",
        *(f'    "{c}",' for c in REPLAN_MENU),
        "]",
    ]
    for name in sorted(STRATEGIES):
        s = STRATEGIES[name]
        out += ["", f"[econ.{name}]"]
        out.append(
            "level_targets = { "
            + ", ".join(f'"{k}" = {v}' for k, v in s.level_targets.items())
            + " }"
        )
        out.append(
            "roll_floors = { "
            + ", ".join(f'"{k}" = {v}' for k, v in s.roll_floors.items())
            + " }"
        )
    return "\n".join(out) + "\n"


def build() -> dict[Path, str]:
    f = facts()
    return {
        PROMPTS / "cheat_sheet_sol.md": sol_sheet(f),
        PROMPTS / "cheat_sheet_jev.json": jev_sheet(f),
        PROMPTS / "plan_menus.toml": plan_menus(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument(
        "--diff", action="store_true", help="Preview changes without writing files"
    )
    args = parser.parse_args(argv)
    outputs = build()
    stale = [
        p for p, text in outputs.items() if not p.is_file() or p.read_text() != text
    ]
    if args.check:
        for path in stale:
            print(f"stale: {path.relative_to(REPO_ROOT)}")
        return 1 if stale else 0
    if args.diff:
        for path in stale:
            name = str(path.relative_to(REPO_ROOT))
            previous = (
                path.read_text().splitlines(keepends=True) if path.is_file() else []
            )
            sys.stdout.writelines(
                unified_diff(
                    previous, outputs[path].splitlines(keepends=True), name, name
                )
            )
        return 0
    PROMPTS.mkdir(exist_ok=True)
    for path in stale:
        text = outputs[path]
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(REPO_ROOT)} ({len(text)} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
