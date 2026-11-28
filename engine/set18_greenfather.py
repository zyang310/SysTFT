"""Greenfather (Ivern's unique trait) from the 18.3/B source (doc 99 entry 161.87).

Source behaviour (``GA_18_GreenfatherHexes`` and friends, compiled into
``GreenfatherNative`` by ``scripts/native_sources/greenfather.py``):

* The player's army owns one persistent hex board. On setup a biome is drawn
  uniformly from five grids (each a 4x7 map of hex types with one GodWillow),
  a weighted coordinate pool is built (weight 2 on native rows 0/2/3, 1 on row
  1, GodWillow held back), and three hexes are granted immediately: a random
  front-line priority coordinate, a random back-line one, then a second
  front-line one.
* Seeds are the trait actor's ``Stack``: +SeedsPerCast whenever the strongest
  Ivern casts, +CombatStartSeeds when Combat begins (trait active). At Planning
  (and on trait activation) every full SeedsToGrowHex seeds buys one more hex:
  a weighted draw from the pool, with priority pacing that forces the opposite
  priority side after MaxRoundsBetweenPriorityCoords non-priority grows. The
  GodWillow is granted only once the pool is empty.
* A unit standing on an active granted hex when combat starts carries that
  slot's effects; magnitudes are curve rows looked up at the highest Level of
  the army's Greenfather units. GodWillow carries all twelve effects.

Player-level state lives in :class:`GreenfatherBoard`. The match owns it and
attaches a copy to the deployed units before building the fight and commits the
earned seeds after combat. Projections are recorded in doc 99 entry 161.87.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

TRAIT = "DA_18_Greenfather"
NAMESPACE = "GreenfatherNative"
ROWS, COLS = 4, 7
# J2: the army ability's level is not exported; 1 reproduces the tooltip's
# "plus 3 every combat". The unique trait's level when active is its tier, 1.
ARMY_ABILITY_LEVEL = 1.0
TRAIT_LEVEL = 1.0
# The slot applies its EffectList at GE level 1.0 (MakeOutgoingSpec(..., 1.0)).
SLOT_EFFECT_LEVEL = 1.0

FIELDS = frozenset({
    "Version", "Threshold", "Curves", "SeedsPerCast", "SeedsPerCastLevel", "SeedsPerCastRule",
    "CombatStartSeeds", "ConsumeSeeds", "GrowPhase", "CombatSeedsPhase", "BuffUpdatePhases",
    "Biomes", "Grids", "PoolRowsWeightTwo", "PoolWeights", "PoolOrder",
    "PriorityFrontlineCoords", "PriorityBacklineCoords", "MaxRoundsBetweenPriorityCoords",
    "InitialGrants", "SlotEffects", "Effects", "TanglebarbShield", "GodWillowClone",
})
GODWILLOW_ABILITY = "GA_Greenfather18_GodWillow"
TANGLEBARB_ABILITY = "GA_Greenfather18_TanglebarbGrantShield"
CAN_SPELL_CRIT = "Damage.Status.CanSpellCrit"

_warned: set[str] = set()


def _warn_once(key: str, message: str, *args) -> None:
    if key not in _warned:
        _warned.add(key)
        log.warning(message, *args)


def parse_native(native):
    if not isinstance(native, Mapping) or set(native) != FIELDS or native["Version"] != 1:
        raise ValueError("Greenfather native fields differ")
    if native["InitialGrants"] != ["frontline", "backline", "frontline"] or native["PoolOrder"] != "col_major":
        raise ValueError("Greenfather setup program differs")
    if native["SeedsPerCastRule"] != "StrongestUnitsInArmy" or native["SeedsPerCastLevel"] != "trait_level":
        raise ValueError("Greenfather seed rule differs")
    max_rounds = native["MaxRoundsBetweenPriorityCoords"]
    if type(max_rounds) is not int or max_rounds < 0:
        raise ValueError("Greenfather priority pacing differs")
    for biome in native["Biomes"]:
        cells = native["Grids"][biome]["cells"]
        if len(cells) != ROWS or any(len(line) != COLS for line in cells):
            raise ValueError("Greenfather grid shape differs")
    return native


def curve_value(native, row: str, level: float) -> float:
    """RCIM_Constant lookup with constant extrapolation on both sides."""
    keys = native["Curves"][row]
    value = keys[0][1]
    for time, key_value in keys:
        if level + 1e-9 >= time:
            value = key_value
    if not math.isfinite(value):
        raise ValueError(f"Greenfather curve {row} is not finite")
    return float(value)


def engine_slot(coord) -> tuple[int, int]:
    """J1: native Row 3 is the front line (decoded priority coords); engine row 0 is front."""
    row, col = coord
    return ROWS - 1 - row, col


@dataclass
class GreenfatherBoard:
    """One player's persistent Greenfather state (the army ability's variables)."""

    biome: str
    cells: tuple
    pool: dict = field(default_factory=dict)  # (row, col) -> weight, insertion ordered
    godwillow: list = field(default_factory=list)
    frontline: list = field(default_factory=list)
    backline: list = field(default_factory=list)
    granted: list = field(default_factory=list)
    max_rounds: int = 0
    seeds: float = 0.0
    since_priority: int = 0
    last_priority_backline: bool = False

    def hex_type(self, coord) -> str:
        return self.cells[coord[0]][coord[1]]


def setup(native, rng) -> GreenfatherBoard:
    """ChooseGrid, SetupHexPool, SetupInitialCoords in source order (RNG: ``rng`` only)."""
    native = parse_native(native)
    biomes = native["Biomes"]
    biome = biomes[rng.randrange(len(biomes))]
    cells = tuple(tuple(line) for line in native["Grids"][biome]["cells"])
    listed = set(native["PoolRowsWeightTwo"])
    weights = native["PoolWeights"]
    pool = {}
    for col in range(COLS):
        for row in range(ROWS):
            pool[(row, col)] = weights["listed"] if row in listed else weights["other"]
    godwillow = [coord for coord in pool if cells[coord[0]][coord[1]] == "GodWillow"]
    for coord in godwillow:
        del pool[coord]
    board = GreenfatherBoard(
        biome, cells, pool, godwillow,
        [tuple(c) for c in native["PriorityFrontlineCoords"]],
        [tuple(c) for c in native["PriorityBacklineCoords"]],
        max_rounds=native["MaxRoundsBetweenPriorityCoords"],
    )
    for side in native["InitialGrants"]:
        options = board.frontline if side == "frontline" else board.backline
        coord = options.pop(rng.randrange(len(options)))
        board.granted.append(coord)
        board.pool.pop(coord, None)
    return board


def choose_next(board: GreenfatherBoard, rng):
    """ChooseNextHex: weighted pool draw, priority pacing, then GodWillow last."""
    if not board.pool:
        if not board.godwillow:
            return None
        return board.godwillow.pop(rng.randrange(len(board.godwillow)))
    seed = rng.uniform(0.0, float(sum(board.pool.values())))
    chosen, cumulative = None, 0
    for coord, weight in board.pool.items():
        last, cumulative = cumulative, cumulative + weight
        if last <= seed <= cumulative:
            chosen = coord
            break
    if chosen is None:  # float edge: seed rounded above the final sum
        chosen = next(reversed(board.pool))
    if chosen in board.frontline:
        board.last_priority_backline = False
        board.frontline.remove(chosen)
        board.since_priority = 0
    elif chosen in board.backline:
        board.last_priority_backline = True
        board.backline.remove(chosen)
        board.since_priority = 0
    else:
        board.since_priority += 1
    if board.since_priority >= board.max_rounds:
        if board.last_priority_backline and board.frontline:
            chosen = board.frontline.pop(rng.randrange(len(board.frontline)))
            board.last_priority_backline = False
            board.since_priority = 0
        elif not board.last_priority_backline and board.backline:
            chosen = board.backline.pop(rng.randrange(len(board.backline)))
            board.last_priority_backline = True
            board.since_priority = 0
    board.pool.pop(chosen, None)
    return chosen


def grow(board: GreenfatherBoard, native, rng, *, active: bool) -> list:
    """GrantHexesFromSeeds: runs at Planning / trait activation, only while active."""
    if not active:
        return []
    cost = curve_value(native, native["ConsumeSeeds"]["row"], ARMY_ABILITY_LEVEL)
    cost *= -native["ConsumeSeeds"]["coefficient"]
    if cost <= 0:
        raise ValueError("Greenfather growth cost must be positive")
    new = []
    while board.seeds >= cost:
        board.seeds -= cost
        coord = choose_next(board, rng)
        if coord is not None:
            board.granted.append(coord)
            new.append(coord)
    return new


def add_combat_seeds(board: GreenfatherBoard, native) -> float:
    spec = native["CombatStartSeeds"]
    gain = spec["coefficient"] * curve_value(native, spec["row"], ARMY_ABILITY_LEVEL)
    board.seeds += gain
    return gain


def add_cast_seeds(board: GreenfatherBoard, native) -> float:
    spec = native["SeedsPerCast"]
    gain = spec["coefficient"] * curve_value(native, spec["row"], TRAIT_LEVEL)
    board.seeds += gain
    return gain


# ---------------------------------------------------------------------------
# Combat side
# ---------------------------------------------------------------------------

def attach_board(units, board: GreenfatherBoard | None) -> None:
    """Hand a player's live board to the units it deploys, before the fight is built.

    Combat-start trait hooks run inside ``CombatSimulator.__init__``, so the board
    travels on the deployed units; the fight mutates its ``seeds`` in place.
    """
    for unit in units:
        unit.greenfather_board = board


def _board(allies):
    boards = {id(b): b for b in (getattr(u, "greenfather_board", None) for u in allies) if b is not None}
    if len(boards) > 1:
        raise ValueError("Greenfather team carries more than one player board")
    return next(iter(boards.values()), None)


def strongest(members):
    """J3: TR_Add_StrongestUnitsInArmy over Greenfather units -> highest star, lowest uid."""
    candidates = [u for u in members if not u.is_summon]
    return min(candidates, key=lambda u: (-u.star_level, u.uid), default=None)


def magnitude_level(members) -> float:
    """J4: MMC HighestIvernStarLevel read in planning (owned star level)."""
    return float(max((u.star_level for u in members), default=0))


def _modifier_value(native, modifier, level):
    if modifier["source"] == "highest_greenfather_level":
        return curve_value(native, modifier["row"], level)
    if modifier["source"] == "effect_level":
        return modifier["coefficient"] * curve_value(native, modifier["row"], SLOT_EFFECT_LEVEL)
    raise ValueError("Greenfather modifier source differs")


def _start_willow_clones(sim, source, native, deployed_slot):
    from engine.unit import StatusEffect

    spec = native["GodWillowClone"]
    period = curve_value(native, spec["PeriodRow"], 0)
    generation = source._combat_generation

    def spawn(remaining):
        if not source.alive or source._combat_generation != generation or source.position is None:
            return
        anchor = deployed_slot if spec.get("SpawnAnchor") == "DeployedArmySlot" else source.position
        level_source = source if spec.get("CopyChampionBaseLevel") is True else None
        def inherit_base(unit):
            if level_source is not None:
                unit.add_permanent_bonuses(source.permanent_bonuses)
                unit.set_owner_bonuses(source._owner_bonuses)

        cells = None
        if level_source is not None:
            cells = tuple(
                sim.board.to_combat(source.team, row, col)
                for row in reversed(range(sim.board.half_rows))
                for col in range(sim.board.cols)
            )
        clone = sim.summon(
            source.champion, source.team, anchor,
            star_level=source.star_level if level_source is not None else spec.get("StarLevelProjection", 1),
            source_label="greenfather_godwillow_clone",
            clone_level_source=level_source,
            before_admit=inherit_base,
            candidate_cells=cells,
        )
        if clone is not None:
            clone.native_tactician_damage = spec["TacticianDamage"]
            sim.apply_status(clone, StatusEffect("greenfather_clone_lockout", spec["LockSeconds"],
                                                action_lock=True, untargetable=True,
                                                native_granted_tags=frozenset(spec["LockTags"])))
        if remaining > 1:
            sim.schedule_effect(period, lambda: spawn(remaining - 1))

    spawn(spec["Repeats"])


def apply_slot(sim, unit, native, slot_type: str, level: float) -> None:
    """Apply one slot's EffectList to its occupant for the fight."""
    from engine.native_stats import NativeStatModifier
    from engine.unit import StatusEffect

    deployed_slot = unit.position
    modifiers, tags, shields = [], set(), []
    scale = 1.0
    clone = False
    for effect_name in native["SlotEffects"][slot_type]:
        effect = native["Effects"][effect_name]
        for modifier in effect["modifiers"]:
            if modifier["attribute"] == "Scale":
                if modifier["operation"] != "Multiplicitive":
                    raise ValueError("Greenfather character Scale operation differs")
                scale *= _modifier_value(native, modifier, level)
                continue
            modifiers.append(NativeStatModifier(
                modifier["attribute"], "EGameplayModOp::" + modifier["operation"], modifier["channel"],
                _modifier_value(native, modifier, level), attribute_owner=modifier["owner"]))
        tags.update(effect["granted_tags"])
        ability = effect["grants_ability"]
        if ability == TANGLEBARB_ABILITY:
            shields.append(native["TanglebarbShield"])
        elif ability == GODWILLOW_ABILITY:
            clone = not unit.is_summon
        elif ability is not None:
            raise ValueError(f"Greenfather granted ability {ability!r} is unknown")
    before = unit.derived_stats().max_health
    # J8: CanSpellCrit is the engine's Precision flag.
    sim.apply_status(unit, StatusEffect(
        f"greenfather_{slot_type}", None, native_modifiers=tuple(modifiers),
        precision=CAN_SPELL_CRIT in tags, native_granted_tags=frozenset(tags),
        character_scale_multiplier=scale))
    gained = unit.derived_stats().max_health - before
    if gained > 0:
        unit.current_hp += gained
    for shield in shields:
        amount = _modifier_value(native, shield["magnitude"], level)
        sim.apply_shield(unit, amount, shield["duration"], source_label="greenfather_tanglebarb")
    if clone:
        _start_willow_clones(sim, unit, native, deployed_slot)


