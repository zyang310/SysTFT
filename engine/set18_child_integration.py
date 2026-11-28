"""Registry and original-death seams for native principals (161.69)."""
import math
from collections.abc import Mapping

from engine import set18_rift_principals as rift
from engine import set18_yorick as yorick
from engine.effects import (
    EffectTrigger,
    register,
    register_cast_admission,
    register_native_cast,
    register_validator,
)

RIFT = ('ability_DA_Sentinel18', 'ability_DA_Krug18', 'ability_DA_CrimsonRaptor18')

for _effect in RIFT:
    register_validator(_effect)(rift.validate_parameters)
    register_cast_admission(_effect)(rift.cast_admission)
    register(_effect, EffectTrigger.ON_COMBAT_START, secondary=True)(rift.combat_start)
    register(_effect, EffectTrigger.PERIODIC, secondary=True)(rift.periodic)
    register(_effect, EffectTrigger.ON_DEATH, secondary=True)(rift.unit_died)

register_validator(yorick.ABILITY)(yorick.validate_yorick_parameters)
register_cast_admission(yorick.ABILITY)(yorick.admit_yorick)


@register(yorick.ABILITY, EffectTrigger.ON_DEATH)
def yorick_death(ctx):
    native = yorick.validate_yorick_parameters(ctx.params, ctx.star_level)
    if native is None:
        return
    retain = (ctx.star_level > native['NestingDollsMinimumLevelExclusive']
              and bool(set(ctx.source._combat_owner_augment_ids) & set(native['NestingDollsAugmentIDs'])))
    yorick.runtime(ctx.sim).on_death(ctx.source, retain_parent_slot=retain)


@register_native_cast('ability_DA_CrimsonRaptor18', 'MamaNative')
def mama(ctx):
    return rift.mama_cast(ctx)


register('ability_DA_CrimsonRaptor18', EffectTrigger.PHYSICAL_POST_APPLY, secondary=True)(rift.physical_post_apply)


def early_native_death(sim, unit):
    ability = unit.champion.ability
    namespaces = dict(zip((*RIFT, yorick.ABILITY),
                          ('SentinelNative', 'KrugNative', 'MamaNative', 'YorickNative'), strict=True))
    namespace = namespaces.get(ability.effect_id) if ability is not None else None
    native = namespace is not None and namespace in ability.params
    if native:
        sim._fire_ability_triggers(unit, EffectTrigger.ON_DEATH)
    if sim.data.combat_children is not None:
        rift.child_died(sim, unit)
        existing = getattr(sim, '_yorick_runtime', None)
        if existing is not None and (ability is None or 'YorickNative' not in ability.params):
            existing.on_death(unit)
    return native


