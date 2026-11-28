"""Pure native artifact stat layer over an explicitly qualified legacy baseline.

L5 orders existing legacy providers before this layer; native modifier channel,
operation, qualification and float32 order remain intact inside the layer. Native
movement divided by its source baseline projects into existing hex cadence; it
is not a native movement-clock or all-provider ordering conformance claim.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import replace

from engine import native_artifacts as artifacts
from engine.native_stats import (
    NATIVE_ATTACK_SPEED_FLOOR,
    NativeStatModifier,
    reduce_modifiers,
)
from engine.stats import BASE_ABILITY_POWER, DerivedStats

UnknownArtifactContext = artifacts.UnknownArtifactContext

_DIRECT_FIELDS = {
    'HealthMax':'max_health', 'HealthMin':'health_min', 'Armor':'armor',
    'MagicResist':'magic_resist', 'AttackSpeed':'attack_speed', 'AttackRange':'attack_range',
    'ManaMax':'max_mana', 'ManaPerSecond':'mana_regen', 'CritChance':'crit_chance',
    'CritDamage':'crit_damage', 'Omnivamp':'omnivamp', 'BlockAmount':'flat_damage_block',
    'IncomingShieldMultiplier':'incoming_shield_multiplier', 'OutgoingShieldMultiplier':'outgoing_shield_multiplier',
}
_SUPPORTED = frozenset((*_DIRECT_FIELDS,'AttackDamage','AbilityPower','MovementSpeed',
                        'OutgoingDamageMultiplier','IncomingDamageMultiplier'))
_POSITIVE = frozenset(('HealthMax','ManaMax'))

_FIELD_OWNERS = {name:'TFTDamageAttributes' for name in _SUPPORTED}
_FIELD_OWNERS.update(MovementSpeed='TFTCharacterAttributes',AttackRange='TFTCombatAttributes',
                     ManaMax='TFTSpellAttributes',ManaPerSecond='TFTSpellAttributes')


def _number(value,label,*,positive=False):
    try:
        valid = type(value) in (int,float) and math.isfinite(value)
    except OverflowError:
        valid = False
    if not valid or (positive and value <= 0):
        raise UnknownArtifactContext('native artifact stat input is unavailable/unrepresentable: '+label)
    return float(value)


def _context(context):
    if context is None:
        return artifacts.NativeArtifactSourceContext()
    if type(context) is not artifacts.NativeArtifactSourceContext:
        raise ValueError('native artifact stat adapter requires typed source context or unknown')
    return context


def _inputs(unit):
    profiles = []
    for item in unit.items:
        profile = getattr(item,'native_artifact',None)
        if profile is None:
            continue
        if type(profile) is not artifacts.NativeArtifactProfile or item.id != profile.id:
            raise ValueError('native artifact stat adapter requires exactly bound typed profiles')
        profiles.append(profile)
    active = []
    for status in getattr(unit,'status_effects',()):
        modifiers = getattr(status,'native_modifiers',())
        if type(modifiers) is not tuple:
            raise ValueError('native artifact status modifiers must be an ordered tuple')
        qualified_modifiers = []
        for modifier in modifiers:
            if type(modifier) not in (NativeStatModifier,artifacts.EvaluatedNativeModifier,
                    getattr(artifacts,'NativeArtifactLiveModifier',None)):
                raise ValueError('native artifact status modifier must be typed')
            qualified = getattr(modifier,'qualified',True)
            if type(qualified) is not bool:
                raise ValueError('native artifact modifier qualification must be boolean')
            if qualified:
                qualified_modifiers.append(modifier)
        if not qualified_modifiers:
            continue
        remaining = getattr(status,'remaining',None)
        if remaining is not None and _number(remaining,'status remaining') <= 0:
            continue
        active.extend(qualified_modifiers)
    if any(profile.runtime_family == 'adjacency_conditional_stats' for profile in profiles):
        from engine.native_hull import modifiers_for_unit

        active.extend(modifiers_for_unit(unit))
    return tuple(profiles),tuple(active)


def _normalizer(unit):
    profile = getattr(unit.champion,'native_level_profile',None)
    if profile is not None:
        from engine.native_levels import native_level
        level = native_level(unit)
        ordinary = profile.attack_damage(level)
        identity = _number(profile.normalized_fresh_ad,'native AD identity',positive=True)
        return _number(ordinary,'native ordinary AD coefficient',positive=True)/identity,level
    # Explicit legacy representation model: neutral normalized AD is ordinary/base.
    ordinary = unit.champion.stats.attack_damage_at(unit.star_level)
    return _number(ordinary,'legacy ordinary AD coefficient',positive=True),unit.star_level


def _default_sources(unit,profiles):
    values = (getattr(unit,'native_artifact_defaults',None),*(p.constructor_defaults for p in profiles))
    if any(v is not None and not isinstance(v,Mapping) for v in values):
        raise ValueError('native artifact defaults must be source mappings or unknown')
    return values


def _default(sources,category,name,*,positive=False):
    values = []
    for source in sources:
        if source is None:
            continue
        group = source.get(category)
        if isinstance(group,Mapping) and name in group:
            values.append(_number(group[name],category+'.'+name,positive=positive))
    if not values or any(v != values[0] for v in values):
        raise UnknownArtifactContext('native artifact source default unavailable/conflicting: '+category+'.'+name)
    return values[0]


def _group(modifiers):
    groups = {}
    for modifier in modifiers:
        if modifier.attribute not in _SUPPORTED:
            raise UnknownArtifactContext('native artifact stat projection unsupported: '+str(modifier.attribute))
        if getattr(modifier,'attribute_owner',None) != _FIELD_OWNERS[modifier.attribute]:
            raise UnknownArtifactContext('native artifact holder attribute owner unavailable/unsupported: '+modifier.attribute)
        groups.setdefault(modifier.attribute,[]).append(modifier)
    return groups


def _attributes(legacy,ordinary,maximum,health,movement_scale):
    values = {name:_number(getattr(legacy,field),name) for name,field in _DIRECT_FIELDS.items()}
    values.update(HealthMax=maximum,Health=health,
        AbilityPower=_number(legacy.ability_power,'AbilityPower')/BASE_ABILITY_POWER,
        OutgoingDamageMultiplier=1+_number(legacy.damage_amp,'OutgoingDamageMultiplier'),
        IncomingDamageMultiplier=_number(legacy.incoming_damage_multiplier,'IncomingDamageMultiplier')
            if legacy.incoming_damage_multiplier is not None else 1-_number(legacy.durability,'Durability'))
    if ordinary is not None:
        values['AttackDamage'] = _number(legacy.attack_damage,'AttackDamage')/ordinary
    if movement_scale is not None:
        values['MovementSpeed'] = movement_scale*_number(legacy.movement_speed_multiplier,'MovementSpeed')
    return {owner+'.'+name:value for owner in ('Source','Target') for name,value in values.items()}


def current_unit_attributes(unit,derived_stats,*,required=()):
    """Pure live native captures, with unavailable optional attributes omitted.

    ``required`` lets a concrete authored capture refuse an unavailable AD or
    movement projection, while unrelated zero-AA recipients remain usable.
    Calculation attributes belong to their proven actor namespace, not this map.
    """
    if type(derived_stats) is not DerivedStats:
        raise ValueError('native artifact live attributes require DerivedStats')
    if type(required) not in (tuple,list,set,frozenset) or any(type(k) is not str for k in required):
        raise ValueError('native artifact required attributes must be named')
    try:
        ordinary,_ = _normalizer(unit)
    except UnknownArtifactContext:
        ordinary = None
    profiles,_ = _inputs(unit)
    try:
        movement = _default(_default_sources(unit,profiles),'character_attributes','MovementSpeed',positive=True)
    except UnknownArtifactContext:
        movement = None
    health = _number(getattr(unit,'current_hp',None),'current Health')
    shield = _number(getattr(unit,'shield_amount',None),'current Shield')
    mana = _number(getattr(unit,'current_mana',None),'current Mana')
    if min(health,shield,mana) < 0:
        raise UnknownArtifactContext('native artifact current resources are unrepresentable')
    maximum = _number(derived_stats.max_health,'HealthMax',positive=True)
    prefixed = _attributes(derived_stats,ordinary,maximum,health,movement)
    values = {key.removeprefix('Source.'):value for key,value in prefixed.items() if key.startswith('Source.')}
    values.update(Shield=shield,Mana=mana,
        ExcessCritChance=_number(derived_stats.excess_crit_chance,'ExcessCritChance'))
    unavailable = set(required)-set(values)
    if unavailable:
        raise UnknownArtifactContext('native artifact required live capture unavailable: '+','.join(sorted(unavailable)))
    return values


def item_calculation_attributes(profile,attributes,context,*,constructor_defaults=None):
    """Own physical item's source scratch attributes, never a holder-global pool.

    Ordinary captures supplied in ``attributes`` remain the qualified holder
    projection. Calculation storage is the actual item actor's own ASC namespace.
    """
    if type(profile) is not artifacts.NativeArtifactProfile or not isinstance(attributes,Mapping):
        raise ValueError('native artifact item calculation requires typed profile/captures')
    context = _context(context)
    calculations = artifacts.evaluate_calculation_contributions(profile,dict(attributes),context)
    calc_groups = {}
    for modifier in calculations:
        if getattr(modifier,'attribute_owner',None) != 'TFTCalculationAttributes':
            raise UnknownArtifactContext('native artifact calculation owner unavailable/unsupported: '+modifier.attribute)
        calc_groups.setdefault(modifier.attribute,[]).append(modifier)
    values = {}
    for attribute,modifiers in calc_groups.items():
        baseline = _default((profile.constructor_defaults,constructor_defaults),'calculation_attributes',attribute)
        value = reduce_modifiers(baseline,modifiers)
        values[attribute] = value
    return values


def _is_live(modifier):
    return type(modifier) is getattr(artifacts,'NativeArtifactLiveModifier',None)


def _live_capture(modifier):
    """The preregistered acyclic physical-item -> holder max -> floor graph."""
    magnitude = modifier.magnitude
    if magnitude.get('MagnitudeCalculationType') != 'EGameplayEffectMagnitudeCalculation::AttributeBased':
        raise UnknownArtifactContext('native artifact live dependency is unsupported')
    backing = magnitude['AttributeBasedMagnitude']['BackingAttribute']
    capture = backing['AttributeToCapture']
    name = capture['AttributeName']
    owner = artifacts.attribute_owner(capture)
    if backing['bSnapshot'] is not False or backing['AttributeSource'] != 'EGameplayEffectAttributeCaptureSource::Source':
        raise UnknownArtifactContext('native artifact live capture must be nonsnapshot self-source')
    if modifier.attribute_owner != _FIELD_OWNERS.get(modifier.attribute):
        raise UnknownArtifactContext('native artifact live output owner is unsupported')
    if owner == 'TFTItemAttributes' and modifier.attribute in ('Armor','MagicResist','HealthMax'):
        return 'item',name
    if owner == 'TFTDamageAttributes' and name == 'HealthMax' and modifier.attribute == 'HealthMin':
        return 'maximum',name
    raise UnknownArtifactContext('native artifact live dependency is unsupported/cyclic')


def _live_values(unit,active):
    required = {}
    for modifier in active:
        if _is_live(modifier):
            kind,name = _live_capture(modifier)
            if kind == 'item':
                required.setdefault(modifier.source_item_instance_uid,set()).add(name)
    if not required:
        return {}
    provider = getattr(unit,'native_artifact_item_attribute_provider',None)
    if not callable(provider):
        raise UnknownArtifactContext('native artifact current physical attribute provider unavailable')
    result = {}
    for uid,names in required.items():
        values = provider(uid)
        if not isinstance(values,Mapping) or any(name not in values for name in names):
            raise UnknownArtifactContext('native artifact current physical attribute is unobserved')
        result[uid] = {name:_number(values[name],'physical '+str(uid)+'.'+name) for name in sorted(names)}
    return result


def _pass(profiles,active,attributes,context,defaults,live_values,*,final_maximum=False):
    modifiers = []
    for profile in profiles:
        own_attributes = dict(attributes)
        calculations = item_calculation_attributes(profile,own_attributes,context,constructor_defaults=defaults[0])
        own_attributes.update(('Source.'+name,value) for name,value in calculations.items())
        modifiers.extend(artifacts.evaluate_stat_contributions(profile,own_attributes,context))
    for modifier in active:
        if not _is_live(modifier):
            modifiers.append(modifier)
            continue
        kind,name = _live_capture(modifier)
        if kind == 'maximum' and not final_maximum:
            continue
        captures = dict(attributes)
        if kind == 'item':
            captures['Source.'+name] = live_values[modifier.source_item_instance_uid][name]
        value = artifacts.evaluate_magnitude(modifier.profile,modifier.magnitude,captures,context,
            level=modifier.level,set_by_caller=modifier.set_by_caller)
        modifiers.append(artifacts.EvaluatedNativeModifier(modifier.effect_package,modifier.attribute,
            modifier.operation,modifier.channel,value,modifier.attribute_owner))
    return _group(modifiers)


def _reduce(attribute,base,modifiers):
    try:
        value = reduce_modifiers(base,modifiers)
    except (OverflowError,ValueError) as error:
        raise UnknownArtifactContext('native artifact result unrepresentable: '+attribute) from error
    value = _number(value,attribute,positive=attribute in _POSITIVE)
    # Native current setters run after generic GAS channel aggregation.
    if attribute in ('Armor','MagicResist','AttackDamage','AbilityPower'):
        return max(value,0)
    if attribute == 'AttackSpeed':
        return max(value,NATIVE_ATTACK_SPEED_FLOOR)
    return value


def apply_artifact_stats(unit,legacy_derived_stats,context,*,combat_health_known):
    """Pure two-pass layer. False explicitly declares a planning full-health projection."""
    if type(combat_health_known) is not bool:
        raise ValueError('native artifact health mode must be explicitly boolean')
    if type(legacy_derived_stats) is not DerivedStats:
        raise ValueError('native artifact stat adapter requires a DerivedStats baseline')
    profiles,active = _inputs(unit)
    if not profiles and not active:
        return legacy_derived_stats
    legacy = legacy_derived_stats
    context = _context(context)
    defaults = _default_sources(unit,profiles)
    try:
        ordinary,_ = _normalizer(unit)
    except UnknownArtifactContext:
        ordinary = None
    maximum = _number(legacy.max_health,'HealthMax',positive=True)
    health = _number(getattr(unit,'current_hp',None),'current Health') if combat_health_known else maximum
    if health < 0:
        raise UnknownArtifactContext('native artifact current health is negative')
    # Only authored movement contributions require an absolute native movement baseline.
    movement_needed = any(m.attribute == 'MovementSpeed' for m in active) or any(
        m.attribute == 'MovementSpeed' for p in profiles for m in artifacts.passive_stat_modifiers(p))
    movement_scale = _default(defaults,'character_attributes','MovementSpeed',positive=True) if movement_needed else None
    live_values = _live_values(unit,active)
    attrs = _attributes(legacy,ordinary,maximum,health,movement_scale)
    first = _pass(profiles,active,attrs,context,defaults,live_values)
    final_maximum = _reduce('HealthMax',maximum,first.get('HealthMax',()))
    final_health = health if combat_health_known else final_maximum
    attrs = _attributes(legacy,ordinary,final_maximum,final_health,movement_scale)
    final = _pass(profiles,active,attrs,context,defaults,live_values,final_maximum=True)
    checked_maximum = _reduce('HealthMax',maximum,final.get('HealthMax',()))
    if checked_maximum != final_maximum:
        raise UnknownArtifactContext('native artifact max-health dependency needs an unsupported fixed point')
    # Every final modifier reduces the ORIGINAL legacy baseline; max health is not added twice.
    bases = _attributes(legacy,ordinary,maximum,health,movement_scale)
    changes = {}
    for attribute,modifiers in final.items():
        if 'Source.'+attribute not in bases:
            raise UnknownArtifactContext('native artifact required normalizer/capture unavailable: '+attribute)
        value = _reduce(attribute,bases['Source.'+attribute],modifiers)
        if attribute == 'CritChance':
            changes['excess_crit_chance'] = reduce_modifiers(max(value-1,0),())
            value = min(value,1)
        if attribute in _DIRECT_FIELDS:
            if attribute == 'AttackRange':
                if not value.is_integer():
                    raise UnknownArtifactContext('native artifact range is not representable on the engine grid')
                value = int(value)
            changes[_DIRECT_FIELDS[attribute]] = value
        elif attribute == 'AttackDamage':
            changes['attack_damage'] = value*ordinary
        elif attribute == 'AbilityPower':
            changes['ability_power'] = value*BASE_ABILITY_POWER
        elif attribute == 'OutgoingDamageMultiplier':
            changes['damage_amp'] = value-1
        elif attribute == 'IncomingDamageMultiplier':
            changes['incoming_damage_multiplier'] = value
        elif attribute == 'MovementSpeed':
            changes['movement_speed_multiplier'] = value/movement_scale
    for attribute,field in (('HealthMax','max_health'),('AttackSpeed','attack_speed'),('ManaMax','max_mana')):
        _number(changes.get(field,getattr(legacy,field)),attribute,positive=True)
    floor = _number(changes.get('health_min',legacy.health_min),'HealthMin')
    if not 0 <= floor <= changes.get('max_health',legacy.max_health):
        raise UnknownArtifactContext('native artifact health floor is unrepresentable')
    if 'max_mana' in changes:
        changes['starting_mana'] = min(legacy.starting_mana,changes['max_mana'])
    return replace(legacy,**changes)


def _freeze_key(value):
    if isinstance(value,Mapping):
        return tuple(sorted((key,_freeze_key(part)) for key,part in value.items()))
    if isinstance(value,(list,tuple)):
        return tuple(_freeze_key(part) for part in value)
    return value


def artifact_stats_cache_key(unit,context,*,combat_health_known):
    """Root combines this native key with the existing legacy version/input key."""
    if type(combat_health_known) is not bool:
        raise ValueError('native artifact health mode must be explicitly boolean')
    profiles,active = _inputs(unit)
    if not profiles and not active:
        return None
    context = _context(context)
    health = _number(getattr(unit,'current_hp',None),'current Health') if combat_health_known else 'planning_full_health'
    try:
        ordinary,level = _normalizer(unit)
    except UnknownArtifactContext:
        ordinary,level = None,getattr(unit,'star_level',None)
    profile_keys = tuple((p.id,p.source_contract_fingerprint,id(p)) for p in profiles)
    modifier_keys = tuple(
        ('live',m.profile.id,m.profile.source_contract_fingerprint,id(m.profile),m.effect_package,
            m.attribute,m.operation,m.channel,_freeze_key(m.magnitude),m.source_item_instance_uid,m.attribute_owner,m.level,_freeze_key(m.set_by_caller))
        if _is_live(m) else
        ('evaluated',m.attribute,m.operation,m.channel,m.value,getattr(m,'qualified',True),getattr(m,'attribute_owner',None))
        for m in active)
    live_values = _freeze_key(_live_values(unit,active))
    default_keys = tuple(_freeze_key(value) for value in _default_sources(unit,profiles))
    return ('native_artifact_stats_l5',profile_keys,modifier_keys,context,combat_health_known,health,ordinary,level,default_keys,live_values)
