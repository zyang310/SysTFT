"""Readable labels for action indices, for agents that pick from a list.

The flat action space names operands by slot number (``BUY(2)``,
``EQUIP(item=1, unit=4)``). A language model picking from a numbered list
needs the champion, unit and item names those slots hold right now, so a label
is only valid for the state it was built from.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rl.action import ActionKind

if TYPE_CHECKING:
    from rl.env import TFTEnv


def _where(env: "TFTEnv", slot: int) -> str:
    helper = env.action_space_helper
    hex_ = helper.hex_for_slot(slot)
    if hex_ is not None:
        return f"board ({hex_.q},{hex_.r})"
    return f"bench {helper.bench_index_for_slot(slot)}"


def _unit(env: "TFTEnv", slot: int) -> str:
    unit = env.executor.unit_at(env.player, slot)
    return unit.name if unit is not None else "(empty)"


def describe_action(env: "TFTEnv", index: int) -> str:
    """Describe action ``index`` against the env's current state."""
    action = env.action_space_helper.decode(index)
    player = env.player
    config = env.config
    match action.kind:
        case ActionKind.BUY_WISP:
            offer = player.wisp_state.offer
            if offer is None:
                return "Buy Wisp"
            wisp = env.data.wisps[offer.definition_id]
            variant = "" if offer.variant == "base" else f"{offer.variant.title()} "
            return f"Buy {variant}{wisp.display_name} Wisp ({wisp.price_gold}g)"
        case ActionKind.BUY:
            champion_id = player.shop.slots[action.a]
            if champion_id is None:
                return f"Buy shop slot {action.a} (empty)"
            champion = env.data.champions[champion_id]
            return f"Buy {champion.display_name} ({champion.cost}g) from shop slot {action.a}"
        case ActionKind.SELL:
            return f"Sell {_unit(env, action.a)} from {_where(env, action.a)}"
        case ActionKind.SELECT:
            return f"Select {_unit(env, action.a)} on {_where(env, action.a)} to move it"
        case ActionKind.PLACE:
            selected = env.executor.selected
            mover = _unit(env, selected) if selected is not None else "(nothing selected)"
            label = f"Move {mover} to {_where(env, action.a)}"
            occupant = env.executor.unit_at(player, action.a)
            if occupant is not None and action.a != selected:
                label += f", swapping with {occupant.name}"
            return label
        case ActionKind.EQUIP:
            bag = player.item_bag
            item = bag[action.a].display_name if action.a < len(bag) else f"bag slot {action.a}"
            return f"Equip {item} on {_unit(env, action.b)} at {_where(env, action.b)}"
        case ActionKind.PICK_AUGMENT:
            offer = player.augment_offer
            name = offer[action.a].display_name if action.a < len(offer) else f"choice {action.a}"
            return f"Pick augment {name}"
        case ActionKind.PICK_OFFERING:
            offer = player.realm_offer
            if action.a >= len(offer):
                return f"Pick carousel choice {action.a}"
            pick = offer[action.a]
            label = f"Pick carousel {env.data.champions[pick.champion_id].display_name}"
            if pick.component_id is not None:
                label += f" with {env.data.items[pick.component_id].display_name}"
            return label
        case ActionKind.REROLL:
            return f"Reroll shop ({config.reroll_cost}g)"
        case ActionKind.BUY_XP:
            gold, xp = player.xp_purchase()
            return f"Buy {xp} XP ({gold}g)"
        case ActionKind.END_PLANNING:
            return "End planning"
    # Set 18 mechanics (Alpha, Emerald, anvils, Sprykin, artifacts, chests,
    # Elderwood) keep the engine's operand form until a harness needs more.
    return repr(action)


__all__ = ["describe_action"]