def combat_start(ctx) -> None:
    """Phase 8/9: occupants of granted hexes take their buffs, then +CombatStartSeeds."""
    native = ctx.params.get(NAMESPACE)
    if native is None:
        return
    native = parse_native(native)
    board = _board(ctx.allies)
    if board is None:
        _warn_once("board", "Greenfather active without an attached player board; no hexes or seeds")
        return
    members = [u for u in ctx.members if u.team == ctx.team]
    level = magnitude_level(members)
    for coord in board.granted:
        position = ctx.sim.board.to_combat(ctx.team, *engine_slot(coord))
        for unit in sorted((u for u in ctx.allies if u.position == position), key=lambda u: u.uid):
            apply_slot(ctx.sim, unit, native, board.hex_type(coord), level)
    chosen = strongest(members)
    ctx.sim.__dict__.setdefault("_greenfather_strongest", {})[ctx.team] = (
        None if chosen is None else chosen.uid)
    add_combat_seeds(board, native)


def on_cast(ctx) -> None:
    """GA_18_GreenfatherSeedsPerCast lives on the strongest Ivern only."""
    native = ctx.params.get(NAMESPACE)
    board = _board(ctx.allies)
    if native is None or board is None or ctx.unit is None:
        return
    if getattr(ctx.sim, "_greenfather_strongest", {}).get(ctx.team) == ctx.unit.uid:
        add_cast_seeds(board, parse_native(native))


