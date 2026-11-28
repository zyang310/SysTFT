"""Source-gated native Kayle dispatch and code-owned fourth-level authority."""
from engine import effects
from engine import set18_kayle as legacy
from engine import set18_kayle_native as native
from engine.effects import EffectTrigger
from engine.native_levels import _FOURTH_PRINCIPALS, register_fourth_principal

ABILITY = 'ability_DA_18_Kayle'


def prepare_attack(ctx):
    return native.prepare_attack(ctx) if 'KayleNative' in ctx.params else legacy.kayle_attack(ctx)


def combat_start(ctx):
    if 'KayleNative' in ctx.params:
        return native.combat_start(ctx)
    return None


def periodic(ctx):
    if 'KayleNative' in ctx.params:
        return native.periodic(ctx)
    return None


def unit_died(ctx):
    if 'KayleNative' in ctx.params:
        return native.unit_died(ctx)
    return None


def validate_parameters(params, star_level):
    if _previous_validator is not None:
        _previous_validator(params, star_level)
    if 'KayleNative' in params:
        native.parse_parameters(params)


def fourth_supported(unit):
    """Data permission requires this complete actual production hook closure."""
    if not native.supports_fourth(unit):
        return False
    required = ((EffectTrigger.ON_ATTACK_PREPARE, prepare_attack),
                (EffectTrigger.ON_COMBAT_START, combat_start),
                (EffectTrigger.PERIODIC, periodic), (EffectTrigger.ON_DEATH, unit_died))
    return (all(effects.hooks_for(ABILITY, trigger) == [callback] for trigger, callback in required)
            and effects._PARAMETER_VALIDATORS.get(ABILITY) is validate_parameters)


def install_registry():
    hooks = effects.EFFECT_HOOKS.get(ABILITY, ())
    existing = [callback for trigger, callback in hooks if trigger is EffectTrigger.ON_ATTACK_PREPARE]
    if existing == [prepare_attack]:
        return
    if existing != [legacy.kayle_attack]:
        raise ValueError('Kayle integration requires exact released passive hook')
    effects.EFFECT_HOOKS[ABILITY] = [(trigger, prepare_attack if trigger is EffectTrigger.ON_ATTACK_PREPARE else callback)
                                   for trigger, callback in hooks]
    if effects.EFFECTS.get(ABILITY) is legacy.kayle_attack:
        effects.EFFECTS[ABILITY] = prepare_attack
    effects._PARAMETER_VALIDATORS[ABILITY] = validate_parameters
    effects._HOOK_CACHE.clear()
    for trigger, callback in ((EffectTrigger.ON_COMBAT_START, combat_start),
                              (EffectTrigger.PERIODIC, periodic), (EffectTrigger.ON_DEATH, unit_died)):
        effects.register(ABILITY, trigger, secondary=True)(callback)
    if ABILITY in _FOURTH_PRINCIPALS:
        raise ValueError('Kayle fourth authority was registered before actual native hooks')
    register_fourth_principal(ABILITY, fourth_supported)


_previous_validator = effects._PARAMETER_VALIDATORS.get(ABILITY)
install_registry()
