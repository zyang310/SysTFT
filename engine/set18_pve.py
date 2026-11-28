"""Source-compiled native PvE principal effects (161.67).

Default-flow times, row-major geometry, live AA retargeting and interruption
on death/reset use the preregistered simulator conventions. Damage/shields
read direct calculation magnitudes, independent of AP and engine star level.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite

from engine.effects import (
    EffectTrigger,
    consume_native_cast,
    register,
    register_cast_admission,
    register_validator,
)
from engine.hexgrid import distance
from engine.schema import STAR_LEVELS
from engine.stats import StatBonuses
from engine.unit import StatusEffect, UnitInstance

BASIC = 'pve_native_basic'
SHIELD = 'pve_native_shield'
ENRAGE = 'pve_native_enrage'
CHOMP = 'pve_native_chomp'
BOLT = 'pve_native_bolt'
EFFECT_IDS = (BASIC, SHIELD, ENRAGE, CHOMP, BOLT)


def _scalar(params, key, *, positive=False):
    value = params.get(key)
    try:
        valid = type(value) in (int, float) and isfinite(value) and value >= 0
    except (OverflowError, ValueError):
        valid = False
    if not valid or (positive and value <= 0):
        raise ValueError(f'native PvE requires finite valid {key}')
    return float(value)


def validate_parameters(effect_id, params, star_level):
    if effect_id not in EFFECT_IDS:
        return
    if type(star_level) is not int or not 1 <= star_level <= STAR_LEVELS:
        raise ValueError('native PvE requires an integer engine star level')
    common = {'NativeAbilityLevel', 'MovementSpeed', 'BaseMovementSpeed'}
    extra = {
        BASIC: {'CastProfile'}, SHIELD: {'CastProfile', 'HealthThreshold', 'Shield'},
        ENRAGE: {'CastProfile', 'HealthThreshold', 'AttackSpeedMultiplier', 'AttackDamageRatio', 'TriggerDelay'},
        CHOMP: {'NativeOwnedCastLock', 'DamageSourceTag', 'Damage', 'DamageDelay', 'CastDuration'},
        BOLT: {'NativeOwnedCastLock', 'DamageSourceTag', 'Damage', 'HexRange', 'CastSpellDelay', 'BoltDamageDelay', 'CastDuration'},
    }[effect_id]
    if set(params) != common | extra:
        raise ValueError('native PvE parameter set differs')
    if type(params['NativeAbilityLevel']) is not int or params['NativeAbilityLevel'] < 1:
        raise ValueError('native PvE requires a literal native ability level')
    for key in ('MovementSpeed', 'BaseMovementSpeed'):
        _scalar(params, key, positive=True)
    if effect_id in (BASIC, SHIELD, ENRAGE):
        if params['CastProfile'] != 'passive':
            raise ValueError('native PvE passive cannot cast')
    else:
        from engine.native_combat_rules import _tags

        if params['NativeOwnedCastLock'] is not True:
            raise ValueError('native PvE must own its exact cast lock')
        _tags([params['DamageSourceTag']])
        _scalar(params, 'Damage')
        _scalar(params, 'CastDuration', positive=True)
    if effect_id in (SHIELD, ENRAGE):
        if not 0 < _scalar(params, 'HealthThreshold') <= 1:
            raise ValueError('native PvE health threshold must be in(0,1]')
    if effect_id == SHIELD:
        _scalar(params, 'Shield')
    if effect_id == ENRAGE:
        _scalar(params, 'AttackSpeedMultiplier', positive=True)
        _scalar(params, 'AttackDamageRatio')
        _scalar(params, 'TriggerDelay')
    if effect_id == CHOMP and _scalar(params, 'DamageDelay') > params['CastDuration']:
        raise ValueError('native PvE damage cannot follow cast completion')
    if effect_id == BOLT:
        if type(params['HexRange']) is not int or params['HexRange'] < 0:
            raise ValueError('native PvE hex radius must be an integer')
        if _scalar(params, 'CastSpellDelay') + _scalar(params, 'BoltDamageDelay') > params['CastDuration']:
            raise ValueError('native PvE bolt cannot follow cast completion')


@dataclass
class _Job:
    generation: int
    lock: StatusEffect
    cancelled: bool = False
    finished: bool = False
    cast_event: bool = False
    damage_event: bool = False
    bolt_started: bool = False


@dataclass
class _State:
    owner: UnitInstance
    generation: int
    initialized: bool = False
    threshold_consumed: bool = False
    enrage_applied: bool = False
    cancelled: bool = False
    jobs: list[_Job] = field(default_factory=list)


def _present(sim, unit, generation=None):
    return (unit is not None and unit.alive and unit.current_hp > 0 and unit.position is not None
            and sim.by_uid.get(unit.uid) is unit
            and (generation is None or unit._combat_generation == generation))


def _state(sim, source):
    states = sim.__dict__.setdefault('_native_pve_states', {})
    state = states.get(source.uid)
    if state is None or state.owner is not source or state.generation != source._combat_generation:
        state = states[source.uid] = _State(source, source._combat_generation)
    return state


def _active(sim, source, job):
    return _present(sim, source, job.generation) and not job.cancelled and not job.finished


def _target(sim, source):
    selected = sim._select_target(source)
    return selected if (_present(sim, selected) and selected.team != source.team
                        and not selected.is_untargetable) else None


def _startup(ctx):
    effect_id = ctx.source.champion.ability.effect_id
    validate_parameters(effect_id, ctx.params, ctx.star_level)
    source, sim = ctx.source, ctx.sim
    if not _present(sim, source):
        return
    state = _state(sim, source)
    if state.initialized:
        return
    state.initialized = True
    source.add_status(StatusEffect('native_pve_movement', remaining=None,
                                  movement_speed_pct=ctx.params['MovementSpeed'] / ctx.params['BaseMovementSpeed'] - 1))


def _threshold(ctx):
    source, sim = ctx.source, ctx.sim
    effect_id = source.champion.ability.effect_id
    validate_parameters(effect_id, ctx.params, ctx.star_level)
    if not _present(sim, source):
        return
    state = _state(sim, source)
    maximum = source.derived_stats().max_health
    if (state.cancelled or state.threshold_consumed or maximum <= 0
            or source.current_hp / maximum > ctx.params['HealthThreshold']):
        return
    # Reentrant shield/item reactions cannot create another watcher grant.
    state.threshold_consumed = True
    if effect_id == SHIELD:
        sim.apply_shield(source, ctx.params['Shield'], duration=None, source_label=effect_id)
        return

    def enrage():
        if state.cancelled or state.enrage_applied or not _present(sim, source, state.generation):
            return
        state.enrage_applied = True
        source.add_status(StatusEffect(effect_id, remaining=None, bonuses=StatBonuses({
            'attack_speed_pct': ctx.params['AttackSpeedMultiplier'] - 1,
            'attack_damage_pct': ctx.params['AttackDamageRatio'],
        })))

    sim.schedule_effect(ctx.params['TriggerDelay'], enrage)


def _finish(sim, source, job):
    if job.finished:
        return
    job.finished = True
    if source._combat_generation == job.generation:
        source.status_effects = [s for s in source.status_effects if s is not job.lock]
        source._invalidate()


def _cast(ctx):
    source, sim = ctx.source, ctx.sim
    effect_id = source.champion.ability.effect_id
    validate_parameters(effect_id, ctx.params, ctx.star_level)
    if not _present(sim, source) or source.is_stunned or not consume_native_cast(ctx):
        return
    lock = StatusEffect(effect_id + '_lock', remaining=None, stun=True, action_lock=True, mana_lock=True)
    job = _Job(source._combat_generation, lock)
    _state(sim, source).jobs.append(job)
    source.add_status(lock)

    def damage():
        if not _active(sim, source, job) or job.damage_event:
            return
        job.damage_event = True
        if effect_id == BOLT and not job.bolt_started:
            return
        target = _target(sim, source)
        if target is None:
            return
        from engine.combat import DamageType

        victims = (target,) if effect_id == CHOMP else tuple(sorted(
            (u for u in sim.enemies_of(source) if _present(sim, u)
             and distance(u.position, target.position) <= ctx.params['HexRange']), key=lambda u: u.uid))
        for victim in victims:
            if not _active(sim, source, job):
                break
            sim.deal_damage(source, victim, ctx.params['Damage'], DamageType.MAGIC,
                            source_label=effect_id, damage_source_tag=ctx.params['DamageSourceTag'])

    if effect_id == CHOMP:
        sim.schedule_effect(ctx.params['DamageDelay'], damage)
    else:
        def cast_spell():
            if not _active(sim, source, job) or job.cast_event:
                return
            job.cast_event = True
            job.bolt_started = _target(sim, source) is not None

        # Prequeue all logical deadlines so coarse catch-up cannot push a
        # nested projectile behind the already queued cast-stop callback.
        sim.schedule_effect(ctx.params['CastSpellDelay'], cast_spell)
        sim.schedule_effect(ctx.params['CastSpellDelay'] + ctx.params['BoltDamageDelay'], damage)
    sim.schedule_effect(ctx.params['CastDuration'], lambda: _finish(sim, source, job))


def _death(ctx):
    state = ctx.sim.__dict__.get('_native_pve_states', {}).get(ctx.source.uid)
    if (state is None or state.owner is not ctx.source
            or state.generation != ctx.source._combat_generation):
        return
    state.cancelled = True
    for job in state.jobs:
        job.cancelled = True
        _finish(ctx.sim, ctx.source, job)


for _effect in EFFECT_IDS:
    register_validator(_effect)(lambda params, star, effect=_effect: validate_parameters(effect, params, star))
    register(_effect, EffectTrigger.ON_COMBAT_START)(_startup)
    register(_effect, EffectTrigger.ON_DEATH, secondary=True)(_death)
for _effect in (SHIELD, ENRAGE):
    register(_effect, EffectTrigger.ON_HEALTH_CHANGED, secondary=True)(_threshold)
for _effect in (CHOMP, BOLT):
    register_cast_admission(_effect)(lambda sim, source: _present(sim, source) and not source.is_stunned)
    register(_effect)(_cast)
