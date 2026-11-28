"""Production source-gated Teemo dispatch, preserving the prior legacy registry contract."""
from __future__ import annotations

from engine import effects
from engine import set18_active_leaves as legacy
from engine import set18_teemo as native


def _compose_validator(previous):
    def validate_parameters(params,star_level):
        if previous is not None:
            previous(params,star_level)
        return native.validate_teemo_parameters(params,star_level)
    return validate_parameters


def _compose_admission(previous):
    def cast_admission(sim,source):
        if previous is not None and not previous(sim,source):
            return False
        return native.admit_teemo(sim,source)
    return cast_admission


def _compose_cast(previous):
    def cast(ctx):
        if native.NAMESPACE in ctx.params:
            return native.cast(ctx)
        return previous(ctx)
    cast._native_teemo_integration = True
    return cast


def install_registry():
    """Interpose once after the old leaf exists; retain all other trigger registrations."""
    previous = effects.EFFECTS.get(native.ABILITY)
    if getattr(previous,'_native_teemo_integration',False):
        return previous,effects._PARAMETER_VALIDATORS[native.ABILITY],effects._CAST_ADMISSIONS[native.ABILITY]
    hooks = effects.EFFECT_HOOKS.get(native.ABILITY,())
    cast_hooks = [fn for trigger,fn in hooks if trigger is effects.EffectTrigger.ON_CAST]
    if previous is None or cast_hooks != [previous] or effects.EFFECT_TRIGGERS.get(native.ABILITY) is not effects.EffectTrigger.ON_CAST:
        raise ValueError('Teemo integration requires one consistent existing legacy ON_CAST primary')
    dispatch = _compose_cast(previous)
    validator = _compose_validator(effects._PARAMETER_VALIDATORS.get(native.ABILITY))
    admission = _compose_admission(effects._CAST_ADMISSIONS.get(native.ABILITY))
    effects.EFFECTS[native.ABILITY] = dispatch
    effects.EFFECT_HOOKS[native.ABILITY] = [
        (trigger,dispatch if trigger is effects.EffectTrigger.ON_CAST else fn) for trigger,fn in hooks]
    effects._PARAMETER_VALIDATORS[native.ABILITY] = validator
    effects._CAST_ADMISSIONS[native.ABILITY] = admission
    effects._HOOK_CACHE.clear()
    return dispatch,validator,admission


def tick(sim,dt):
    """Root Combat calls this seam; optional source state is never constructed here."""
    native.tick(sim,dt)


def close(sim):
    """Bounded fight disposal; preserve owned actors/receipts while late combat work becomes inert."""
    return native.close(sim)


def on_death(sim,unit):
    """Root passes the original dead actor; pending work releases only its own locks."""
    native.on_death(sim,unit)


# Importing legacy above establishes its authored ON_CAST before interposition.
assert callable(legacy.teemo)
cast,validate_parameters,cast_admission = install_registry()
