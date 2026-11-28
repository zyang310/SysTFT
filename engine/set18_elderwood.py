"""Elderwood plants from the Native 18.3/B source (doc 99 entry 161.86).

Source facts and every projection are listed in
``runs/set18_batch_161_80/elderwood/NOTES.md`` (U1-U9 in PREREGISTRATION.md).
All magnitudes come from the compiled ``ElderwoodNative`` namespace
(``scripts/native_sources/elderwood.py``); nothing here names a number.

Owned planning positions persist by source roster entry. Each combat
materializes those plants without consuming shop or team slots. Each carries
the innate star/stage scaling, the tier-2 tree health, and the tier-4/5 plant
levels. PERIODIC drives Lifeblossom, the two plant death reactions, and the
tier-11 repeat spawner (doc 99 entry 161.92).
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from engine.hexgrid import Hex, axial_to_offset, distance

TRAIT_ID = "DA_18_Elderwood"
SLAM_EFFECT_ID = "set18_elderwood_protector_slam"
FIELDS = {
    "Version", "Thresholds", "TraitCurves", "StarLevelHealthRatioRow", "StarLevelAPRow",
    "TierHealthMultiplierRow", "TreeBonusHealthRow", "Summons", "LevelGrantTiers",
    "LevelGrantAmount", "TreeBonusHealthTiers", "PrismaticSpawnerTiers", "Plants", "Tree",
    "Blossom", "Protector", "BlossomRepeatCount", "BlossomSkipsFirstRepeatAction",
}
_EPS = 1e-9


def parse_elderwood_native(native):
    if (not isinstance(native, Mapping) or (set(native) - {"PrismaticSpawner", "PlanningPlacement"}) != FIELDS
            or native["Version"] != 1):
        raise ValueError("Elderwood native fields differ")
    thresholds = list(native["Thresholds"])
    if not thresholds or thresholds != sorted(set(thresholds)):
        raise ValueError("Elderwood thresholds must be strictly increasing")
    plants = native["Plants"]
    for key in ("Tree", "Blossom", "Protector"):
        if native[key] not in plants:
            raise ValueError(f"Elderwood {key} plant missing")
    for row in native["Summons"]:
        if row["Plant"] not in plants or not 1 <= row["MinTier"] <= len(thresholds):
            raise ValueError("Elderwood summon row differs")
    if type(native["BlossomRepeatCount"]) is not int or native["BlossomRepeatCount"] <= 0:
        raise ValueError("Elderwood Lifeblossom repeat count differs")
    placement = native.get("PlanningPlacement")
    legacy_placement = {"Phases": [5, 7], "BoardOnly": True, "RememberCoordinate": True}
    if placement is not None and placement not in (
        legacy_placement, {**legacy_placement, "FallbackOrder": "NativeRowThenColumn"},
    ):
        raise ValueError("Elderwood planning placement contract differs")
    if "PrismaticSpawner" in native:
        spec = native["PrismaticSpawner"]
        if (not isinstance(spec, Mapping)
                or set(spec) - {"JumpActionLockOnly"} != {"Period", "RepeatCount", "JumpSeconds", "RangeBonus"}
                or ("JumpActionLockOnly" in spec and spec["JumpActionLockOnly"] is not True)
                or type(spec["RepeatCount"]) is not int or spec["RepeatCount"] <= 0
                or type(spec["RangeBonus"]) is not int or spec["RangeBonus"] < 0
                or any(type(spec[key]) not in (int, float) or not math.isfinite(spec[key]) or spec[key] <= 0
                       for key in ("Period", "JumpSeconds"))):
            raise ValueError("Elderwood prismatic spawner fields differ")
    return native


def curve(row: Mapping, x: float) -> float:
    """Unreal rich curve with constant extrapolation, Linear or Constant interp."""
    keys = row["Keys"]
    if x <= keys[0][0]:
        return float(keys[0][1])
    if x >= keys[-1][0]:
        return float(keys[-1][1])
    for (t0, v0), (t1, v1) in zip(keys, keys[1:], strict=False):
        if t0 <= x < t1:
            if row["Interp"] == "Constant":
                return float(v0)
            return float(v0 + (v1 - v0) * (x - t0) / (t1 - t0))
    raise ValueError("curve keys are not ordered")


def tier_index(native, count: int) -> int:
    return sum(1 for t in native["Thresholds"] if count >= t)


def plant_level(native, tier: int) -> int:
    """Tier effects are cumulative (doc 99 entry 161.15): each GrantLevel tier at or
    below ``tier`` adds ``LevelGrantAmount``; capped by the plant's LevelMax."""
    grants = sum(1 for t in native["LevelGrantTiers"] if t <= tier)
    return 1 + int(round(grants * native["LevelGrantAmount"]))


