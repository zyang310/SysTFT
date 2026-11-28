"""Elder Dragon whole native 1-3 star ability from 18.3/B (doc 99 entry 161.80).

Source flow (GA_18_ElderDragon_Spell): a cast without the PostFlightBuff GE
flies (normal, or the 3-star Riftbeast branch at level >= 3); a cast with it
is Flame Breath. Flight: lock + untargetable at activation, enemy
invulnerability at the takeoff 'Unlock', landing Fear, a fire-rain Ignite per
enemy, then Cleanup and an immediate breath. Magnitudes and timings come from
the ``ElderNative`` contract compiled by ``scripts/native_sources/elder.py``.
Model projections P1-P14 are preregistered in
``runs/set18_batch_161_80/elder/preregistration.json``; none is a native
conformance claim.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from engine.hexgrid import distance
from engine.native_fourth import level_value
from engine.native_levels import UnsupportedNativeLevel, native_level
from engine.offgrid_companions import hex_point
from engine.stats import StatBonuses
from engine.unit import StatusEffect

NAMESPACE = "ElderNative"
EFFECT_ID = "ability_DA_18_ElderDragon"
VECTORS = ("StunDurationByLevel", "IgniteMaxHealthDamageByLevel", "FireballDamageByLevel",
           "FireballDamageAPByLevel", "DamageReductionPerHitByLevel",
           "MinimumDamageThresholdByLevel")
TIMES = ("TakeoffInvulnerableAt", "TakeoffEndFlightAt", "ThreeStarTakeoffInvulnerableAt",
         "ThreeStarTakeoffEndFlightAt", "LandStunAt", "LandFireballsAt", "LandUnlockAt",
         "BreathDamageAt", "BreathUnlockAt", "SummonJumpDuration")
POSITIVE = ("IgniteTotalDurationFactor", "IgniteDuration", "IgnitePeriod", "FireRainMoveSpeed",
            "BreathMoveSpeed", "BreathProjectDistance", "LineWidth", "LineLength",
            "NativeDefaultBoardSlotSize")
FIELDS = frozenset((*VECTORS, *TIMES, *POSITIVE, "Version", "DataID", "SourceContractFingerprint",
                    "ThreeStarMinimumLevel", "PostFlightOmnivamp", "InvulnerableGrantedTags",
                    "SpawnEventTimes", "AreaHexRange", "BreathBoxExtent",
                    "MustIncludeAutoAttackTarget", "Riftbeasts", "ExistingLevelProgram",
                    "ExistingLevelFloor", "FreshLevelProgram", "FreshLevelFloor",
                    "FreshTacticianDamage", "FreshTeamSizeContribution", "DamageType",
                    "IgniteDamageType", "CritCondition", "IgniteCritCondition"))
INVULNERABLE_TAG = "Combat.Status.InvulnerableToEnemies"


def _finite(value, label, *, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (
            positive and value <= 0):
        raise ValueError(f"Elder native {label} must be finite and "
                         f"{'positive' if positive else 'nonnegative'}")
    return float(value)


def parse(params):
    """Validate the whole contract before any mutation; None when not installed."""
    if not isinstance(params, Mapping) or NAMESPACE not in params:
        return None
    n = params[NAMESPACE]
    if not isinstance(n, Mapping) or set(n) != FIELDS:
        raise ValueError("Elder native namespace fields differ")
    if n["Version"] != 1 or n["DataID"] != "DA_18_ElderDragon":
        raise ValueError("Elder native version/identity differs")
    fingerprint = n["SourceContractFingerprint"]
    if type(fingerprint) is not str or len(fingerprint) != 64:
        raise ValueError("Elder native fingerprint invalid")
    for key in VECTORS:
        if not isinstance(n[key], (list, tuple)) or len(n[key]) != 4:
            raise ValueError("Elder native vector requires four levels: " + key)
        for value in n[key]:
            _finite(value, key)
    if any(not 0 <= v <= 1 for v in (*n["DamageReductionPerHitByLevel"],
                                     *n["MinimumDamageThresholdByLevel"])):
        raise ValueError("Elder native breath falloff outside [0, 1]")
    for key in TIMES:
        _finite(n[key], key)
    for key in POSITIVE:
        _finite(n[key], key, positive=True)
    _finite(n["PostFlightOmnivamp"], "PostFlightOmnivamp")
    ticks = n["IgniteDuration"] / n["IgnitePeriod"]
    if abs(ticks - round(ticks)) > 1e-9:
        raise ValueError("Elder native Ignite duration is not a whole number of periods")
    if n["ThreeStarMinimumLevel"] not in (1, 2, 3, 4) or type(n["AreaHexRange"]) is not int:
        raise ValueError("Elder native level threshold/range differs")
    extent = n["BreathBoxExtent"]
    if not isinstance(extent, Mapping) or set(extent) != {"X", "Y", "Z"}:
        raise ValueError("Elder native breath extent differs")
    for value in extent.values():
        _finite(value, "BreathBoxExtent", positive=True)
    spawns = n["Riftbeasts"]
    if (not isinstance(spawns, (list, tuple)) or len(spawns) != len(n["SpawnEventTimes"])
            or len(set(spawns)) != len(spawns) or any(type(x) is not str for x in spawns)):
        raise ValueError("Elder native Riftbeast spawn schedule differs")
    for value in n["SpawnEventTimes"]:
        _finite(value, "SpawnEventTimes")
    if list(n["SpawnEventTimes"]) != sorted(n["SpawnEventTimes"]):
        raise ValueError("Elder native spawn times must be ordered")
    if INVULNERABLE_TAG not in n["InvulnerableGrantedTags"]:
        raise ValueError("Elder native invulnerability tag missing")
    if (n["DamageType"], n["IgniteDamageType"]) != ("Damage.Type.Physical",) * 2:
        raise ValueError("Elder native damage types differ")
    if (n["CritCondition"], n["IgniteCritCondition"]) != (
            "Damage.CritCondition.RollIfCanSpellCrit",) * 2:
        raise ValueError("Elder native crit condition differs")
    if type(n["MustIncludeAutoAttackTarget"]) is not bool:
        raise ValueError("Elder native line include flag differs")
    if n["FreshTacticianDamage"] != 0:
        raise ValueError("Elder native created actors must carry zero tactician damage")
    return n


def admitted(sim, source):
    ability = source.champion.ability
    return ability is not None and NAMESPACE in ability.params


@dataclass(eq=False)
class _Job:
    source: object
    generation: int
    n: Mapping
    lock: StatusEffect | None = None
    invulnerable: StatusEffect | None = None
    spawn_index: int = 0
    hits: int = 0
    cancelled: bool = False


@dataclass(eq=False)
class _State:
    post_flight: StatusEffect | None = None
    jobs: list = field(default_factory=list)
    created: list = field(default_factory=list)


def state(sim, source):
    return sim.__dict__.setdefault("_elder_native", {}).setdefault(source.uid, _State())


def _current(sim, job):
    source = job.source
    return (not job.cancelled and source.alive and source.current_hp > 0
            and sim.by_uid.get(source.uid) is source
            and source._combat_generation == job.generation)


def _present(sim, unit):
    return (unit is not None and unit.alive and unit.current_hp > 0
            and sim.by_uid.get(unit.uid) is unit and unit.position in sim.board)


def _level(source):
    level = native_level(source)
    if level not in (1, 2, 3, 4):
        raise ValueError("Elder native level outside 1..4")
    return level


def _at(sim, source, n, key, level):
    # Shared level reader, so level-4 reads are audited like every principal (161.80).
    return float(level_value(sim, source, "ElderNative", key, n[key], level))


def _remove(source, status):
    if status is not None:
        source.status_effects = [s for s in source.status_effects if s is not status]
        source._invalidate()


def _after(sim, job, delay, callback):
    """Every phase step is owned by the activation; owner death cancels it (P10)."""
    def run():
        if _current(sim, job):
            callback()
    sim.schedule_effect(delay, run)


def _enemies_in_range(sim, source, hexes):
    return sorted((u for u in sim.enemies_of(source)
                   if _present(sim, u) and distance(source.position, u.position) <= hexes),
                  key=lambda u: u.uid)


# -- Ignite (P6) ------------------------------------------------------------

def _ignite(sim, n, source, target):
    from engine.combat import DamageType

    total = (target.derived_stats().max_health
             * _at(sim, source, n, "IgniteMaxHealthDamageByLevel", _level(source))
             * n["IgniteTotalDurationFactor"])
    ticks = round(n["IgniteDuration"] / n["IgnitePeriod"])
    if total <= 0:
        return
    generation = target._combat_generation

    def tick():
        if _present(sim, target) and target._combat_generation == generation:
            sim.deal_damage(source, target, total / ticks, DamageType.PHYSICAL,
                            source_label="elder_ignite")

    for ordinal in range(1, ticks + 1):
        sim.schedule_effect(ordinal * n["IgnitePeriod"], tick)


# -- Flame Breath (P3, P4) -------------------------------------------------

def _point(sim, n, hex_):
    return hex_point(sim.board, hex_, n["NativeDefaultBoardSlotSize"])


def _frame(sim, n, source, through):
    ox, oy = _point(sim, n, source.position)
    tx, ty = _point(sim, n, through.position)
    length = math.hypot(tx - ox, ty - oy)
    if length <= 0:
        return None
    return ox, oy, (tx - ox) / length, (ty - oy) / length


def _inside(sim, n, frame, unit, length, half_width):
    ox, oy, ux, uy = frame
    px, py = _point(sim, n, unit.position)
    along = (px - ox) * ux + (py - oy) * uy
    across = abs(-(px - ox) * uy + (py - oy) * ux)
    return 0.0 <= along <= length and across <= half_width + 1e-9, along


def _auto_attack_target(sim, source):
    target = sim.by_uid.get(source.target_uid) if source.target_uid is not None else None
    if (_present(sim, target) and target.team != source.team and not target.is_untargetable):
        return target
    return None


def _line_target(sim, n, source):
    enemies = [u for u in sim.enemies_of(source) if _present(sim, u)]
    candidates = [u for u in enemies if not u.is_untargetable]
    primary = _auto_attack_target(sim, source)
    best = None
    for candidate in candidates:
        frame = _frame(sim, n, source, candidate)
        if frame is None:
            continue
        inside = [u for u in enemies
                  if _inside(sim, n, frame, u, n["LineLength"], n["LineWidth"] / 2)[0]]
        if (n["MustIncludeAutoAttackTarget"] and primary is not None
                and not any(u is primary for u in inside)):
            continue
        key = (-len(inside), distance(source.position, candidate.position), candidate.uid)
        if best is None or key < best[0]:
            best = (key, candidate)
    if best is not None:
        return best[1]
    if primary is not None:
        return primary
    return min(candidates, key=lambda u: (distance(source.position, u.position), u.uid),
               default=None)


def _breath_hit(sim, job, target):
    from engine.combat import DamageType

    n, source = job.n, job.source
    if not _present(sim, target):
        return
    _ignite(sim, n, source, target)
    level = _level(source)
    multiplier = max((1 - _at(sim, source, n, "DamageReductionPerHitByLevel", level)) ** job.hits,
                     _at(sim, source, n, "MinimumDamageThresholdByLevel", level))
    job.hits += 1
    stats = source.derived_stats()
    amount = (_at(sim, source, n, "FireballDamageByLevel", level) * _normalized_ad(source, level)
              + _at(sim, source, n, "FireballDamageAPByLevel", level) * stats.ability_power_multiplier)
    if amount * multiplier > 0:
        sim.deal_damage(source, target, amount * multiplier, DamageType.PHYSICAL,
                        source_label="elder_breath")


def _normalized_ad(source, level):
    """Live AttackDamage attribute (1.0 fresh), as the native calc reads it."""
    profile = getattr(source.champion, "native_level_profile", None)
    if profile is not None:
        ordinary = profile.attack_damage(level) / profile.normalized_fresh_ad
    else:
        ordinary = source.champion.stats.attack_damage_at(source.star_level)
    return source.derived_stats().attack_damage / ordinary


def _breath_damage(sim, job):
    n, source = job.n, job.source
    target = _line_target(sim, n, source)
    if target is None:
        return
    frame = _frame(sim, n, source, target)
    if frame is None:
        return
    hits = []
    for unit in sim.enemies_of(source):
        if not _present(sim, unit):
            continue
        inside, along = _inside(sim, n, frame, unit, n["BreathProjectDistance"],
                                n["BreathBoxExtent"]["Y"])
        if inside:
            hits.append((along, unit.uid, unit))
    for along, _, unit in sorted(hits, key=lambda row: row[:2]):
        delay = max(0.0, along - n["BreathBoxExtent"]["X"]) / n["BreathMoveSpeed"]
        _after(sim, job, delay, lambda unit=unit: _breath_hit(sim, job, unit))


def breath(sim, n, source):
    job = _Job(source, source._combat_generation, n)
    state(sim, source).jobs.append(job)
    job.lock = StatusEffect("elder_breath_cast", None, stun=True, action_lock=True,
                            mana_lock=True, provider_uid=source.uid)
    source.add_status(job.lock)
    _after(sim, job, n["BreathDamageAt"], lambda: _breath_damage(sim, job))
    _after(sim, job, n["BreathUnlockAt"], lambda: _remove(source, job.lock))
    return job


# -- flight ------------------------------------------------------------------

def _invulnerable(n, source):
    return StatusEffect("elder_invulnerable", None, untargetable=True, provider_uid=source.uid,
                        native_granted_tags=frozenset(n["InvulnerableGrantedTags"]))


def _land(sim, job):
    n = job.n
    _after(sim, job, n["LandStunAt"], lambda: _fear(sim, job))
    _after(sim, job, n["LandFireballsAt"], lambda: _fire_rain(sim, job))
    _after(sim, job, n["LandUnlockAt"], lambda: _cleanup(sim, job))


def _fear(sim, job):
    n, source = job.n, job.source
    duration = _at(sim, source, n, "StunDurationByLevel", _level(source))
    for enemy in _enemies_in_range(sim, source, n["AreaHexRange"]):
        sim.apply_stun(enemy, duration, "elder_fear")


def _fire_rain(sim, job):
    n, source = job.n, job.source
    origin = _point(sim, n, source.position)
    for enemy in _enemies_in_range(sim, source, n["AreaHexRange"]):
        x, y = _point(sim, n, enemy.position)
        delay = math.hypot(x - origin[0], y - origin[1]) / n["FireRainMoveSpeed"]
        _after(sim, job, delay, lambda enemy=enemy: _present(sim, enemy)
               and _ignite(sim, n, source, enemy))


def _cleanup(sim, job):
    source = job.source
    _remove(source, job.invulnerable)
    _remove(source, job.lock)
    breath(sim, job.n, source)


def flight(sim, n, source, *, three_star):
    record = state(sim, source)
    record.post_flight = StatusEffect(
        "elder_post_flight", None,
        bonuses=StatBonuses({"omnivamp": n["PostFlightOmnivamp"]}), provider_uid=source.uid)
    source.add_status(record.post_flight)
    job = _Job(source, source._combat_generation, n)
    record.jobs.append(job)
    job.lock = StatusEffect("elder_flight", None, stun=True, action_lock=True, mana_lock=True,
                            untargetable=True, provider_uid=source.uid)
    source.add_status(job.lock)
    sim.close_attack_session(source)
    invulnerable_at = n["ThreeStarTakeoffInvulnerableAt" if three_star else "TakeoffInvulnerableAt"]
    end_flight = n["ThreeStarTakeoffEndFlightAt" if three_star else "TakeoffEndFlightAt"]

    def invulnerable():
        # native_defense.enemy_invulnerable admits only prepared-actor identities,
        # which the lazily created native event bus supplies (P9).
        _ = sim.native_events
        job.invulnerable = _invulnerable(n, source)
        source.add_status(job.invulnerable)
        if three_star:
            for index, at in enumerate(n["SpawnEventTimes"]):
                _after(sim, job, at, lambda index=index: _spawn(sim, job, index))

    _after(sim, job, invulnerable_at, invulnerable)
    _after(sim, job, end_flight, lambda: _land(sim, job))
    return job


# -- 3-star Riftbeasts (P11, P12, P13) ---------------------------------------

def _spawn(sim, job, index):
    n, source = job.n, job.source
    data_id = n["Riftbeasts"][index]
    runtime = sim.native_levels
    if runtime is None:
        raise UnsupportedNativeLevel("Elder Riftbeast branch requires the native level runtime")
    matches = [u for u in sim.teams[source.team]
               if _present(sim, u) and u.team == source.team and u.champion.id == data_id]
    if matches:
        pick = min(matches, key=lambda u: (-len(u.items), -u.combat_level, u.uid))
        runtime.apply(pick, program=n["ExistingLevelProgram"], provider=source)
        return
    program = runtime.catalog.programs[n["FreshLevelProgram"]] if runtime.catalog else None
    if program is None or not program.actor_base_route_resolved:
        raise UnsupportedNativeLevel("fresh Elder native base route remains unresolved")
    champion = sim.data.champions[data_id]
    board = sim.board
    column = sim.rng.randrange(board.cols)
    near = board.to_combat(source.team, board.half_rows - 1, column)
    jump = StatusEffect("elder_summon_jump", n["SummonJumpDuration"], stun=True,
                        action_lock=True, mana_lock=True, untargetable=True,
                        provider_uid=source.uid)

    def admit(unit):
        unit.native_tactician_damage = n["FreshTacticianDamage"]
        unit.native_team_size_contribution = n["FreshTeamSizeContribution"]
        unit.elder_created_by = source.uid

    unit = sim.summon(champion, source.team, near, star_level=1,
                      source_label="elder_riftbeast", before_admit=admit)
    if unit is None:
        return
    runtime.apply(unit, program=n["FreshLevelProgram"], provider=source)
    unit.add_status(jump)
    state(sim, source).created.append(unit)


# -- hooks ---------------------------------------------------------------------

def cast(ctx):
    n = parse(ctx.params)
    if n is None:
        return False
    sim, source = ctx.sim, ctx.source
    record = state(sim, source)
    post = record.post_flight
    if post is not None and any(s is post for s in source.status_effects):
        breath(sim, n, source)
    elif _level(source) >= n["ThreeStarMinimumLevel"]:
        flight(sim, n, source, three_star=True)
    else:
        flight(sim, n, source, three_star=False)
    return True


def died(ctx):
    """Owner death ends its activations; Ignites and created actors persist (P10, P13)."""
    record = ctx.sim.__dict__.get("_elder_native", {}).get(ctx.source.uid)
    if record is None:
        return
    for job in record.jobs:
        job.cancelled = True
        _remove(ctx.source, job.lock)
        _remove(ctx.source, job.invulnerable)
