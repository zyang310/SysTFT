"""Primal (DA_Primal18) from the 18.3/B source (runs/set18_batch_161_80/primal/NOTES.md).

Assignment is a player choice. Reaching ability level 1 (2 Primal) opens an
armory of the four blessings; reaching level 2 (4 Primal) opens another without
the one already held. A pick fills the empty tier-1 slot first, else tier 2.
Choices and Phoenix progress live on the player (native trait attributes
Stack/Stack2/Stack4/Stack5), so they persist when the trait drops and returns.
Slot k is active while the ability level is at least k; magnitudes are the same
at both levels.

Combat effects, each bound to a CT_Primal18 row:

* Turtle  -- every ally heals ``TurtleMaxHealthRatio`` of max Health every ``TurtlePeriod``.
* Bear    -- a Primal's unit-sourced damage executes a target left at or below
             ``BearExecuteThreshold`` Health (PostApply).
* Tiger   -- ``TigerDelay`` into combat, Primals gain ``TigerAttackSpeedPrimal`` and every
             other ally ``TigerAttackSpeedTeam`` (multiplicative Attack Speed).
* Phoenix -- every ``PhoenixTakedownsPerComponent`` distinct-victim Primal takedowns grant
             a random component, at most ``MaxComponents`` per game.

Integration seam (the integrator wires it; nothing here edits shared modules):
``register()`` once at import, ``resolve_offers`` before combat, ``bind_team`` from the simulator's
units-prepared callback, ``settle`` after the result is committed. A Primal
combat without a binding warns once and applies no blessing.

Projections (UNVERIFIED, preregistered as PJ1-PJ4): Turtle's first heal is one
period in; the Phoenix component is drawn uniformly at settlement and a full
bag drops it; offers are picked before combat.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from engine.effects import EffectTrigger
from engine.trait_effects import register_trait

log = logging.getLogger(__name__)

TRAIT = "DA_Primal18"
BLESSINGS = ("Turtle", "Bear", "Tiger", "Phoenix")
SLOTS = ("Tier1", "Tier2", "Augment")
# player.trait_progress keys, named after the native trait attributes they mirror.
PROGRESS = {"Tier1": "primal18_stack", "Tier2": "primal18_stack2", "Augment": "primal18_stack3",
            "Takedowns": "primal18_stack4", "Given": "primal18_stack5",
            "LevelSeen": "primal18_level_seen"}
ROWS = {"TurtleMaxHealthRatio", "TurtlePeriod", "BearExecuteThreshold", "TigerDelay",
        "TigerAttackSpeedPrimal", "TigerAttackSpeedTeam", "PhoenixTakedownsPerComponent"}
FIELDS = {"Version", "AbilityLevel", "ActiveSlots", "OpensSlot", "SelectionValues",
          "ArmoryPickCount", "ArmoryRemovesSelected", "FillOrder", "ChoiceStore", "Blessings", "Rows"}
_warned: set[str] = set()


def _warn_once(key, message):
    if key not in _warned:
        _warned.add(key)
        log.warning(message)


def _positive(value, label):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"Primal {label} must be finite and positive")
    return float(value)


def parse_primal_native(native):
    if not isinstance(native, Mapping) or set(native) != FIELDS or native["Version"] != 1:
        raise ValueError("Primal native fields differ")
    level = native["AbilityLevel"]
    if level not in (1, 2) or list(native["ActiveSlots"]) != list(SLOTS[:level]):
        raise ValueError("Primal slot activation differs")
    if (native["OpensSlot"] != SLOTS[level - 1]
            or list(native["FillOrder"]) != ["Tier1", "Augment", "Tier2"]
            or native["ChoiceStore"] != {"Tier1": "Stack", "Tier2": "Stack2", "Augment": "Stack3"}):
        raise ValueError("Primal armory slot order differs")
    values = native["SelectionValues"]
    if (set(values) != set(BLESSINGS) or len(set(values.values())) != len(BLESSINGS)
            or not all(type(v) is int and v >= 2 for v in values.values())):
        raise ValueError("Primal selection values differ")
    if native["ArmoryPickCount"] != len(BLESSINGS) or native["ArmoryRemovesSelected"] is not True:
        raise ValueError("Primal armory differs")
    rows = native["Rows"]
    if not ROWS <= set(rows):
        raise ValueError("Primal curve rows missing")
    for row in ROWS:
        _positive(rows[row], row)
    if not 0 < rows["BearExecuteThreshold"] < 1:
        raise ValueError("Primal Bear threshold must be a Health fraction")
    blessings = native["Blessings"]
    if set(blessings) != set(BLESSINGS):
        raise ValueError("Primal blessing programs differ")
    bear, tiger, phoenix = blessings["Bear"], blessings["Tiger"], blessings["Phoenix"]
    if (bear["Phase"] != "PostApply" or bear["Compare"] != "LessEqual"
            or bear["RequiredSourceTag"] != "Damage.Source.Unit"
            or bear["ExecuteApplyDamage"] not in (None, True, False)):
        raise ValueError("Primal Bear program differs")
    if tiger["Operation"] != "Multiplicitive" or tiger["EffectLevel"] != 1:
        raise ValueError("Primal Tiger program differs")
    if (type(phoenix["MaxComponents"]) is not int or phoenix["MaxComponents"] <= 0
            or phoenix["UniqueVictimsPerCombat"] is not True):
        raise ValueError("Primal Phoenix program differs")
    _positive(phoenix["TakedownWindow"], "takedown window")
    return native


# --- player side: choices and persistent progress -----------------------------


def _active_native(player):
    from engine.traits import active_traits

    breakpoint_ = active_traits(player.board_units, player.data).get(TRAIT)
    native = None if breakpoint_ is None else breakpoint_.params.get("PrimalNative")
    return None if native is None else parse_primal_native(native)


def _choice(progress, slot):
    return int(progress.get(PROGRESS[slot], 0.0))


def _name(native, value):
    for blessing, selection in native["SelectionValues"].items():
        if selection == value:
            return blessing
    return None


def _has_extra_blessing(player):
    from engine.native_trait_grants import SOURCES

    return any(
        SOURCES.get(augment.id, (None,))[0] == "PrimalAugmentNative"
        and augment == player.data.augments.get(augment.id)
        and "PrimalAugmentNative" in augment.params
        for augment in getattr(player, "augments", ())
    )


def chosen_blessings(player, native=None):
    """Blessings currently stored, by slot (None for an empty slot)."""
    native = native or _active_native(player)
    if native is None:
        return {}
    slots = SLOTS if _has_extra_blessing(player) else SLOTS[:2]
    return {slot: _name(native, _choice(player.trait_progress, slot)) for slot in slots}


def open_offer(player):
    """The blessings an armory opened by the latest level transition offers, or None.

    Source: a level change to L opens the tier-L armory while tier L is empty
    (projection: activation counts as a change). The DF filter removes every
    stored choice; the pick count covers the whole table.
    """
    native = _active_native(player)
    if native is None:
        return None
    level = native["AbilityLevel"]
    progress = player.trait_progress
    ordinary = (int(progress.get(PROGRESS["LevelSeen"], 0.0)) != level
                and _choice(progress, native["OpensSlot"]) < 2)
    additional = _has_extra_blessing(player) and _choice(progress, "Augment") < 2
    if not (ordinary or additional):
        return None
    held = {_choice(progress, slot) for slot in SLOTS}
    return tuple(b for b in BLESSINGS if native["SelectionValues"][b] not in held)


def _note_level(player):
    native = _active_native(player)
    player.trait_progress[PROGRESS["LevelSeen"]] = float(0 if native is None else native["AbilityLevel"])


def choose(player, blessing):
    """Store one pick from the open armory (GA_Primal18_ArmorySelect fill order)."""
    offer = open_offer(player)
    if offer is None or blessing not in offer:
        raise ValueError(f"Primal blessing {blessing!r} is not on offer")
    native = _active_native(player)
    has_augment = _has_extra_blessing(player)
    slot = next(s for s in native["FillOrder"]
                if (s != "Augment" or has_augment) and _choice(player.trait_progress, s) < 2)
    player.trait_progress[PROGRESS[slot]] = float(native["SelectionValues"][blessing])
    if slot != "Augment":
        _note_level(player)
    return slot


def resolve_offers(player, chooser=None, rng=None):
    """Planning-phase pick (PJ3): ``chooser(player, options)`` or a uniform ``rng`` draw."""
    offer = open_offer(player)
    if offer is None:
        _note_level(player)
        return None
    picked = chooser(player, offer) if chooser is not None else None
    if picked not in offer:
        if rng is None:
            raise ValueError("Primal offer needs a chooser or an rng")
        picked = offer[rng.randrange(len(offer))]
    return choose(player, picked)


def eligible_components(data, phoenix):
    """Component ids whose native item tags pass the Phoenix data-table filter."""
    rules = getattr(data, "loot_rules", None)
    if rules is None:
        raise ValueError("Primal Phoenix needs the native item-tag universe")

    def has(tags, wanted):
        return any(t == wanted or t.startswith(wanted + ".") for t in tags)

    out = []
    for path, tags in rules.native_item_tags.items():
        item_id = path.rsplit(".", 1)[-1]
        if (all(has(tags, t) for t in phoenix["ComponentRequiredTags"])
                and not any(has(tags, t) for t in phoenix["ComponentExcludedTags"])):
            if item_id not in data.items or not data.items[item_id].is_component:
                raise ValueError(f"Primal Phoenix component {item_id!r} is not a loaded component")
            out.append(item_id)
    if not out:
        raise ValueError("Primal Phoenix component pool is empty")
    return tuple(sorted(out))


# --- combat side ---------------------------------------------------------------


@dataclass
class PrimalBinding:
    team: int
    choices: dict
    takedowns: int
    given: int
    augment_held: bool = False
    pending_components: int = 0
    victims: set = field(default_factory=set)
    executes: int = 0
    turtle_ticks: int = 0
    tiger_applied: bool = False


def bind_team(sim, team, player):
    """Snapshot one side's stored choices and Phoenix progress for this fight."""
    progress = player.trait_progress
    binding = PrimalBinding(
        team, {slot: _choice(progress, slot) for slot in SLOTS},
        int(progress.get(PROGRESS["Takedowns"], 0.0)), int(progress.get(PROGRESS["Given"], 0.0)),
        _has_extra_blessing(player))
    sim.__dict__.setdefault("_primal_bindings", {})[team] = binding
    return binding