def roster(native, tier: int) -> list[Mapping]:
    return [row for row in native["Summons"] if row["MinTier"] <= tier]


@dataclass(frozen=True)
class PlanningPlacement:
    remembered: tuple[Hex | None, ...]
    active: tuple[Hex | None, ...]


def placement_program(data):
    trait = data.traits.get(TRAIT_ID)
    native = trait.breakpoints[0].params.get("ElderwoodNative") if trait and trait.breakpoints else None
    return native if native is not None and "PlanningPlacement" in native else None


def planning_slot_count(data):
    program = placement_program(data)
    return len(program["Summons"]) if program is not None else 0


def project_placements(player, board=None, *, remembered=None):
    """Derive home-side occupants and preserve dormant entries' last cells."""
    from engine.traits import active_traits

    native = placement_program(player.data)
    if native is None:
        if player.elderwood_placements is not None:
            raise ValueError("Elderwood placement source is absent")
        return None
    rows = native["Summons"]
    if remembered is None:
        remembered = player.elderwood_placements or (None,) * len(rows)
    if (type(remembered) is not tuple or len(remembered) != len(rows)
            or any(cell is not None and (type(cell) is not Hex or type(cell.q) is not int or type(cell.r) is not int
                                         or cell not in player._own_hexes) for cell in remembered)):
        raise ValueError("invalid owned Elderwood placement")
    board = player.board if board is None else board
    breakpoint = active_traits(board.values(), player.data).get(TRAIT_ID)
    tier = tier_index(native, breakpoint.count) if breakpoint is not None else 0
    free = player._own_hexes - board.keys()
    history, active = list(remembered), [None] * len(rows)
    # Keep earlier-tier occupants when recreating a higher tier on the same hex.
    for index in sorted(range(len(rows)), key=lambda i: (rows[i]["MinTier"], i)):
        row = rows[index]
        if row["MinTier"] > tier or not free:
            continue
        desired = remembered[index]
        if desired is None:
            desired = player.hex_board.to_combat(0, player.hex_board.half_rows - 1 - row["Row"], row["Col"])
        if native["PlanningPlacement"].get("FallbackOrder") == "NativeRowThenColumn":
            # Home-side native rows begin at the back and columns increase across each row.
            selected = min(free, key=lambda cell: (distance(desired, cell), -cell.r, axial_to_offset(cell)[1]))
        else:
            selected = min(free, key=lambda cell: (distance(desired, cell), cell))
        active[index] = history[index] = selected
        free.remove(active[index])
    return PlanningPlacement(tuple(history), tuple(active))


def plan_plant_move(player, index, target):
    view = project_placements(player)
    if (view is None or type(index) is not int or not 0 <= index < len(view.active)
            or view.active[index] is None or type(target) is not Hex or target not in player._own_hexes
            or target in player.board or any(cell == target for i, cell in enumerate(view.active) if i != index)):
        raise ValueError("Elderwood plant needs an active board slot and a vacant home hex")
    positions = list(view.remembered)
    positions[index] = target
    return tuple(positions)


def attach_placements(player, units, board, team, *, remember):
    view = project_placements(player)
    if view is None:
        return
    if remember and any(cell is not None for cell in view.remembered):
        player.elderwood_placements = view.remembered
    converted = []
    for cell in view.active:
        if cell is None:
            converted.append(None)
        else:
            row, col = axial_to_offset(cell)
            converted.append(board.to_combat(team, row - player.hex_board.half_rows, col))
    cells = tuple(converted)
    for unit in units:
        unit.elderwood_combat_cells = cells


def plant_row(native, plant: str, name: str, level: int) -> float:
    return curve(native["Plants"][plant]["Curves"][name], float(level))


def scaled_stats(native, plant: str, tier: int, stage: int, star_levels: float) -> dict:
    """GE_Elderwood18_StarAndStageScaling + StonebarkTreeBonusHealth for one plant.

    HealthMax AddFinal = base x N x ratio(tier) x StageMult(stage) x TierMult(tier);
    AbilityPower Additive = N x APPerTotalElderwoodStarLevel(tier) (native fraction).
    """
    spec = native["Plants"][plant]
    curves = native["TraitCurves"]
    base = float(spec["HealthMax"])
    bonus = (base * star_levels * curve(curves[native["StarLevelHealthRatioRow"]], tier)
             * curve(spec["StageHealthMultiplier"], float(stage))
             * curve(curves[native["TierHealthMultiplierRow"]], tier))
    if plant == native["Tree"] and any(t <= tier for t in native["TreeBonusHealthTiers"]):
        bonus += curve(curves[native["TreeBonusHealthRow"]], tier)
    ap = star_levels * curve(curves[native["StarLevelAPRow"]], tier)
    return {"base_health": base, "bonus_health": bonus, "ability_power": ap}


