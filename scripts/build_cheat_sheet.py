"""Generate the agents' reference files from data/ (D-14, D-15, D-31).

    python scripts/build_cheat_sheet.py          # write prompts/
    python scripts/build_cheat_sheet.py --check  # fail if prompts/ is stale

Writes, deterministically:
- prompts/cheat_sheet.md   the planner's sheet, with augments by tier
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
    from systft.env.tft import trait_support

    return trait_support()


def facts() -> dict:
    """Everything both sheets share, keyed and sorted for stable output."""
    config = load("config")
    traits = {t["id"]: t for t in load("traits")}
    items = {i["id"]: i for i in load("items")}
    status = engine_status()
    coverage = tomllib.loads(
        (PROMPTS / "engine_status.toml").read_text(encoding="utf-8")
    )

    def trait_name(tid: str) -> str:
        return traits[tid]["display_name"] if tid in traits else tid

    champions = sorted(load("champions"), key=lambda c: (c["cost"], c["display_name"]))
    unknown_traits = set(coverage["traits"]) - traits.keys()
    unknown_champions = set(coverage["champions"]) - {c["id"] for c in champions}
    if unknown_traits or unknown_champions:
        raise ValueError(
            f"unknown engine coverage IDs: {sorted(unknown_traits | unknown_champions)}"
        )
    version = load("VERSION")
    return {
        "version": {k: version[k] for k in ("set", "patch", "fetched_at")},
        "coverage_source": coverage["source"],
        "champions": [
            {
                "name": c["display_name"],
                "cost": c["cost"],
                "role": c.get("role"),
                "traits": [trait_name(t) for t in c["traits"]],
                **(
                    {"coverage": coverage["champions"][c["id"]]}
                    if c["id"] in coverage["champions"]
                    else {}
                ),
            }
            for c in champions
        ],
        "traits": [
            {
                "name": t["display_name"],
                "breakpoints": [b["count"] for b in t["breakpoints"]],
                "modelled": status.get(t["id"]) != "unimplemented",
                **(
                    {"coverage": coverage["traits"][t["id"]]}
                    if t["id"] in coverage["traits"]
                    else {}
                ),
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
        "mechanics": [
            *MECHANICS,
            *(f"{key}. {value}" for key, value in coverage["mechanics"].items()),
        ],
    }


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
        f"patch {v['patch']}, fetched {v['fetched_at']}).",
        f"Coverage notes use the {f['coverage_source']}.",
        "",
        "## Champions (cost · role · traits)",
        "",
    ]
    for cost in sorted({c["cost"] for c in f["champions"]}):
        lines.append(f"### {cost}-cost")
        lines.extend(
            f"- {c['name']} · {c['role']} · {', '.join(c['traits'])}"
            + (f" · {c['coverage']}" if "coverage" in c else "")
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
        if "coverage" in t:
            flag += f" [migration check incomplete] {t['coverage']}"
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
    lines += ["", "## Augments by tier", ""]
    for tier, names in augments_by_tier().items():
        lines.append(f"- {tier.title()} ({len(names)}): {', '.join(names)}")
    return "\n".join(lines) + "\n"


def jev_sheet(f: dict) -> str:
    return json.dumps(f, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def plan_menus() -> str:
    """EconStrategy presets copied from rl/opponents.py, plus replan conditions."""
    from systft.env.tft import economy_presets

    out = [
        "# Generated by scripts/build_cheat_sheet.py. Do not edit.",
        "# Economy presets are tft_rl's EconStrategy values (rl/opponents.py).",
        "",
        "replan_conditions = [",
        *(f'    "{c}",' for c in REPLAN_MENU),
        "]",
    ]
    for name, preset in economy_presets().items():
        out += ["", f"[econ.{name}]"]
        out.append(
            "level_targets = { "
            + ", ".join(f'"{k}" = {v}' for k, v in preset["level_targets"].items())
            + " }"
        )
        out.append(
            "roll_floors = { "
            + ", ".join(f'"{k}" = {v}' for k, v in preset["roll_floors"].items())
            + " }"
        )
    return "\n".join(out) + "\n"


def build() -> dict[Path, str]:
    f = facts()
    return {
        PROMPTS / "cheat_sheet.md": sol_sheet(f),
        PROMPTS / "cheat_sheet_jev.json": jev_sheet(f),
        PROMPTS / "plan_menus.toml": plan_menus(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    outputs = build()
    stale = [
        p for p, text in outputs.items() if not p.is_file() or p.read_text() != text
    ]
    if args.check:
        for path in stale:
            print(f"stale: {path.relative_to(REPO_ROOT)}")
        return 1 if stale else 0
    PROMPTS.mkdir(exist_ok=True)
    for path, text in outputs.items():
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(REPO_ROOT)} ({len(text)} chars)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