def planning_start(board: GreenfatherBoard, native, rng, *, active: bool) -> list:
    """Phase 5 (and trait activation): grow hexes from banked seeds."""
    return grow(board, parse_native(native), rng, active=active)


def prepare_board(player, rng) -> GreenfatherBoard | None:
    """Grow the owner's board at planning entry and when combat locks the lineup."""
    from engine.traits import trait_counts, unit_traits

    trait = player.data.traits.get(TRAIT)
    if trait is None:
        return None
    members = [unit for unit in player.board.values() if TRAIT in unit_traits(unit)]
    if not members:
        return None
    breakpoint = trait.active_breakpoint(trait_counts(members).get(TRAIT, 0))
    native = breakpoint.params.get(NAMESPACE) if breakpoint is not None else None
    if native is None:
        return None
    if player.greenfather_board is None:
        player.greenfather_board = setup(native, rng)
    planning_start(player.greenfather_board, native, rng, active=True)
    return player.greenfather_board


def register() -> None:
    """Explicit registration (no import-time side effects)."""
    from engine.effects import EffectTrigger
    from engine.trait_effects import TRAIT_HOOKS, register_trait

    if any(fn is combat_start for _, fn in TRAIT_HOOKS.get(TRAIT, ())):
        return
    register_trait(TRAIT, EffectTrigger.ON_COMBAT_START)(combat_start)
    register_trait(TRAIT, EffectTrigger.ON_CAST)(on_cast)
