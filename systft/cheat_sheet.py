"""Select sections of the generated planner reference."""

import re

_HEADINGS = {
    "Champions": "champions",
    "Traits": "traits",
    "Items": "items",
    "Shop odds by level": "shop_odds",
    "XP and economy": "xp_and_economy",
    "Mechanics the agent can act on": "mechanics",
    "Gold and HP rules": "gold_and_hp",
    "Strategy primer": "strategy_primer",
    "Utility items": "utility_items",
    "Meta comps from the live game": "live_meta",
    "Sim results": "sim_results",
}
SECTIONS = tuple(_HEADINGS.values())
_SECTION_HEADING = re.compile(r"(?m)^## ([^\n]+)$|^### (Sim results)$")


def section_selection(config: dict) -> tuple[str, ...] | None:
    selected = config.get("agents", {}).get("cheat_sheet_sections")
    if selected is None:
        return None
    if (
        not isinstance(selected, list)
        or not selected
        or any(key not in SECTIONS for key in selected)
        or len(selected) != len(set(selected))
    ):
        raise ValueError(
            "cheat_sheet_sections must be a nonempty list of distinct section keys"
        )
    return tuple(key for key in SECTIONS if key in selected)


def select_sections(sheet: str, selected: tuple[str, ...] | None) -> str:
    if selected is None:
        return sheet
    headings = list(_SECTION_HEADING.finditer(sheet))
    blocks = {}
    for pos, heading in enumerate(headings):
        title = next(part for part in heading.groups() if part is not None)
        base, _, _ = title.partition(" (")
        key = _HEADINGS.get(base)
        if key is None:
            continue
        end = headings[pos + 1].start() if pos + 1 < len(headings) else len(sheet)
        if key in blocks:
            raise ValueError(f"duplicate cheat sheet section: {key}")
        blocks[key] = sheet[heading.start() : end]
    missing = set(selected) - blocks.keys()
    if missing:
        raise ValueError(f"missing cheat sheet sections: {sorted(missing)}")
    return sheet[: headings[0].start()] + "".join(blocks[key] for key in selected)