def settle(sim, team, player, rng, *, queue_components=None):
    """Commit Phoenix progress and deliver earned components (PJ2)."""
    binding = getattr(sim, "_primal_bindings", {}).get(team)
    if binding is None:
        return ()
    granted = []
    if binding.pending_components:
        native = sim.trait_states[team].active.get(TRAIT).params["PrimalNative"]
        phoenix = native["Blessings"]["Phoenix"]
        if queue_components is not None:
            queue_components(phoenix, binding.pending_components)
        else:
            pool = eligible_components(player.data, phoenix)
            for _ in range(binding.pending_components):
                item_id = pool[rng.randrange(len(pool))]
                if player.can_add_item(item_id):
                    player.add_item(item_id)
                    granted.append(item_id)
                else:
                    _warn_once("bag", "Primal Phoenix component dropped: the item bag is full")
    progress = player.trait_progress
    progress[PROGRESS["Takedowns"]] = float(binding.takedowns)
    progress[PROGRESS["Given"]] = float(binding.given)
    binding.pending_components = 0
    return tuple(granted)


def _active_blessings(native, binding):
    slots = (*native["ActiveSlots"], "Augment") if binding.augment_held else native["ActiveSlots"]
    return [name for slot in slots
            if (name := _name(native, binding.choices[slot])) is not None]


