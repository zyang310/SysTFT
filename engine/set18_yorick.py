"""Source-gated native Yorick principal; shared integration owns registration (161.69)."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from math import isfinite

from engine.effects import consume_native_cast
from engine.hexgrid import distance
from engine.native_fourth import COMBAT_LEVEL_MAX, level_value
from engine.schema import STAR_LEVELS
from engine.stats import BASE_ABILITY_POWER
from engine.unit import StatusEffect

ABILITY = 'ability_DA_18_Yorick'
NAMESPACE = 'YorickNative'
_FIELDS = frozenset(('Version', 'Damage', 'Heal', 'OrdinaryDamage', 'GhoulHealthBase',
    'GhoulHealthMaxFraction', 'ChildDataID', 'CastPhaseDuration', 'StrikePhaseOffset',
    'HealPhaseOffset', 'UnlockPhaseOffset', 'SpawnCeremonyDuration', 'SpawnActionLocked',
    'SpawnInvulnerable', 'DamageSourceTag', 'DamageTypeTag', 'DamageTags', 'CritConditionTag',
    'TauntPolicy', 'TauntForcedDuration', 'NestingDollsAugmentIDs',
    'NestingDollsMinimumLevelExclusive', 'SpiritsPerFight', 'EngineAbilityPowerScale',
    'NativeInitialAbilityPower', 'HealthMultAbsentTrait', 'ModelQualifications'))


def _require(condition, message):
    if not condition:
        raise ValueError('Yorick native: ' + message)


def _number(value, *, positive=False):
    try:
        valid = type(value) in (int, float) and isfinite(value)
    except OverflowError:
        valid = False
    _require(valid and value >= 0 and (not positive or value > 0), 'finite nonnegative value required')
    return float(value)


def validate_yorick_parameters(params, star_level):
    """Present native data validates before resource payment; absent data is legacy."""
    _require(isinstance(params, Mapping), 'parameter mapping required')
    if NAMESPACE not in params:
        _require(params.get('NativeOwnedCastLock') is not True,
                 'native cast ownership requires actual source namespace')
        return None
    _require(params.get('NativeOwnedCastLock') is True, 'actual native owned cast-lock marker required')
    # Combat level 4 is reachable only for an approved fourth principal (161.80).
    _require(type(star_level) is int and 1 <= star_level <= COMBAT_LEVEL_MAX, 'supported integer level required')
    native = params[NAMESPACE]
    _require(type(native) is dict and set(native) == _FIELDS, 'complete exact native parameter keys required')
    _require(type(native['Version']) is int and native['Version'] == 1, 'native version required')
    for key in ('Damage', 'Heal', 'OrdinaryDamage', 'GhoulHealthBase'):
        values = native[key]
        _require(type(values) in (list, tuple) and len(values) == STAR_LEVELS, 'complete authored level array required')
        for value in values:
            _number(value, positive=key in ('OrdinaryDamage', 'GhoulHealthBase'))
    for key in ('CastPhaseDuration', 'SpawnCeremonyDuration', 'EngineAbilityPowerScale',
                'NativeInitialAbilityPower', 'HealthMultAbsentTrait'):
        _number(native[key], positive=True)
    for key in ('StrikePhaseOffset', 'HealPhaseOffset', 'UnlockPhaseOffset'):
        _require(_number(native[key]) <= 1, 'phase offsets must remain within source phase')
    _require(native['HealPhaseOffset'] <= native['UnlockPhaseOffset']
             and native['StrikePhaseOffset'] <= native['UnlockPhaseOffset'], 'unlock precedes actual payload')
    _number(native['GhoulHealthMaxFraction'])
    _require(native['EngineAbilityPowerScale'] == BASE_ABILITY_POWER, 'engine AP bridge differs')
    _require(type(native['SpawnActionLocked']) is bool and native['SpawnActionLocked']
             and type(native['SpawnInvulnerable']) is bool and not native['SpawnInvulnerable'],
             'source ceremony action lock/targetability policy differs')
    _require(native['DamageSourceTag'] == 'Damage.Source.Unit'
             and native['DamageTypeTag'] == 'Damage.Type.Physical'
             and native['DamageTags'] == ['Damage.Specifiers.AppliesOnSpell']
             and native['CritConditionTag'] == 'Damage.CritCondition.RollIfCanSpellCrit', 'source strike packet policy differs')
    _require(native['ChildDataID'] == 'DA_18_Yorick_Spirit'
             and native['TauntPolicy'] == 'OnePassEnemyOwnHexAttackRange'
             and _number(native['TauntForcedDuration']) == 0, 'source child/one-pass taunt policy differs')
    _require(type(native['NestingDollsAugmentIDs']) is list and native['NestingDollsAugmentIDs']
             and all(type(key) is str and key for key in native['NestingDollsAugmentIDs'])
             and len(set(native['NestingDollsAugmentIDs'])) == len(native['NestingDollsAugmentIDs']), 'actual NestingDolls bindings required')
    _require(type(native['NestingDollsMinimumLevelExclusive']) is int
             and native['NestingDollsMinimumLevelExclusive'] >= 0
             and type(native['SpiritsPerFight']) is int and native['SpiritsPerFight'] == 1,
             'one-death child principal policy required')
    _require(type(native['ModelQualifications']) is dict
             and set(native['ModelQualifications']) == {'HealPhaseOffset', 'Geometry', 'Death', 'SourceDomain'}
             and all(type(v) is str and v for v in native['ModelQualifications'].values()),
             'explicit model qualifications required')
    return native


def _identity(sim, unit, generation=None):
    return (sim.by_uid.get(unit.uid) is unit and unit.team in (0, 1)
            and any(member is unit for member in sim.teams[unit.team])
            and any(member is unit for member in sim.units)
            and (generation is None or unit._combat_generation == generation))


def _present(sim, unit, generation=None, death_serial=None):
    return (_identity(sim, unit, generation) and unit.alive and unit.current_hp > 0
            and unit.position in sim.board
            and (death_serial is None or sim._death_serials.get(unit.uid, 0) == death_serial))


def _enemy(sim, source, target):
    return (target is not None and target.team == 1 - source.team
            and _present(sim, target) and not target.is_untargetable)


def _remove_status(unit, status):
    if any(current is status for current in unit.status_effects):
        unit.status_effects = [current for current in unit.status_effects if current is not status]
        unit._invalidate()


@dataclass
class _Cast:
    source: object
    generation: int
    death_serial: int
    native: dict
    star_level: int
    status: StatusEffect
    cancelled: bool = False
    heal_claimed: bool = False
    strike_claimed: bool = False
    unlocked: bool = False


class Runtime:
    def __init__(self, sim):
        self.sim = sim
        self.casts = []
        self.death_claims = set()
        self.child_locks = []

    def admit_cast(self, source):
        ability = source.champion.ability
        native = validate_yorick_parameters(ability.params, source.combat_level) if ability else None
        if native is None:
            return True
        if not _present(self.sim, source) or source.is_stunned:
            return False
        from engine.combat_children import CombatChildCatalog
        catalog = getattr(self.sim.data, 'combat_children', None)
        _require(isinstance(catalog, CombatChildCatalog)
                 and native['ChildDataID'] in catalog.profiles, 'native physical child catalog required')
        _require(tuple(source.champion.stats.attack_damage) == tuple(native['OrdinaryDamage']),
                 'actual authored ordinary normalization differs')
        _number(source.derived_stats().ability_power / native['EngineAbilityPowerScale'])
        self._summoner_health(source, native)
        return not any(job.source is source and job.generation == source._combat_generation
                       and not job.cancelled and not job.unlocked for job in self.casts)

    def _valid_cast(self, job):
        return (not job.cancelled and _present(self.sim, job.source, job.generation, job.death_serial))

    def _cancel_cast(self, job):
        job.cancelled = True
        _remove_status(job.source, job.status)

    def _unlock(self, job):
        if job.unlocked:
            return
        job.unlocked = True
        _remove_status(job.source, job.status)

    def _summoner_health(self, unit, native):
        state = self.sim.trait_states[unit.team]
        breakpoint = state.active.get('DA_18_Summoner')
        if breakpoint is None:
            return _number(native['HealthMultAbsentTrait'], positive=True)
        data = breakpoint.params.get('NativeChildSummoner')
        _require(type(data) is dict and {'Version', 'YorickHealthMult'} <= set(data)
                 and set(data) <= {'Version', 'YorickHealthMult', 'DamageMult'}
                 and type(data['Version']) is int and data['Version'] == 1,
                 'actual native Summoner health source required')
        if 'DamageMult' in data:
            _number(data['DamageMult'], positive=True)
        return _number(data['YorickHealthMult'], positive=True)

    def on_death(self, unit, *, retain_parent_slot=False):
        """Actual original dead parent owns one atomic child attempt per fight."""
        from engine import combat_children

        ability = unit.champion.ability
        native = (validate_yorick_parameters(ability.params, unit.combat_level)
                  if ability is not None and NAMESPACE in ability.params else None)
        if native is not None:
            _require(type(retain_parent_slot) is bool, 'actual parent slot-retention decision required')
        for job in self.casts:
            if job.source is unit and job.generation == unit._combat_generation:
                self._cancel_cast(job)
        for child, _, _, status in self.child_locks:
            if child is unit:
                _remove_status(child, status)
        if native is None:
            return None
        sim = self.sim
        if (not _identity(sim, unit) or unit.alive or unit.current_hp != 0
                or unit.position not in sim.board
                or unit.champion is not sim.data.champions.get('DA_18_Yorick')):
            return None
        serial = sim._death_serials.get(unit.uid, 0)
        if type(serial) is not int or serial <= 0:
            return None
        key = (unit, unit._combat_generation)
        if key in self.death_claims:
            return None
        # Parent magnitudes use its combat level; the child keeps the owned star (P-child, 161.80).
        base = level_value(sim, unit, NAMESPACE, 'GhoulHealthBase', native['GhoulHealthBase'], unit.combat_level)
        health = _number((base
                          + native['GhoulHealthMaxFraction'] * unit.derived_stats().max_health)
                         * self._summoner_health(unit, native), positive=True)
        plan = combat_children.plan_spawn(sim, unit, data_id=native['ChildDataID'],
            health=health, star_level=unit.star_level, ordinal=0, parent_death_serial=serial,
            reserved_hexes=(unit.position,) if retain_parent_slot else ())
        _require(plan is not None, 'native physical child catalog required')
        self.death_claims.add(key)  # before callbacks, including a failed/full placement
        pending = []

        def before_admit(child):
            status = StatusEffect('yorick_native_ceremony', remaining=None,
                                  action_lock=native['SpawnActionLocked'], provider_uid=unit.uid)
            child.add_status(status)
            pending.append((child, child._combat_generation, status))

        def on_admitted(child):
            _require(len(pending) == 1 and pending[0][0] is child,
                     'actual atomic child initializer required')
            _, generation, status = pending[0]
            identity = combat_children.identity_for(sim, child)
            _require(identity is not None, 'actual published physical child identity required')
            self.child_locks.append((child, generation, identity, status))
            if not _present(sim, child, generation):
                _remove_status(child, status)
                return
            death = sim._death_serials.get(child.uid, 0)

            def unlock_child():
                if (combat_children.identity_for(sim, child) is identity
                        and _present(sim, child, generation, death)):
                    _remove_status(child, status)

            sim.schedule_effect(native['SpawnCeremonyDuration'], unlock_child)
            # Source one-pass enemy-own-range assignment. No forced target status,
            # reset timer or repeated retarget; Hex reach is the declared model.
            for enemy in sorted(sim.teams[1 - child.team], key=lambda actor: actor.uid):
                if (_present(sim, child, generation, death) and _enemy(sim, child, enemy)
                        and distance(enemy.position, child.position) <= enemy.derived_stats().attack_range
                        and enemy.target_uid != child.uid):
                    enemy.target_uid = child.uid

        return combat_children.admit_spawn(sim, plan, before_admit=before_admit,
                                           on_admitted=on_admitted)

    def cast(self, ctx):
        native = validate_yorick_parameters(ctx.params, ctx.star_level)
        if native is None:
            return False
        source, sim = ctx.source, self.sim
        _require(ctx.sim is sim, 'actual simulation context required')
        _require(tuple(source.champion.stats.attack_damage) == tuple(native['OrdinaryDamage']),
                 'actual authored ordinary normalization differs')
        if not self.admit_cast(source):
            return False
        # Precompute/validate current values before consuming a real paid-cast witness.
        _number(source.derived_stats().ability_power / native['EngineAbilityPowerScale'])
        if not consume_native_cast(ctx):
            return False
        duration = native['CastPhaseDuration'] * native['UnlockPhaseOffset']
        lock = StatusEffect('yorick_native_cast', remaining=duration, action_lock=True,
                            mana_lock=True, provider_uid=source.uid)
        job = _Cast(source, source._combat_generation, sim._death_serials.get(source.uid, 0),
                    native, ctx.star_level, lock)
        self.casts.append(job)
        source.add_status(lock)

        def heal():
            if job.heal_claimed or not self._valid_cast(job):
                return
            job.heal_claimed = True  # before any reentrant heal observer
            stats = source.derived_stats()
            level = level_value(sim, source, NAMESPACE, 'Heal', native['Heal'], job.star_level)
            amount = _number(level
                             * stats.ability_power / native['EngineAbilityPowerScale']
                             * native['NativeInitialAbilityPower'])
            sim.heal(source, amount, source_label='yorick_native_heal')

        def strike():
            if job.strike_claimed or not self._valid_cast(job):
                return
            job.strike_claimed = True
            target = sim.by_uid.get(source.target_uid)
            if not _enemy(sim, source, target):
                choices = [u for u in sim.enemies_of(source) if _enemy(sim, source, u)]
                target = min(choices, key=lambda u: (distance(source.position, u.position), u.uid), default=None)
            if target is None:
                return
            from engine.combat import DamageType
            stats = source.derived_stats()
            level = level_value(sim, source, NAMESPACE, 'Damage', native['Damage'], job.star_level)
            amount = _number(level
                             * stats.ability_power / native['EngineAbilityPowerScale']
                             * native['NativeInitialAbilityPower'])
            sim.deal_damage(source, target, amount, DamageType.PHYSICAL,
                            source_label='yorick_native_strike', trigger_effects=True,
                            can_crit=True, damage_source_tag=native['DamageSourceTag'])

        def unlock():
            self._unlock(job)
        # Zero-delay healing is part of the paid cast, rather than a future tick.
        if native['HealPhaseOffset'] == 0:
            heal()
        else:
            sim.schedule_effect(native['CastPhaseDuration'] * native['HealPhaseOffset'], heal)
        sim.schedule_effect(native['CastPhaseDuration'] * native['StrikePhaseOffset'], strike)
        sim.schedule_effect(duration, unlock)
        return True


def runtime(sim):
    value = getattr(sim, '_yorick_runtime', None)
    if not isinstance(value, Runtime) or value.sim is not sim:
        value = Runtime(sim)
        sim._yorick_runtime = value
    return value


def cast(ctx):
    return runtime(ctx.sim).cast(ctx)


def admit_yorick(sim, source):
    ability = source.champion.ability
    if ability is None or NAMESPACE not in ability.params:
        return True
    return runtime(sim).admit_cast(source)