def _champion(sim, native, plant: str, level: int):
    from engine.schema import AbilityDef, ChampionDef, ChampionStats

    spec = native["Plants"][plant]
    attacks = bool(spec["AutoAttacks"])
    role = next((r.split(".")[-1] for r in spec["RoleTags"]
                 if r.count(".") == 1 and r.split(".")[-1] in
                 sim.data.config.role_mana_per_attack), None)
    mana_per_attack = float(sim.data.config.role_mana_per_attack[role]) if role else 0.0
    curves = spec["Curves"]
    damage = (tuple(curve(curves["AutoAttackDamage"], lv) for lv in (1, 2, 3))
              if attacks else (0.0, 0.0, 0.0))
    if attacks and spec["AttackRange"] is None and not spec["Melee"]:
        raise ValueError(f"{plant} attack range is not sourced")
    attack_range = int(spec["AttackRange"]) if spec["AttackRange"] is not None else 1
    health = float(spec["HealthMax"])
    stats = ChampionStats(
        health=(health, health, health),
        armor=float(spec["Armor"]), magic_resist=float(spec["MagicResist"]),
        attack_damage=damage, attack_speed=float(spec["AttackSpeed"] or 0.01),
        attack_range=attack_range,
        starting_mana=float(spec["ManaStarting"] or 0.0),
        max_mana=float(spec["ManaMax"] or 0.0) or 1.0,
        mana_per_attack=mana_per_attack if attacks else 0.0,
        crit_chance=0.0, crit_damage=1.0,
    )
    ability = (AbilityDef(name=plant, cast_mode="mana", effect_id=SLAM_EFFECT_ID)
               if plant == native["Protector"] else None)
    return ChampionDef(id=plant, display_name=plant, cost=0, traits=(), role=role or "Specialist",
                       stats=stats, ability=ability, summon_role="elderwood_plant")


@dataclass
class Plant:
    unit: object
    plant: str
    level: int
    blossom_next: float | None = None
    # RepeatAction actions performed (the synchronous first one included).
    blossom_actions: int = 0


@dataclass
class TeamState:
    team: int
    native: Mapping
    tier: int
    stage: int
    star_levels: float
    plants: list = field(default_factory=list)
    seen_dead: set = field(default_factory=set)
    elderwood_uids: set = field(default_factory=set)
    prismatic_next: float | None = None
    prismatic_repeats: int = 0


def _stage(sim, team: int) -> int:
    """U7: Match stage via the team's Sprykin context; standalone is stage 1."""
    contexts = getattr(sim, "_sprykin_contexts", None)
    if contexts and contexts[team] is not None:
        return int(contexts[team].stage)
    return 1


def _state(sim, team):
    return getattr(sim, "_elderwood_states", {}).get(team)


def _spawn_plant(sim, state, plant, near, *, extra_range=0, jump_lock=0):
    from dataclasses import replace

    from engine.stats import BASE_ABILITY_POWER, StatBonuses
    from engine.unit import StatusEffect

    native = state.native
    spec = native["Plants"][plant]
    level = min(plant_level(native, state.tier), int(spec["LevelMax"]))
    stats = scaled_stats(native, plant, state.tier, state.stage, state.star_levels)
    immobile = not spec["Moves"] and not spec["AutoAttacks"]

    def admit(unit):
        if "TacticianDamage" in spec:
            unit.native_tactician_damage = spec["TacticianDamage"]
        unit.add_status(StatusEffect(
            "elderwood_plant", None,
            bonuses=StatBonuses({"health": stats["bonus_health"],
                                 "ability_power": stats["ability_power"] * BASE_ABILITY_POWER}),
            root=immobile, disarm=immobile,
        ))
        if jump_lock > 0:
            legacy_lock = not native["PrismaticSpawner"].get("JumpActionLockOnly", False)
            unit.add_status(StatusEffect("elderwood_prismatic_jump", jump_lock, stun=legacy_lock,
                                         untargetable=legacy_lock, mana_lock=legacy_lock, action_lock=True))
        unit.current_hp = unit.derived_stats().max_health

    champion = _champion(sim, native, plant, level)
    if extra_range:
        champion = replace(champion, stats=replace(champion.stats,
                                                   attack_range=champion.stats.attack_range + extra_range))
    unit = sim.summon(champion, state.team, near, star_level=level,
                      source_label="elderwood_prismatic" if jump_lock > 0 else "elderwood_plant",
                      before_admit=admit)
    if unit is None:
        return None
    record = Plant(unit, plant, level)
    if plant == native["Blossom"]:
        record.blossom_next = sim.t + plant_row(native, plant, "StartDelay", level)
    unit._elderwood_plant = record
    if jump_lock > 0 and native["PrismaticSpawner"].get("JumpActionLockOnly"):
        def land():
            if not unit.alive or unit.position is None:
                return
            enemies = [enemy for enemy in sim.living(1 - state.team) if enemy.position is not None]
            target = min(enemies, key=lambda enemy: (distance(unit.position, enemy.position), enemy.uid), default=None)
            if target is not None:
                sim.reposition(unit, target.position, max_hexes=2)

        sim.schedule_effect(jump_lock, land)
    state.plants.append(record)
    state.elderwood_uids.add(unit.uid)
    return record