def _start_turtle(ctx, native, binding):
    rows = native["Rows"]
    ratio, period = rows["TurtleMaxHealthRatio"], rows["TurtlePeriod"]
    sim, team = ctx.sim, ctx.team

    def pulse():
        binding.turtle_ticks += 1
        for unit in sorted(sim.living(team), key=lambda u: u.uid):
            sim.heal(unit, unit.derived_stats().max_health * ratio, "primal_turtle")
        sim.schedule_effect(period, pulse)

    sim.schedule_effect(period, pulse)  # PJ1: first heal one period into combat.


def _start_tiger(ctx, native, binding):
    from engine.native_stats import NativeStatModifier
    from engine.traits import unit_traits
    from engine.unit import StatusEffect

    tiger, rows = native["Blessings"]["Tiger"], native["Rows"]
    sim, team = ctx.sim, ctx.team

    def fire():
        binding.tiger_applied = True
        for unit in sorted(sim.living(team), key=lambda u: u.uid):
            primal = TRAIT in unit_traits(unit)
            row = tiger["PrimalMultiplierRow"] if primal else tiger["TeamMultiplierRow"]
            modifier = NativeStatModifier("AttackSpeed", "EGameplayModOp::Multiplicitive",
                                          tiger["Channel"], rows[row],
                                          attribute_owner="TFTDamageAttributes")
            # TFTRestrictToPhase: active in Combat only; a combat-lifetime status.
            sim.apply_status(unit, StatusEffect("primal_tiger", None, native_modifiers=(modifier,)))

    sim.schedule_effect(rows["TigerDelay"], fire)


