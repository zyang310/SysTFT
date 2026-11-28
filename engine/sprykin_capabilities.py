"""Pure validated native profiles and immutable Rider plans (161.68).

No statuses, timers, records, board positions or ownership are mutated here.
The controller is the sole owner of applying and removing plan contributions.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from engine.hexgrid import distance
from engine.traits import unit_traits

TRAIT = 'DA_18_Sprykin'
AUGMENT = 'DA_18_SprykinAugment'
EMBLEM = 'DA_18_EmblemSprykin'


def _require(condition, message):
    if not condition:
        raise ValueError('Sprykin capability: ' + message)


def _number(value, *, positive=False):
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and (value > 0 if positive else value >= 0)
    except OverflowError:
        valid = False
    _require(valid, 'finite nonnegative magnitude required')
    return float(value)


def _count(value, *, positive=True):
    _require(type(value) is int, 'integer count required')
    _number(value, positive=positive)
    return value


def _freeze(value):
    if isinstance(value, Mapping):
        return MappingProxyType({k: _freeze(v) for k, v in value.items()})
    if isinstance(value, (tuple, list)):
        return tuple(_freeze(v) for v in value)
    return value


def _version(value):
    _require(isinstance(value, Mapping) and type(value.get('Version')) is int and value['Version'] == 1,
             'complete supported version required')


def _text(value):
    _require(isinstance(value, str) and bool(value.strip()), 'nonempty native identity required')


def _table(value):
    _require(isinstance(value, (tuple, list)) and bool(value), 'complete level table required')
    for entry in value:
        _number(entry, positive=True)


def _profile(value):
    keys = {'DataID', 'DataAssetName', 'Armor', 'MagicResist', 'Health', 'AttackSpeed', 'ManaMax', 'ManaPerAttack',
            'AttackRange', 'CritChance', 'CritDamage', 'AutoAttackDamageByLevel', 'HealthLevelFactors',
            'StageHealthEnabled', 'StageHealthFactors', 'ProjectileMoveSpeed', 'NativeDefaultBoardSlotSize',
            'DamageSourceTag', 'DamageTags', 'CritCondition', 'InitialMana', 'ModelOutgoingMultiplier',
            'ModelDamageAmp', 'ModelOmnivamp', 'Spell'}
    _require(isinstance(value, Mapping) and set(value) == keys, 'complete own-body profile required')
    for key in ['DataID', 'DataAssetName']:
        _text(value[key])
    for key in ['Armor', 'MagicResist', 'InitialMana', 'ModelDamageAmp', 'ModelOmnivamp']:
        _number(value[key])
    for key in ['Health', 'AttackSpeed', 'ManaMax', 'ManaPerAttack', 'AttackRange', 'CritDamage',
                'NativeDefaultBoardSlotSize', 'ModelOutgoingMultiplier']:
        _number(value[key], positive=True)
    _require(_number(value['CritChance']) <= 1 and value['InitialMana'] <= value['ManaMax'],
             'crit/mana interval differs')
    _table(value['AutoAttackDamageByLevel'])
    _table(value['HealthLevelFactors'])
    _require(len(value['AutoAttackDamageByLevel']) == len(value['HealthLevelFactors']), 'level tables disagree')
    _require(type(value['StageHealthEnabled']) is bool, 'stage effect flag must be boolean')
    rows = value['StageHealthFactors']
    _require(isinstance(rows, (list, tuple)) and bool(rows), 'stage curve missing')
    previous = None
    for pair in rows:
        _require(isinstance(pair, (tuple, list)) and len(pair) == 2, 'stage pair malformed')
        stage, factor = (_number(v, positive=True) for v in pair)
        _require(previous is None or stage > previous, 'stage times must increase')
        previous = stage
        _require(factor > 0, 'stage factor must be positive')
    if value['ProjectileMoveSpeed'] is not None:
        _number(value['ProjectileMoveSpeed'], positive=True)
    _require(value['DamageSourceTag'] == 'Damage.Source.Unit'
             and tuple(value['DamageTags']) == ('Damage.Specifiers.AppliesOnAttack', 'Damage.Specifiers.CanBeDodged')
             and value['CritCondition'] == 'Damage.CritCondition.PassInCritResult', 'own attack policy differs')
    spell = value['Spell']
    spell_keys = {'Kind', 'MagnitudeByLevel', 'CastDuration', 'EffectDelay', 'EffectEvent', 'HealApplicationsPerEvent',
                  'TeamMinTraitLevel', 'TeamScope', 'BuffDuration', 'HealSourceTag', 'DurationPolicy'}
    _require(isinstance(spell, Mapping) and set(spell) == spell_keys, 'complete spell profile required')
    _table(spell['MagnitudeByLevel'])
    _require(len(spell['MagnitudeByLevel']) == len(value['AutoAttackDamageByLevel']), 'spell levels differ')
    _number(spell['CastDuration'], positive=True)
    _number(spell['EffectDelay'])
    _require(spell['EffectDelay'] <= spell['CastDuration'], 'spell event follows cast completion')
    _count(spell['TeamMinTraitLevel'])
    _require(spell['TeamScope'] in ('AllAllies', 'SprykinAllies') and spell['HealSourceTag'] == 'Heal.Source.Unit',
             'spell recipient/heal policy differs')
    if spell['Kind'] == 'Heal':
        _require(spell['BuffDuration'] is None and spell['EffectEvent'] == 'StartChannel'
                 and type(spell['HealApplicationsPerEvent']) is int and spell['HealApplicationsPerEvent'] == 1
                 and spell['DurationPolicy'] == 'EGameplayEffectDurationType::Instant', 'single Instant heal policy differs')
    else:
        _require(spell['Kind'] == 'Buff' and spell['EffectEvent'] == 'Cast'
                 and spell['HealApplicationsPerEvent'] is None
                 and spell['DurationPolicy'] == 'EGameplayEffectDurationType::HasDuration', 'ranged buff policy differs')
        _number(spell['BuffDuration'], positive=True)


def _validate_sprykin_capability(params, *, augment=False):
    """Absent namespace is inert; every malformed present namespace raises."""
    _require(isinstance(params, Mapping), 'parameter mapping required')
    key = 'SprykinAugmentNative' if augment else 'SprykinNative'
    if key not in params:
        return None
    n = params[key]
    _version(n)
    common = {'Version', 'TraitID', 'RequiresPositiveTraitLevel', 'MeleeRangeThreshold', 'TeamwideRatioByLevel',
              'ForwardedDebuffTags', 'TransformPersistedAttributes', 'RiderDeathPolicy', 'RiderHealthFactorByLevel',
              'RiderTag', 'OtherRiderTag', 'RiderAttackSpeedFactorByLevel', 'Forms'}
    expected = common | ({'Effectiveness', 'SpellScalingAlreadyIncluded', 'BenchGrant'} if augment
                         else {'ArchivedAttackSpeedCurve', 'NativeTraitLevel'})
    _require(set(n) == expected, 'complete mode namespace required')
    _require(n['TraitID'] == TRAIT and n['RequiresPositiveTraitLevel'] is True
             and n['RiderDeathPolicy'] == 'ExecuteCompanion', 'mode activation/lifetime differs')
    tags = ('Set18.Trait.SprykinRiderAugment', 'Set18.Trait.SprykinRider') if augment else ('Set18.Trait.SprykinRider', 'Set18.Trait.SprykinRiderAugment')
    _require((n['RiderTag'], n['OtherRiderTag']) == tags, 'Rider mode tags differ')
    _number(n['MeleeRangeThreshold'], positive=True)
    for key in ['RiderHealthFactorByLevel', 'RiderAttackSpeedFactorByLevel']:
        _table(n[key])
    length = len(n['RiderHealthFactorByLevel'])
    _require(len(n['RiderAttackSpeedFactorByLevel']) == length, 'Rider level tables disagree')
    ratios = n['TeamwideRatioByLevel']
    _require(isinstance(ratios, (list, tuple)) and len(ratios) == length
             and all(_number(v) <= 1 for v in ratios), 'team ratios differ')
    _require(tuple(n['ForwardedDebuffTags']) == ('Debuff.Chill', 'Debuff.Stun', 'Debuff.ManaReave')
             and tuple(n['TransformPersistedAttributes']) == ('Level', 'Mana'), 'forwarding/persisted state differs')
    _require(isinstance(n['Forms'], Mapping) and set(n['Forms']) == {'Melee', 'Ranged'}, 'both actual forms required')
    for profile in n['Forms'].values():
        _profile(profile)
        _require(len(profile['AutoAttackDamageByLevel']) == length, 'form and Rider level tables disagree')
    _require(n['Forms']['Melee']['DataID'] != n['Forms']['Ranged']['DataID'], 'forms require distinct identities')
    if augment:
        _require(_number(n['Effectiveness']) <= 1 and n['SpellScalingAlreadyIncluded'] is True,
                 'augment effectiveness policy differs')
        grant = n['BenchGrant']
        _require(isinstance(grant, Mapping) and bool(grant.get('DataIDs')), 'complete bench grant required')
        for identity in grant['DataIDs']:
            _text(identity)
        _count(grant['CopiesAvailable'])
    else:
        _count(n['NativeTraitLevel'])
        _require(n['NativeTraitLevel'] <= length, 'unsupported native trait level')
        _table(n['ArchivedAttackSpeedCurve'])
        _require(len(n['ArchivedAttackSpeedCurve']) == length, 'archived source table differs')
    return _freeze(n)


def _validate_emblem_capability(params):
    _require(isinstance(params, Mapping), 'item parameter mapping required')
    if 'SprykinEmblemNative' not in params:
        return None
    n = params['SprykinEmblemNative']
    _version(n)
    _require(set(n) == {'Version', 'TraitID', 'ReviewedExistingBaseStats', 'RiderExtraArmor', 'RiderExtraMR',
                        'RiderExtraASFactor', 'RiderConditionAny', 'Aggregation', 'ApplyBaseStatsAgain'},
             'complete emblem namespace required')
    _require(n['TraitID'] == TRAIT and n['Aggregation'] == 'MultiplyAdditiveChannel1'
             and n['ApplyBaseStatsAgain'] is False
             and tuple(n['RiderConditionAny']) == ('Set18.Trait.SprykinRider', 'Set18.Trait.SprykinRiderAugment'),
             'emblem conditional/base policy differs')
    for key in ['RiderExtraArmor', 'RiderExtraMR']:
        _number(n[key])
    _require(_number(n['RiderExtraASFactor'], positive=True) >= 1, 'emblem AS factor differs')
    _require(isinstance(n['ReviewedExistingBaseStats'], Mapping)
             and set(n['ReviewedExistingBaseStats']) == {'armor', 'magic_resist', 'attack_speed_pct'}, 'base stats witness missing')
    for value in n['ReviewedExistingBaseStats'].values():
        _number(value)
    return _freeze(n)


def validate_sprykin_capability(params, *, augment=False):
    try:
        _require(type(augment) is bool, 'mode selector must be boolean')
        return _validate_sprykin_capability(params, augment=augment)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        raise ValueError('Sprykin capability: native mode rejected') from error


def validate_emblem_capability(params):
    try:
        return _validate_emblem_capability(params)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        raise ValueError('Sprykin capability: native emblem rejected') from error


@dataclass(frozen=True)
class RiderStatPlan:
    health_factor: float
    attack_speed_factor: float


def _rider_stat_plan(native, level, *, augment=False):
    _count(level)
    _require(level <= len(native['RiderHealthFactorByLevel']), 'Rider level unsupported')
    factor = native['Effectiveness'] if augment else 1.0
    return RiderStatPlan(1 + factor * (native['RiderHealthFactorByLevel'][level-1] - 1),
                         1 + factor * (native['RiderAttackSpeedFactorByLevel'][level-1] - 1))


@dataclass(frozen=True)
class EmblemStatPlan:
    armor: float = 0.0
    magic_resist: float = 0.0
    attack_speed_pct: float = 0.0


def _emblem_stat_plan(items, *, is_rider):
    _require(type(is_rider) is bool, 'Rider policy must be boolean')
    armor = mr = speed = 0.0
    for item in items:
        n = validate_emblem_capability(item.params)
        if n is None:
            continue
        _require(item.id == EMBLEM, 'emblem capability attached to foreign item')
        _require(all(item.stats.get(k) == v for k, v in n['ReviewedExistingBaseStats'].items()), 'existing base stats differ')
        if is_rider:
            armor += n['RiderExtraArmor']
            mr += n['RiderExtraMR']
            speed += n['RiderExtraASFactor'] - 1
    return EmblemStatPlan(armor, mr, speed)


def rider_stat_plan(native, level, *, augment=False):
    try:
        key = 'SprykinAugmentNative' if augment else 'SprykinNative'
        validated = validate_sprykin_capability({key: native}, augment=augment)
        return _rider_stat_plan(validated, level, augment=augment)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError) as error:
        raise ValueError('Sprykin capability: Rider stat plan rejected') from error


def emblem_stat_plan(items, *, is_rider):
    try:
        return _emblem_stat_plan(items, is_rider=is_rider)
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError) as error:
        raise ValueError('Sprykin capability: emblem stat plan rejected') from error


@dataclass(frozen=True)
class SprykinContext:
    stage: int
    ordinary_rider_uid: int | None = None
    augment_rider_uid: int | None = None
    augment_owned: bool = False


@dataclass(frozen=True)
class SprykinPlan:
    side: int
    mode: str
    rider: object
    generation: int
    death_serial: int
    level: int
    stage: int
    native: Mapping
    health_factor: float
    attack_speed_factor: float
    emblem_armor: float
    emblem_mr: float
    emblem_attack_speed: float


def _contexts(sim, contexts):
    if contexts is None:
        contexts = getattr(sim, '_sprykin_contexts', None)
    if contexts is None:
        contexts = (SprykinContext(stage=1), SprykinContext(stage=1))
    _require(isinstance(contexts, (tuple, list)) and len(contexts) == 2, 'both actual side contexts required')
    for context in contexts:
        _require(type(context) is SprykinContext, 'typed own context required')
        _count(context.stage)
        _require(type(context.augment_owned) is bool, 'augment ownership must be boolean')
        for uid in [context.ordinary_rider_uid, context.augment_rider_uid]:
            if uid is not None:
                _count(uid, positive=False)
        _require(context.ordinary_rider_uid is None or context.ordinary_rider_uid != context.augment_rider_uid,
                 'ordinary/augment cannot share explicit Rider')
    return tuple(contexts)


def _eligible(sim, unit, side):
    return (unit is not None and sim.by_uid.get(unit.uid) is unit and unit.team == side
            and any(candidate is unit for candidate in sim.teams[side])
            and any(candidate is unit for candidate in sim.units)
            and unit.alive and unit.current_hp > 0 and unit.position in sim.board and TRAIT in unit_traits(unit))


def _current(sim, side, context):
    breakpoint = sim.trait_states[side].active.get(TRAIT)
    if breakpoint is None:
        return None, None
    ordinary = validate_sprykin_capability(breakpoint.params)
    augment = None
    if ordinary is not None and context.augment_owned:
        definition = sim.data.augments.get(AUGMENT)
        _require(definition is not None, 'owned augment definition absent')
        augment = validate_sprykin_capability(definition.params, augment=True)
        _require(augment is not None, 'owned native augment capability absent')
    return ordinary, augment


def prepare_sprykin_plans(sim, contexts=None):
    """Validate both source plans completely before any controller mutation."""
    if not any('SprykinNative' in bp.params for state in sim.trait_states
               for key, bp in state.active.items() if key == TRAIT):
        return ((), ())
    contexts = _contexts(sim, contexts)
    result = []
    for side, context in enumerate(contexts):
        ordinary, augment = _current(sim, side, context)
        if ordinary is None:
            result.append(())
            continue
        rider_tags = {ordinary['RiderTag'], ordinary['OtherRiderTag']}
        def available(unit, side=side, rider_tags=rider_tags):
            return (_eligible(sim, unit, side)
                    and not any(status.source in rider_tags for status in unit.status_effects))
        candidates = sorted((u for u in sim.teams[side] if available(u)), key=lambda u: u.uid)
        explicit = {'ordinary': context.ordinary_rider_uid, 'augment': context.augment_rider_uid}
        if augment is None:
            _require(explicit['augment'] is None, 'augment Rider supplied without owned active augment')
        selected = {}
        for mode, native in [('ordinary', ordinary), ('augment', augment)]:
            if native is None or explicit[mode] is None:
                continue
            rider = sim.by_uid.get(explicit[mode])
            _require(available(rider), 'explicit Rider must be an admitted unbound living board Sprykin')
            selected[mode] = rider
        anchor = candidates[0].position if candidates else None
        plans = []
        for mode, native in [('ordinary', ordinary), ('augment', augment)]:
            if native is None:
                continue
            rider = selected.get(mode)
            if rider is None:
                available = [u for u in candidates if u not in selected.values()]
                rider = min(available, key=lambda u: (distance(anchor, u.position), u.uid), default=None)
                if rider is None:
                    continue
                selected[mode] = rider
            level = ordinary['NativeTraitLevel']
            stats = rider_stat_plan(native, level, augment=mode == 'augment')
            emblem = emblem_stat_plan(rider.items, is_rider=True)
            plans.append(SprykinPlan(side, mode, rider, rider._combat_generation,
                                     sim._death_serials.get(rider.uid, 0), level, context.stage, native,
                                     stats.health_factor, stats.attack_speed_factor,
                                     emblem.armor, emblem.magic_resist, emblem.attack_speed_pct))
        result.append(tuple(plans))
    return tuple(result)


def plan_is_active(sim, plan, contexts=None):
    """Check existing ownership without reselection or status application."""
    _require(type(plan) is SprykinPlan, 'typed existing plan required')
    _require(type(plan.side) is int and plan.side in (0, 1) and plan.mode in ('ordinary', 'augment'),
             'existing plan side/mode invalid')
    context = _contexts(sim, contexts)[plan.side]
    rider = plan.rider
    if (not _eligible(sim, rider, plan.side) or rider._combat_generation != plan.generation
            or sim._death_serials.get(rider.uid, 0) != plan.death_serial or context.stage != plan.stage):
        return False
    ordinary, augment = _current(sim, plan.side, context)
    current = ordinary if plan.mode == 'ordinary' else augment
    if current is None or ordinary['NativeTraitLevel'] != plan.level or current != plan.native:
        return False
    choice = context.ordinary_rider_uid if plan.mode == 'ordinary' else context.augment_rider_uid
    return choice is None or choice == rider.uid