def precombat(ctx):
    native = ctx.params.get("ElderwoodNative")
    if native is None:
        return None
    parse_elderwood_native(native)
    sim, team = ctx.sim, ctx.team
    tier = tier_index(native, ctx.tier)
    if tier <= 0:
        return None
    members = [u for u in ctx.members if not u.is_summon]
    star_levels = float(sum(u.star_level for u in members))  # U1
    stage = _stage(sim, team)
    state = TeamState(team, native, tier, stage, star_levels, elderwood_uids={u.uid for u in members})
    sim.__dict__.setdefault("_elderwood_states", {})[team] = state
    half = sim.board.half_rows
    placements = {unit.elderwood_combat_cells for unit in members if getattr(unit, "elderwood_combat_cells", None) is not None}
    if len(placements) > 1:
        raise ValueError("Elderwood combat has conflicting owner placements")
    cells = next(iter(placements), None)
    for index, row in enumerate(native["Summons"]):
        if row["MinTier"] > tier:
            continue
        near = cells[index] if cells is not None else sim.board.to_combat(team, half - 1 - row["Row"], row["Col"])
        if near is None:
            continue
        _spawn_plant(sim, state, row["Plant"], near)
    return state


def combat_start(ctx):
    state = _state(ctx.sim, ctx.team)
    if (state is not None and "PrismaticSpawner" in state.native
            and any(tier <= state.tier for tier in state.native["PrismaticSpawnerTiers"])):
        state.prismatic_next = ctx.sim.t
        _prismatic_tick(ctx.sim, state)


def _prismatic_tick(sim, state):
    from engine.hexgrid import distance

    spec = state.native.get("PrismaticSpawner")
    while state.prismatic_next is not None and sim.t + _EPS >= state.prismatic_next:
        board = sim.board
        home = [board.to_combat(state.team, row, col)
                for row in range(board.half_rows) for col in range(board.cols)]
        occupied = sim.occupied
        free = [position for position in home if position not in occupied]
        if free:
            anchor = board.to_combat(state.team, board.half_rows - 1, sim.rng.randrange(board.cols))
            spot = min(free, key=lambda position: (distance(position, anchor), position))
            _spawn_plant(sim, state, state.native["Protector"], spot,
                         extra_range=spec["RangeBonus"], jump_lock=spec["JumpSeconds"])
        state.prismatic_repeats += 1
        if state.prismatic_repeats >= spec["RepeatCount"]:
            state.prismatic_next = None
        else:
            state.prismatic_next += spec["Period"]


def _elderwood_targets(sim, state):
    """GetElderwoodUnits: trait allies in the army plus tagged plants (U1 members)."""
    return [u for u in sim.living(state.team) if u.uid in state.elderwood_uids]


def _blossom(sim, state, record):
    """StartDelay -> InitialADAP; RepeatAction(Period, N) acts at once (the first action
    is skipped by FirstProc, P7/U9) and then every Period with ADAPEveryPeriod."""
    from engine.stats import BASE_ABILITY_POWER
    from engine.trait_effects import _grant

    native, unit = state.native, record.unit
    period = plant_row(native, record.plant, "Period", record.level)
    while (record.blossom_next is not None and unit.alive
           and sim.t + _EPS >= record.blossom_next):
        rows = []
        if record.blossom_actions == 0:
            rows.append("InitialADAP")
            if not native["BlossomSkipsFirstRepeatAction"]:
                rows.append("ADAPEveryPeriod")
        else:
            rows.append("ADAPEveryPeriod")
        record.blossom_actions += 1
        if record.blossom_actions >= native["BlossomRepeatCount"] or period <= 0:
            record.blossom_next = None
        else:
            record.blossom_next += period
        for row in rows:
            value = plant_row(native, record.plant, row, record.level)
            _grant(_elderwood_targets(sim, state), f"elderwood_lifeblossom_{unit.uid}",
                   {"attack_damage_pct": value, "ability_power": value * BASE_ABILITY_POWER})


