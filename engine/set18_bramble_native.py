"""Native Bramble1–3star principal; batch161.67 declared timing/proc model.

Authored jump phase is a fixed movement clock convention. Per-packet armor
ignore never mutates the target. Frenzy uses absolute, death-independent expiry.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite

from engine.effects import (
    EffectTrigger,
    register,
    register_cast_admission,
    register_validator,
)
from engine.hexgrid import distance
from engine.native_fourth import COMBAT_LEVEL_MAX, level_value
from engine.stats import StatBonuses
from engine.unit import StatusEffect

EFFECT = 'ability_DA_Brambleback18'
NAMESPACE = 'BrambleNative'


def _number(value, *, positive=False):
    try:
        valid = type(value) in (int, float) and isfinite(value) and (value > 0 if positive else value >= 0)
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('Bramble native finite magnitude required')
    return float(value)


def _native(params, star):
    n = params.get(NAMESPACE)
    if not isinstance(n, Mapping) or type(n.get('Version')) is not int or n['Version'] != 1:
        raise ValueError('Bramble native version required')
    # Combat level 4 is reachable only for an approved fourth principal (161.80).
    if type(star) is not int or not 1 <= star <= COMBAT_LEVEL_MAX:
        raise ValueError('Bramble native supported star required')
    for key in ('OrdinaryDamage', 'LeapDamage', 'BonusAD', 'ArmorIgnoreAP'):
        values = n.get(key)
        if not isinstance(values, (list, tuple)) or len(values) != 3:
            raise ValueError('Bramble native complete star table required')
        for value in values:
            _number(value, positive=key == 'OrdinaryDamage')
    for key in ('FrenzyDuration', 'CastUnlockDelay', 'JumpDuration', 'JumpHitDelay',
                'JumpUnlockDelay', 'NativeBaseAttackSpeed', 'MinimumAfterAttack',
                'BurnDuration', 'BurnPeriod'):
        _number(n.get(key), positive=True)
    for key in ('ArmorIgnoreFlat', 'BurnFraction', 'HealMaxHPFraction'):
        if _number(n.get(key)) > 1:
            raise ValueError('Bramble native fraction outside interval')
    bounds = n.get('JumpAttackSpeedClamp')
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError('Bramble native jump speed bounds required')
    for value in bounds:
        _number(value, positive=True)
    if bounds[0] > bounds[1] or n['JumpHitDelay'] >= n['JumpUnlockDelay']:
        raise ValueError('Bramble native phase ordering required')
    if n['CastUnlockDelay'] > n['FrenzyDuration'] or n['BurnPeriod'] > n['BurnDuration']:
        raise ValueError('Bramble native duration ordering required')
    if (n.get('DamageSourceTag') != 'Damage.Source.Unit'
            or n.get('BurnSourceTag') != 'Damage.Source.Item'
            or n.get('BurnAllowsOmnivamp') is not False
            or n.get('BurnResetPeriod') is not False):
        raise ValueError('Bramble native packet policy required')
    return n


@register_validator(EFFECT)
def validate(params, star):
    if NAMESPACE in params:
        _native(params, star)


def _present(sim, source, generation=None):
    return (source.alive and source.current_hp > 0 and source.position in sim.board
            and sim.by_uid.get(source.uid) is source
            and (generation is None or source._combat_generation == generation))


def _enemy(sim, source, target):
    return (target is not None and _present(sim, target)
            and target.team != source.team and not target.is_untargetable)


@register_cast_admission(EFFECT)
def admit(sim, source):
    if NAMESPACE not in source.champion.ability.params:
        return True
    return _present(sim, source) and not source.is_stunned


@dataclass
class _State:
    owner: object
    generation: int
    n: Mapping
    first: bool = False
    last_attack: float = float('-inf')
    queued: bool = False
    leaping: bool = False
    block_queue: bool = False
    cancelled: bool = False
    cast_locks: list = field(default_factory=list)
    leap_lock: object = None
    frenzy: object = None
    frenzy_end: float = 0
    reserved: object = None


def _states(sim):
    return sim.__dict__.setdefault('_bramble_native_states', {})


def _state(ctx):
    n = _native(ctx.params, ctx.star_level)
    old = _states(ctx.sim).get(ctx.source.uid)
    if old is None or old.owner is not ctx.source or old.generation != ctx.source._combat_generation or old.cancelled:
        old = _State(ctx.source, ctx.source._combat_generation, n)
        _states(ctx.sim)[ctx.source.uid] = old
    return old


def _valid(sim, state):
    return not state.cancelled and _present(sim, state.owner, state.generation)


def _remove(source, status):
    source.status_effects = [s for s in source.status_effects if s is not status]
    source._invalidate()


def _target(sim, source):
    chosen = sim._select_target(source)
    if _enemy(sim, source, chosen):
        return chosen
    enemies = [u for u in sim.enemies_of(source) if _enemy(sim, source, u)]
    return min(enemies, key=lambda u: (distance(source.position, u.position), u.uid), default=None)


def _external_root(state):
    return any(s is not state.leap_lock and (s.root or s.stun or s.action_lock)
               for s in state.owner.status_effects)


def _release(sim, state):
    reservations = sim.__dict__.setdefault('_bramble_native_reservations', {})
    if reservations.get(state.reserved) is state:
        reservations.pop(state.reserved)
    state.reserved = None


def _drain(sim, state):
    if not _valid(sim, state) or not state.queued or state.leaping or state.block_queue:
        return
    source, n = state.owner, state.n
    if source.is_stunned or state.cast_locks:
        return
    remaining = state.last_attack + n['MinimumAfterAttack'] - sim.t
    if remaining > 1e-12:
        sim.schedule_effect(remaining, lambda: _drain(sim, state))
        return
    target = _target(sim, source)
    if target is None:
        state.queued = False
        return
    state.queued, state.leaping, state.block_queue = False, True, True
    source.target_uid = target.uid
    state.leap_lock = StatusEffect('bramble_native_leap', stun=True, action_lock=True, mana_lock=True, provider_uid=source.uid)
    source.add_status(state.leap_lock)
    reservations = sim.__dict__.setdefault('_bramble_native_reservations', {})
    choices = [h for h in sim.board.neighbors(target.position)
               if (h not in sim.occupied or h == source.position) and h not in reservations]
    destination = min(choices, key=lambda h: (distance(source.position, h), h.q, h.r), default=source.position)
    if not _external_root(state):
        state.reserved = destination
        reservations[destination] = state

    def landed():
        if not _valid(sim, state):
            _release(sim, state)
            return
        # Destination reservation does not displace a later entering body.
        if state.reserved is not None and not _external_root(state):
            if state.reserved not in sim.occupied or sim.occupied.get(state.reserved) == source.uid:
                from engine.set18_gnar import _move
                _move(sim, source, state.reserved, 'bramble_leap')
        _release(sim, state)
        low, high = n['JumpAttackSpeedClamp']
        speed = min(high, max(low, source.derived_stats().attack_speed / n['NativeBaseAttackSpeed']))

        def hit():
            if not _valid(sim, state):
                return
            state.block_queue = False
            victim = _target(sim, source)
            if victim is not None:
                from engine.combat import DamageType
                level = source.combat_level
                leap = level_value(sim, source, NAMESPACE, 'LeapDamage', n['LeapDamage'], level)
                ordinary = level_value(sim, source, NAMESPACE, 'OrdinaryDamage', n['OrdinaryDamage'], level)
                damage = leap * source.derived_stats().attack_damage / ordinary
                sim.deal_damage(source, victim, damage, DamageType.PHYSICAL,
                                source_label='bramble_leap', is_attack=True, can_crit=True,
                                damage_source_tag=n['DamageSourceTag'])

        def unlock():
            if not _valid(sim, state):
                return
            _remove(source, state.leap_lock)
            state.leap_lock = None
            state.leaping = False
            _drain(sim, state)
        sim.schedule_effect(n['JumpHitDelay'] / speed, hit)
        sim.schedule_effect(n['JumpUnlockDelay'] / speed, unlock)
    sim.schedule_effect(n['JumpDuration'], landed)


def bramble_cast(ctx):
    if NAMESPACE not in ctx.params:
        return False
    n = _native(ctx.params, ctx.star_level)
    if not _present(ctx.sim, ctx.source) or ctx.source.is_stunned:
        return True
    sim, source, state = ctx.sim, ctx.source, _state(ctx)
    # Explicit owned refresh convention: no replacement of unrelated providers.
    for status in tuple(source.status_effects):
        if status.source == 'bramble_native_frenzy' and status.provider_uid == source.uid:
            _remove(source, status)
    frenzy = StatusEffect('bramble_native_frenzy',
                          bonuses=StatBonuses({'attack_damage_pct': level_value(
                              ctx.sim, ctx.source, NAMESPACE, 'BonusAD', n['BonusAD'], ctx.star_level)}),
                          mana_lock=True, provider_uid=source.uid)
    state.frenzy, state.frenzy_end = frenzy, sim.t + n['FrenzyDuration']
    source.add_status(frenzy)
    sim.__dict__.setdefault('_bramble_native_frenzy', {})[source.uid] = (source, state.generation, frenzy, state.frenzy_end)
    lock = StatusEffect('bramble_native_cast', stun=True, action_lock=True, mana_lock=True, provider_uid=source.uid)
    state.cast_locks.append(lock)
    source.add_status(lock)

    def expire():
        # Cleanup remains safe on a dead original owner; exact status identity
        # prevents old refresh callbacks erasing a new contribution.
        _remove(source, frenzy)
    sim.schedule_effect(n['FrenzyDuration'], expire)

    def unlock():
        _remove(source, lock)
        state.cast_locks = [s for s in state.cast_locks if s is not lock]
        if _valid(sim, state):
            _drain(sim, state)
    sim.schedule_effect(n['CastUnlockDelay'], unlock)
    return True


def bramble_enemy_death(ctx):
    if NAMESPACE not in ctx.params:
        return False
    _native(ctx.params, ctx.star_level)
    if not _present(ctx.sim, ctx.source) or ctx.enemy_death_target_match is not True:
        return True
    state = _state(ctx)
    if state.first and not state.block_queue:
        state.queued = True
        _drain(ctx.sim, state)
    return True


@register(EFFECT, EffectTrigger.ON_COMBAT_START)
def combat_start(ctx):
    if NAMESPACE in ctx.params:
        _state(ctx)


@register(EFFECT, EffectTrigger.ON_ATTACK_PREPARE)
def attack_prepare(ctx):
    if NAMESPACE in ctx.params:
        state = _state(ctx)
        if _valid(ctx.sim, state) and _enemy(ctx.sim, ctx.source, ctx.target):
            state.first, state.last_attack = True, ctx.sim.t
    return None


@register(EFFECT, EffectTrigger.PERIODIC)
def periodic(ctx):
    if NAMESPACE in ctx.params:
        state = _state(ctx)
        _drain(ctx.sim, state)


@register(EFFECT, EffectTrigger.ON_DEATH)
def death(ctx):
    if NAMESPACE not in ctx.params:
        return
    _native(ctx.params, ctx.star_level)
    state = _states(ctx.sim).get(ctx.source.uid)
    if state is None or state.owner is not ctx.source or state.generation != ctx.source._combat_generation:
        return
    state.cancelled, state.queued = True, False
    for status in [*state.cast_locks, state.leap_lock]:
        _remove(ctx.source, status)
    state.cast_locks.clear()
    state.leap_lock = None
    _release(ctx.sim, state)


@register(EFFECT, EffectTrigger.PHYSICAL_ARMOR_IGNORE)
def armor_ignore(ctx):
    if NAMESPACE not in ctx.params:
        return None
    n = _native(ctx.params, ctx.star_level)
    if (not _present(ctx.sim, ctx.source) or not ctx.is_attack or not ctx.trigger_effects
            or ctx.damage_source_tag != n['DamageSourceTag']):
        return None
    owned = ctx.sim.__dict__.get('_bramble_native_frenzy', {}).get(ctx.source.uid)
    if (owned is None or owned[0] is not ctx.source or owned[1] != ctx.source._combat_generation
            or ctx.sim.t >= owned[3] or owned[2] not in ctx.source.status_effects):
        return None
    armor_ap = level_value(ctx.sim, ctx.source, NAMESPACE, 'ArmorIgnoreAP', n['ArmorIgnoreAP'], ctx.star_level)
    fraction = n['ArmorIgnoreFlat'] + armor_ap * ctx.source.derived_stats().ability_power_multiplier
    return min(1.0, max(0.0, fraction))


def red_buff(ctx):
    if NAMESPACE not in ctx.params:
        return False
    n = _native(ctx.params, ctx.star_level)
    source, target, sim = ctx.source, ctx.target, ctx.sim
    if (not _present(sim, source) or source.is_summon or not source.alpha_active
            or not ctx.is_attack or not ctx.trigger_effects or ctx.amount <= 0
            or ctx.damage_source_tag != n['DamageSourceTag'] or target is None
            or target.team == source.team or sim.by_uid.get(target.uid) is not target):
        return True
    if target.alive and target.current_hp > 0:
        sim.apply_burn(source, target, n['BurnFraction'], n['BurnDuration'],
                       ticks_per_second=1 / n['BurnPeriod'], source_label='bramble_red_buff',
                       damage_source_tag=n['BurnSourceTag'], allow_omnivamp=n['BurnAllowsOmnivamp'],
                       reset_tick_on_refresh=n['BurnResetPeriod'])
    sim.heal(source, source.derived_stats().max_health * n['HealMaxHPFraction'], 'bramble_red_buff')
    return True