def _execute_spec(native, parent):
    from engine.native_damage import NativeDamageSpec

    bear = native["Blessings"]["Bear"]
    return NativeDamageSpec(bear["ExecuteSourceTag"], "Damage.Type.True", frozenset(bear["ExecuteTags"]),
                            bear["ExecuteCritCondition"], causal_parent_application_id=parent)


def _start_bear(ctx, native, binding):
    from engine.native_damage import tag_matches
    from engine.native_execute import execute

    bear = native["Blessings"]["Bear"]
    apply_damage = bear["ExecuteApplyDamage"]
    if apply_damage is None:
        defaults = getattr(ctx.sim.data, "native_artifacts", None)
        if defaults is None:
            raise ValueError("Primal Bear execute needs the TFTExecuteEffectComponent defaults")
        apply_damage = defaults.constructor_defaults["effect_components"]["execute"]["apply_damage"]
    threshold = native["Rows"]["BearExecuteThreshold"]
    holders = {u.uid: u for u in ctx.members}
    sim, bus = ctx.sim, ctx.sim.native_damage

    def on_damage(event):
        if event.phase != bear["Phase"] or not bus.is_active_event(event):
            return
        source, target = event.source, event.target
        if (source is None or holders.get(source.uid) is not source or not event.source_effects_allowed
                or not tag_matches(event.native_spec.packet_tags, bear["RequiredSourceTag"])):
            return
        if not target.alive or target.current_hp <= 0:
            return
        max_health = target.derived_stats().max_health
        ratio = target.current_hp / max_health if max_health > 0 else 0.0  # SafeDivide
        if ratio <= threshold:
            binding.executes += 1
            execute(sim, source, target, native_spec=_execute_spec(native, event.application_id),
                    apply_damage=apply_damage)

    bus.subscribe(on_damage)


def _start_phoenix(ctx, native, binding):
    from engine.native_takedowns import NativeTakedownWindow

    phoenix, rows = native["Blessings"]["Phoenix"], native["Rows"]
    per = int(rows["PhoenixTakedownsPerComponent"])
    sim = ctx.sim
    events = sim.native_events  # allocate before windows check actor currency
    windows = [NativeTakedownWindow(sim, unit, threshold=phoenix["TakedownWindow"])
               for unit in sorted(ctx.members, key=lambda u: u.uid)]

    def on_damage(event):
        for window in windows:
            window.observe(event)

    def on_event(event):
        if getattr(event, "kind", None) != "death":
            return
        for window in windows:
            if not window.consume(event) or event.target.uid in binding.victims:
                continue
            binding.victims.add(event.target.uid)
            binding.takedowns += 1
            if binding.takedowns >= per and binding.given < phoenix["MaxComponents"]:
                binding.pending_components += 1
                binding.given += 1
                binding.takedowns -= per

    sim.native_damage.subscribe(on_damage)
    events.subscribe(on_event)


_STARTERS = {"Turtle": _start_turtle, "Bear": _start_bear, "Tiger": _start_tiger,
             "Phoenix": _start_phoenix}


def primal_combat_start(ctx):
    native = ctx.params.get("PrimalNative")
    if native is None:
        return None
    parse_primal_native(native)
    binding = getattr(ctx.sim, "_primal_bindings", {}).get(ctx.team)
    if binding is None:
        _warn_once("unbound", "Primal active but no blessing choices are bound to this combat; "
                              "no blessing applies (engine/set18_primal.py bind_team)")
        return None
    for blessing in _active_blessings(native, binding):
        _STARTERS[blessing](ctx, native, binding)
    return None


def register():
    """Install the combat-start hook (idempotent). The integrator calls this on import;
    keeping it explicit stops a test import from changing the coverage registry."""
    from engine.trait_effects import TRAIT_HOOKS

    if not any(fn is primal_combat_start for _, fn in TRAIT_HOOKS.get(TRAIT, ())):
        register_trait(TRAIT, EffectTrigger.ON_COMBAT_START)(primal_combat_start)