def _tree_death(sim, state, record):
    from engine.hexgrid import distance

    tree = record.unit
    count = int(plant_row(state.native, record.plant, "NumEnemiesToStun", record.level))
    duration = plant_row(state.native, record.plant, "StunDuration", record.level)
    origin = tree.position
    enemies = sorted(sim.living(1 - state.team),
                     key=lambda u: (distance(origin, u.position), u.uid))
    for enemy in enemies[:count]:
        sim.apply_stun(enemy, duration, source_label="elderwood_stonebark")  # U5


def _protector_enrage(sim, state, record):
    from engine.trait_effects import _grant

    unit = record.unit
    if not unit.alive:
        return
    level = record.level
    heal = plant_row(state.native, record.plant, "EnrageMaxHealthHealRatio", level)
    sim.heal(unit, unit.derived_stats().max_health * heal, source_label="elderwood_enrage")
    speed = plant_row(state.native, record.plant, "EnrageAttackSpeed", level)
    duration = plant_row(state.native, record.plant, "EnrageAttackSpeedDuration", level)
    # Native Multiplicitive xS on AttackSpeed is expressed as +(S-1) attack-speed pct.
    _grant([unit], "elderwood_enrage", {"attack_speed_pct": speed - 1.0}, duration=duration)


def periodic(ctx):
    sim = ctx.sim
    state = _state(sim, ctx.team)
    if state is None:
        return
    native = state.native
    for unit in sim.teams[state.team]:
        if unit.alive or unit.uid in state.seen_dead or unit.uid not in state.elderwood_uids:
            continue
        state.seen_dead.add(unit.uid)
        record = getattr(unit, "_elderwood_plant", None)
        if record is not None and record.plant == native["Tree"]:
            _tree_death(sim, state, record)
        for protector in state.plants:
            if protector.plant == native["Protector"] and protector.unit is not unit:
                _protector_enrage(sim, state, protector)
    for record in state.plants:
        if record.plant == native["Blossom"]:
            _blossom(sim, state, record)
    _prismatic_tick(sim, state)


def protector_slam(ctx):
    """GA_Elderwood18_ProtectorActive: slam the target, then the 2-hex area (U6)."""
    from engine.combat import DamageType
    from engine.hexgrid import distance

    sim, unit = ctx.sim, ctx.source
    record = getattr(unit, "_elderwood_plant", None)
    state = _state(sim, unit.team)
    if record is None or state is None:
        return
    target = ctx.target
    if target is None or not target.alive:
        enemies = sorted(sim.targetable_enemies_of(unit),
                         key=lambda u: (distance(unit.position, u.position), u.uid))
        if not enemies:
            return
        target = enemies[0]
    native, level = state.native, record.level
    ap = unit.derived_stats().ability_power_multiplier
    radius = plant_row(native, record.plant, "SlamAOERadius", level)
    area = [u for u in sim.living(1 - unit.team)
            if u is not target and distance(target.position, u.position) <= radius + _EPS]
    sim.deal_damage(unit, target, plant_row(native, record.plant, "SlamTargetMagicDamage", level) * ap,
                    DamageType.MAGIC, source_label="elderwood_slam")
    if target.alive:
        sim.apply_stun(target, plant_row(native, record.plant, "SlamTargetKnockupDuration", level),
                       source_label="elderwood_slam")
    for enemy in area:
        if enemy.alive:
            sim.deal_damage(unit, enemy,
                            plant_row(native, record.plant, "SlamAOEMagicDamage", level) * ap,
                            DamageType.MAGIC, source_label="elderwood_slam_aoe")


_REGISTERED = False


def register() -> None:
    """Install the trait hooks and the Protector cast. Idempotent."""
    global _REGISTERED
    if _REGISTERED:
        return
    from engine.effects import EffectTrigger
    from engine.effects import register as register_effect
    from engine.trait_effects import register_trait

    register_trait(TRAIT_ID, EffectTrigger.ON_PRECOMBAT)(precombat)
    register_trait(TRAIT_ID, EffectTrigger.ON_COMBAT_START)(combat_start)
    register_trait(TRAIT_ID, EffectTrigger.PERIODIC)(periodic)
    register_effect(SLAM_EFFECT_ID)(protector_slam)
    _REGISTERED = True

