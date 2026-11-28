"""Native Alune/Attuned and selected AD Yi principal models (161.66).

Magnitudes and clocks are supplied by the guarded native data contract. The
prospective timing, geometry, overlap and UID-tie conventions are recorded in
doc99 entry161.66; none is independent live-client conformance.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite

from engine.effects import (
    EffectTrigger,
    register,
    register_cast_admission,
    register_validator,
)
from engine.hexgrid import distance
from engine.native_fourth import COMBAT_LEVEL_MAX
from engine.schema import STAR_LEVELS
from engine.stats import StatBonuses
from engine.trait_effects import register_trait
from engine.unit import StatusEffect

ALUNE = 'ability_DA_18_Alune'
YI = 'ability_DA_18_MasterYi_AD'
ATTUNED = 'DA_AluneUniqueTrait18'


def _scalar(params, key, *, positive=False, maximum=None):
    value = params.get(key)
    try:
        finite = not isinstance(value, bool) and isinstance(value, (int, float)) and isfinite(value)
    except OverflowError:
        finite = False
    if (not finite or value < 0 or (positive and value <= 0)
            or (maximum is not None and value > maximum)):
        raise ValueError(f'Alune/Yi requires finite valid {key}')
    return float(value)


def _integer(params, key, *, positive=True):
    value = _scalar(params, key, positive=positive)
    if not value.is_integer():
        raise ValueError(f'Alune/Yi requires integral {key}')
    return int(value)


def validate_parameters(effect_id, params, star_level):
    """Validate before combat commits; the root cast path calls this too."""
    if effect_id not in (ALUNE, YI):
        return
    # Combat level 4 is reachable only for an approved fourth principal (161.80).
    if type(star_level) is not int or not 1 <= star_level <= COMBAT_LEVEL_MAX:
        raise ValueError('Alune/Yi requires a supported integer combat level')
    if effect_id == YI:
        _integer(params, 'DoubleStrikeAttackCount')
        for key in ('SecondStrikeDelayAttackFraction', 'TakedownMovementSpeedDuration', 'BaseMovementSpeed'):
            _scalar(params, key, positive=True)
        for key in ('DoubleStrikeAttackSpeedFlat', 'DoubleStrikeAttackSpeedAPRatio', 'TakedownMovementSpeedBonus'):
            _scalar(params, key)
        return
    for key in ('Damage', 'FullMoonDamage'):
        values = params.get(key)
        if not isinstance(values, (list, tuple)) or len(values) != STAR_LEVELS:
            raise ValueError(f'Alune/Yi requires complete {key} star table')
        for value in values:
            _scalar({'value': value}, 'value')
    for key in ('NumMoonshards', 'NumEnemies', 'ThreeStarMoonCount'):
        _integer(params, key)
    for key in ('MoonshardInterval', 'ShardFireDelay', 'MoonfallImpactDelay',
                'MoonfallCastDuration', 'ThreeStarMoonInterval', 'ThreeStarStunDuration',
                'ThreeStarLevelThreshold'):
        _scalar(params, key, positive=True)
    _scalar(params, 'FinalMoonDamageFraction', maximum=1)
    if params['MoonfallCastDuration'] < params['MoonfallImpactDelay']:
        raise ValueError('Alune/Yi cast unlock cannot precede its normal moon impact')
    if params['ThreeStarLevelThreshold'] >= STAR_LEVELS:
        raise ValueError('Alune/Yi capstone threshold excludes every supported star')


def validate_attuned(params):
    count = _integer(params, 'MoonPhaseCount')
    full = _integer(params, 'FullMoonPhaseIndex', positive=False)
    amp = _integer(params, 'DamageAmpStartPhaseIndex')
    if not 0 < amp < full == count - 1:
        raise ValueError('Alune/Yi requires ordered complete Attuned phase bounds')
    _scalar(params, 'Durability', maximum=1)
    _scalar(params, 'DamageAmp')


@register_validator(YI)
def validate_yi_parameters(params, star_level):
    validate_parameters(YI, params, star_level)


@register_validator(ALUNE)
def validate_alune_parameters(params, star_level):
    validate_parameters(ALUNE, params, star_level)


def _present(sim, source, generation=None):
    return (source.alive and source.current_hp > 0 and source.position is not None
            and sim.by_uid.get(source.uid) is source
            and (generation is None or source._combat_generation == generation))


@register_cast_admission(ALUNE)
def alune_cast_admission(sim, source):
    return _present(sim, source) and not source.is_stunned


def _targetable(sim, source, target):
    return (target is not None and _present(sim, target)
            and target.team == 1 - source.team and not target.is_untargetable)


def _nearest(sim, source):
    if source.position is None:
        return []
    return sorted((t for t in sim.enemies_of(source) if _targetable(sim, source, t)),
                  key=lambda t: (distance(source.position, t.position), t.uid))


def _replace_owned(source, label, status=None):
    source.status_effects = [s for s in source.status_effects if s.source != label]
    source._invalidate()
    if status is not None:
        source.add_status(status)


@register(YI, EffectTrigger.ON_ATTACK_PREPARE)
def yi_prepare(ctx):
    """A committed third launch owns one connected-hit continuation."""
    from engine.combat import AttackPayload, DamageType

    validate_parameters(YI, ctx.params, ctx.star_level)
    source, sim = ctx.source, ctx.sim
    count = int(ctx.number('DoubleStrikeAttackCount'))
    if count <= 0 or not _present(sim, source):
        return None
    ordinal = source.counters.get('yi_ordinary_launches', 0) + 1
    source.counters['yi_ordinary_launches'] = ordinal
    if ordinal % count:
        return None
    generation = source._combat_generation
    death_serial = source.counters.get('yi_death_serial', 0)

    def connected(impact):
        if (not _present(sim, source, generation)
                or source.counters.get('yi_death_serial', 0) != death_serial):
            return
        # Native custom launch captures this before applying its own AS grant.
        before = source.derived_stats()
        delay = ctx.number('SecondStrikeDelayAttackFraction') / before.attack_speed
        bonus = (ctx.number('DoubleStrikeAttackSpeedFlat')
                 + ctx.number('DoubleStrikeAttackSpeedAPRatio') * before.ability_power_multiplier)
        if bonus:
            source.add_status(StatusEffect('yi_double_strike_as',
                                          bonuses=StatBonuses({'attack_speed_pct': bonus})))
        original = impact.target

        def strike():
            if (not _present(sim, source, generation)
                    or source.counters.get('yi_death_serial', 0) != death_serial):
                return
            target = original if _targetable(sim, source, original) else next(iter(_nearest(sim, source)), None)
            if target is not None:
                sim.secondary_attack(source, target, source_label='yi_double_strike')

        sim.schedule_effect(delay, strike)

    return AttackPayload(source.derived_stats().attack_damage, DamageType.PHYSICAL,
                         on_hit=connected, is_replacement=False,
                         on_hit_requires_living_target=False)


@register(YI, EffectTrigger.ON_TAKEDOWN, secondary=True)
def yi_takedown(ctx):
    validate_parameters(YI, ctx.params, ctx.star_level)
    source = ctx.source
    if not _present(ctx.sim, source):
        return
    baseline = ctx.number('BaseMovementSpeed')
    duration = ctx.number('TakedownMovementSpeedDuration')
    if baseline <= 0 or duration <= 0:
        return
    _replace_owned(source, 'yi_takedown_movement', StatusEffect(
        'yi_takedown_movement', remaining=duration,
        movement_speed_pct=ctx.number('TakedownMovementSpeedBonus') / baseline,
    ))


@register(YI, EffectTrigger.ON_DEATH, secondary=True)
def yi_died(ctx):
    """Reviving before a deadline cannot revive an unpaid second strike."""
    validate_parameters(YI, ctx.params, ctx.star_level)
    ctx.source.counters['yi_death_serial'] = ctx.source.counters.get('yi_death_serial', 0) + 1


@dataclass
class _MoonState:
    selected: object
    generation: int
    params: dict
    phase: int = 0


def _states(sim):
    return sim.__dict__.setdefault('_attuned_moon_states', {})


def _state_valid(sim, state):
    return (sim.by_uid.get(state.selected.uid) is state.selected
            and state.selected._combat_generation == state.generation)


def _refresh_moon(sim, team, state):
    if not _state_valid(sim, state):
        return
    above = state.phase >= state.params['DamageAmpStartPhaseIndex']
    bonuses = {'damage_amp': state.params.get('DamageAmp', 0.0)} if above else {
        'durability': state.params.get('Durability', 0.0)}
    for unit in sim.living(team):
        if sim.by_uid.get(unit.uid) is not unit:
            continue
        owned = [s for s in unit.status_effects if s.source == 'attuned_moon_phase']
        if len(owned) == 1 and owned[0].bonuses.values == bonuses:
            continue
        _replace_owned(unit, 'attuned_moon_phase', StatusEffect(
            'attuned_moon_phase', bonuses=StatBonuses(dict(bonuses))))


@register_trait(ATTUNED)
def attuned_start(ctx):
    validate_attuned(ctx.params)
    candidates = [u for u in ctx.members if u.champion.ability is not None
                  and u.champion.ability.effect_id == ALUNE and _present(ctx.sim, u)]
    if not candidates:
        return
    # Native rule sorts fielded time, then level, then equipped copy count.
    # UID is the explicit stable substitute for unavailable fielded history.
    selected = max(candidates, key=lambda u: (len(u.items), u.combat_level, -u.uid))
    state = _MoonState(selected, selected._combat_generation, dict(ctx.params))
    _states(ctx.sim)[ctx.team] = state
    _refresh_moon(ctx.sim, ctx.team, state)


@register_trait(ATTUNED, EffectTrigger.PERIODIC)
def attuned_periodic(ctx):
    validate_attuned(ctx.params)
    state = _states(ctx.sim).get(ctx.team)
    if state is not None:
        _refresh_moon(ctx.sim, ctx.team, state)


@dataclass
class _CastJob:
    generation: int
    lock: StatusEffect
    advance: bool = False
    finished: bool = False
    cancelled: bool = False
    targets: list = field(default_factory=list)


def _jobs(sim):
    return sim.__dict__.setdefault('_alune_cast_jobs', {})


@register_trait(ATTUNED, EffectTrigger.ON_CAST)
def attuned_cast(ctx):
    validate_attuned(ctx.params)
    state = _states(ctx.sim).get(ctx.team)
    if state is None or not _state_valid(ctx.sim, state) or ctx.unit is not state.selected:
        return
    job = _jobs(ctx.sim).get(ctx.unit.uid)
    if job is not None and job.generation == ctx.unit._combat_generation and not job.finished:
        job.advance = True


def _finish(sim, source, job):
    if job.finished:
        return
    job.finished = True
    if not _present(sim, source, job.generation) or job.cancelled:
        return
    source.status_effects = [s for s in source.status_effects if s is not job.lock]
    source._invalidate()
    state = _states(sim).get(source.team)
    if job.advance and state is not None and _state_valid(sim, state) and state.selected is source:
        count = int(state.params.get('MoonPhaseCount', 0))
        if count > 0:
            state.phase = (state.phase + 1) % count
            _refresh_moon(sim, source.team, state)


def _moon_impact(ctx, job, *, stun):
    from engine.combat import DamageType

    sim, source = ctx.sim, ctx.source
    if not _present(sim, source, job.generation) or job.cancelled:
        return
    victims = sorted((u for u in sim.living(1 - source.team)
                      if u.position is not None and sim.by_uid.get(u.uid) is u), key=lambda u: u.uid)
    if not victims:
        return
    # Same native cohort/denominator is retained for both ordered components.
    amount = ctx.number('FullMoonDamage') * source.derived_stats().ability_power_multiplier / len(victims)
    final = ctx.number('FinalMoonDamageFraction')
    for fraction, label in ((1.0 - final, 'alune_moon'), (final, 'alune_moon_final')):
        for target in victims:
            if not _present(sim, source, job.generation) or job.cancelled:
                return
            if target.alive:
                sim.deal_damage(source, target, amount * fraction, DamageType.MAGIC, source_label=label)
    if stun:
        for target in victims:
            if _present(sim, source, job.generation) and not job.cancelled and target.alive:
                sim.apply_stun(target, ctx.number('ThreeStarStunDuration'), source_label='alune_capstone_stun')


@register(ALUNE)
def alune(ctx):
    validate_parameters(ALUNE, ctx.params, ctx.star_level)
    sim, source = ctx.sim, ctx.source
    if not _present(sim, source):
        return
    capstone = ctx.star_level > ctx.number('ThreeStarLevelThreshold')
    state = _states(sim).get(source.team)
    full = state is not None and _state_valid(sim, state) and state.phase == state.params.get('FullMoonPhaseIndex')
    if capstone:
        count = int(ctx.number('ThreeStarMoonCount'))
        interval = ctx.number('ThreeStarMoonInterval')
        finish = max(0.0, (count - 1) * interval)
    elif full:
        count, interval = 1, 0.0
        finish = ctx.number('MoonfallCastDuration')
    else:
        count = int(ctx.number('NumMoonshards'))
        interval = ctx.number('MoonshardInterval')
        finish = ctx.number('ShardFireDelay') + max(0.0, (count - 1) * interval)
    if count <= 0 or finish < 0:
        return
    lock = StatusEffect('alune_cast_lock', remaining=None, stun=True, mana_lock=True, action_lock=True)
    source.add_status(lock)  # Native casting state is a self lock, not incoming CC.
    job = _CastJob(source._combat_generation, lock)
    _jobs(sim)[source.uid] = job
    sim.__dict__.setdefault('_alune_all_jobs', {}).setdefault(source.uid, []).append(job)
    if capstone or full:
        impact_delay = ctx.number('MoonfallImpactDelay')
        for ordinal in range(count):
            sim.schedule_effect(ordinal * interval + impact_delay,
                                lambda: _moon_impact(ctx, job, stun=capstone))
    else:
        width = int(ctx.number('NumEnemies'))
        # Native target cohort is chosen when the firing sequence begins,
        # after its initial windup, rather than when mana was committed.

        def shard(ordinal):
            from engine.combat import DamageType

            if not _present(sim, source, job.generation) or job.cancelled:
                return
            original = job.targets[ordinal % len(job.targets)] if job.targets else None
            if not _targetable(sim, source, original):
                job.targets = _nearest(sim, source)[:width]
                original = job.targets[ordinal % len(job.targets)] if job.targets else None
            if original is not None:
                amount = ctx.number('Damage') * source.derived_stats().ability_power_multiplier
                sim.deal_damage(source, original, amount, DamageType.MAGIC, source_label='alune_moonshard')

        for ordinal in range(count):
            sim.schedule_effect(ctx.number('ShardFireDelay') + ordinal * interval,
                                lambda ordinal=ordinal: shard(ordinal))
    sim.schedule_effect(finish, lambda: _finish(sim, source, job))


@register(ALUNE, EffectTrigger.ON_DEATH, secondary=True)
def alune_died(ctx):
    validate_parameters(ALUNE, ctx.params, ctx.star_level)
    source, sim = ctx.source, ctx.sim
    if sim.by_uid.get(source.uid) is not source:
        return
    jobs = sim.__dict__.get('_alune_all_jobs', {}).get(source.uid, ())
    cancelled_locks = set()
    for job in jobs:
        if job.generation == source._combat_generation:
            job.cancelled = True
            cancelled_locks.add(id(job.lock))
    source.status_effects = [s for s in source.status_effects if id(s) not in cancelled_locks]
    source._invalidate()