def principal_coverage(data, champion):
    """Describe only an installed complete principal, preserving legacy audits."""
    from engine.native70_coverage import principal_coverage as native70_principal

    current = native70_principal(data, champion)
    if current is not None:
        return current
    ability = champion.ability
    if ability is None:
        return None
    namespaces = dict(zip((*RIFT, yorick.ABILITY),
                          ('SentinelNative', 'KrugNative', 'MamaNative', 'YorickNative'), strict=True))
    namespace = namespaces.get(ability.effect_id)
    if namespace is None or namespace not in ability.params:
        return None
    missing = []
    try:
        if namespace == 'YorickNative':
            yorick.validate_yorick_parameters(ability.params, 1)
        else:
            rift.validate_parameters(ability.params, 1)
        if ability.params.get('NativeOwnedCastLock') is not True:
            missing.append('native owned cast lock marker absent')
        if namespace in ('YorickNative', 'KrugNative') and data.combat_children is None:
            missing.append('real combat child catalog absent')
        if namespace in ('YorickNative', 'MamaNative'):
            field = 'YorickHealthMult' if namespace == 'YorickNative' else 'DamageMult'
            trait = data.traits.get('DA_18_Summoner')
            complete = trait is not None and bool(trait.breakpoints)
            for bp in trait.breakpoints if trait is not None else ():
                program = bp.params.get('NativeChildSummoner')
                if (not isinstance(program, Mapping)
                        or not {'Version', field} <= program.keys()
                        or not program.keys() <= {'Version', 'DamageMult', 'YorickHealthMult'}
                        or type(program['Version']) is not int or program['Version'] != 1):
                    complete = False
                    continue
                for key, value in program.items():
                    if key != 'Version' and (type(value) not in (int, float)
                                              or not math.isfinite(value) or value <= 0):
                        complete = False
            if not complete:
                missing.append('native Summoner program incomplete')
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        missing.append('native principal parameters invalid: ' + str(error))
    required = (EffectTrigger.ON_CAST, EffectTrigger.ON_DEATH)
    if namespace != 'YorickNative':
        required += (EffectTrigger.ON_COMBAT_START, EffectTrigger.PERIODIC)
    if namespace == 'MamaNative':
        required += (EffectTrigger.PHYSICAL_POST_APPLY,)
    return dict(audit=dict(status='partial' if missing else 'audited', missing=missing,
                           required_params=(namespace, 'NativeOwnedCastLock'),
                           scope='Native1–3star principal; declared engine projections and source qualifications remain'),
                required=required,
                caveat='Native principal69 uses source-gated profiles and original identity, owned timing, '
                       'death and packet projections. Hex geometry/animation, callback ordering and child '
                       'projectile task lifetime remain qualified; global four-star and native-client '
                       'conformance are not established.')


def summoner_requirements(data):
    """All four source consumers are required for the bounded trait (161.69)."""
    from engine import effects
    from engine.schema import STAR_LEVELS
    from engine.set18_abilities import ABILITY_REQUIRED_TRIGGERS
    from engine.set18_azir_zyra import validate_azir, validate_zyra

    missing = []
    trait = data.traits.get('DA_18_Summoner')
    if trait is None or not trait.breakpoints:
        return ('native Summoner trait absent',)
    for bp in trait.breakpoints:
        for key, fields in (('NativeCompanions', {'Version', 'AzirDamageMult', 'ZyraExtraAttacks'}),
                            ('NativeChildSummoner', {'Version', 'DamageMult', 'YorickHealthMult'})):
            program = bp.params.get(key)
            if (not isinstance(program, Mapping) or set(program) != fields
                    or type(program.get('Version')) is not int or program['Version'] != 1):
                missing.append(f'{key}: complete native program required')
                continue
            for field, value in program.items():
                if field == 'Version':
                    continue
                if (type(value) not in (int, float) or not math.isfinite(value) or value <= 0
                        or (field == 'ZyraExtraAttacks' and type(value) is not int)):
                    missing.append(f'{key}: invalid {field}')
    for identity, namespace, validator in (
            ('DA_18_Azir', 'AzirNative', validate_azir),
            ('DA_18_Zyra', 'ZyraNative', validate_zyra),
            ('DA_CrimsonRaptor18', 'MamaNative', rift.validate_parameters),
            ('DA_18_Yorick', 'YorickNative', yorick.validate_yorick_parameters)):
        champion = data.champions.get(identity)
        ability = champion.ability if champion is not None else None
        if ability is None or namespace not in ability.params:
            missing.append(identity + ': native consumer absent')
            continue
        try:
            for star in range(1, STAR_LEVELS + 1):
                validator(ability.params, star)
            native = principal_coverage(data, champion)
            if native is not None:
                missing.extend(identity + ': ' + reason for reason in native['audit']['missing'])
            required = native['required'] if native is not None else ABILITY_REQUIRED_TRIGGERS[ability.effect_id]
            if any(not effects.hooks_for(ability.effect_id, trigger) for trigger in required):
                missing.append(identity + ': required runtime hook absent')
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
            missing.append(identity + ': invalid source consumer: ' + str(error))
    return tuple(missing)
