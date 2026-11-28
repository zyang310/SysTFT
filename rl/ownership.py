"""Pure visibility views for owned52 provenance; no Unit allocation or authority."""
from types import SimpleNamespace

from engine.hexgrid import Board, Hex
from engine.wisp_ownership import (
    compile_wisp_ownership_capabilities,
    temporary_unit_policy_facts,
    validate_owned_wisp_ownership_facts,
)
from engine.wisps import WispError


def public_temporary_from_primitive(data, raw, *, champion_id, star_level, items):
    if raw is None:
        return None
    if type(raw) is not dict or set(raw) != {"history_known", "temporary_native", "belt_count"}:
        raise WispError("invalid public temporary fields")
    known, native, count = raw["history_known"], raw["temporary_native"], raw["belt_count"]
    caps = compile_wisp_ownership_capabilities(data)
    if (type(known) is not bool or type(native) is not bool or type(count) is not int
            or count < 0 or count > min(caps.belt_count or 0, data.config.max_items_per_unit)
            or (not known and (native or count))):
        raise WispError("invalid public temporary facts")
    if native:
        defs = [c for c in caps.definitions.values() if c.effect_id == "wisp_temporary_champion"]
        if not defs or data.champions[champion_id].cost != defs[0].params["UnitTier"] or star_level != defs[0].params["StarLevel"]:
            raise WispError("public temporary native differs from source")
    if count:
        defs = [c for c in caps.definitions.values() if c.effect_id == "wisp_temporary_items"]
        if not defs or len(items) < count or any(item.id != defs[0].params["ItemId"] for item in items[-count:]):
            raise WispError("public temporary Belt suffix differs")
    return known, native, count / (caps.belt_count or 1)


def temporary_observation_facts(data, unit):
    supplied = getattr(unit, "observed_temporary_facts", None)
    return supplied if supplied is not None else temporary_unit_policy_facts(data, unit)


def validate_ownership_value_view(data, state, rows, *, level, augments, item_bag,
                                  wisp_state, paid_state, effect_state, shop, offgrid=()):
    """Rows are (position-or-None, bench-index-or-None, value unit), no live refs."""
    if not compile_wisp_ownership_capabilities(data).enabled:
        return None
    board, bench = {}, [None] * data.config.bench_size
    explicit = {Hex(*position) for position,index,u in rows if index is None and position is not None}
    free = [h for h in sorted(Board().half_board_hexes(0)) if h not in explicit]
    for position,index,u in rows:
        if index is None:
            h = Hex(*position) if position is not None else free.pop(0)
            board[h] = u
        else:
            if index >= len(bench):
                raise WispError("temporary ownership bench exceeds fixed homes")
            bench[index] = u
    owner = SimpleNamespace(data=data, config=data.config, level=level,
        augments=augments, item_bag=item_bag, board=board, bench=bench,
        all_units=[*board.values(), *(u for u in bench if u is not None), *offgrid],
        wisp_ownership_state=state, wisp_state=wisp_state,
        wisp_combat_state=paid_state, wisp_effect_state=effect_state, shop=shop)
    validate_owned_wisp_ownership_facts(owner)
    return owner
