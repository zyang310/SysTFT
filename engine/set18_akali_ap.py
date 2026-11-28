"""Akali's pinned AP spell and combat-level attack profile."""

import hashlib
import json
import math
from collections.abc import Mapping

from engine.abilities import _damage
from engine.effects import EffectTrigger, hooks_for, register
from engine.native_levels import register_fourth_principal

IDENTITY = "TFT18_Akali"
EFFECT = "ability_TFT18_Akali"
NAMESPACE = "AkaliNativeAP"
VECTORS = ("MagicDamageByLevel", "AttackDamageByLevel", "RefundByLevel")
FIELDS = frozenset(("Version", "DataID", "RecastMultiplier", "TankMultiplier", *VECTORS))


def refresh_owned_form(player, unit, owner_bonuses=None):
    """Apply the planning AP/AD comparison for an owned physical Akali copy."""
    from engine.items import item_bonuses
    from engine.resources import policy_for
    from engine.stats import BASE_ABILITY_POWER

    if unit.champion.pool_id != "DA_18_Akali_AD" or unit._native_level_state is not None:
        return
    base = player.data.champions.get(unit.champion.pool_id)
    program = base.ability.params.get("AkaliAdaptorNative") if base and base.ability else None
    if program is None or program["AP"] not in player.data.champions:
        return
    bonuses = item_bonuses(unit.items).merged_with(
        player.augment_bonuses(unit) if owner_bonuses is None else owner_bonuses, unit.permanent_bonuses
    )
    attack = base.stats.attack_damage_at(unit.star_level)
    attack_scale = (1 + bonuses.get("attack_damage") / attack) * (1 + bonuses.get("attack_damage_pct"))
    magic_scale = 1 + bonuses.get("ability_power") / BASE_ABILITY_POWER
    selected = program["AP"] if magic_scale > attack_scale else program[program["Tie"]]
    if unit.champion.id != selected:
        unit.champion = player.data.champions[selected]
        unit._resource_policy = policy_for(unit.champion, unit.star_level)
        unit._invalidate()


def parse_native(model):
    if not isinstance(model, Mapping) or set(model) != FIELDS or model["Version"] != 1:
        raise ValueError("Akali AP model fields differ")
    if model["DataID"] != IDENTITY or any(len(model[key]) != 4 for key in VECTORS):
        raise ValueError("Akali AP identity or level domain differs")
    values = [model["RecastMultiplier"], model["TankMultiplier"],
              *(value for key in VECTORS for value in model[key])]
    if any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in values):
        raise ValueError("Akali AP requires positive source values")
    if model["RecastMultiplier"] > 1:
        raise ValueError("Akali AP lethal chain multiplier must reduce subsequent damage")
    return model


def fourth_descriptor(native):
    canonical = json.dumps(dict(native), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {"Version": 1, "DataID": IDENTITY,
            "SourceContractFingerprint": hashlib.sha256(canonical.encode()).hexdigest()}


def approved_form(champion):
    ability = champion.ability
    if champion.id != IDENTITY or ability is None or ability.effect_id != EFFECT:
        return False
    try:
        native = parse_native(ability.params.get(NAMESPACE))
    except (KeyError, TypeError, ValueError):
        return False
    profile = champion.native_level_profile
    return bool(
        profile and profile.ordinary_damage_by_level == tuple(native["AttackDamageByLevel"])
        and ability.params.get("NativeFourthPrincipal") == fourth_descriptor(native)
        and hooks_for(EFFECT, EffectTrigger.ON_CAST)
    )


@register(EFFECT)
def cast(ctx):
    sim, source, target = ctx.sim, ctx.source, ctx.target
    if target is None or not target.alive or target.team == source.team:
        return
    native = parse_native(ctx.params[NAMESPACE])
    row = ctx.star_level - 1
    stacks = source.counters.get("akali_ap_lethal_chain", 0)
    amount = native["MagicDamageByLevel"][row] * source.derived_stats().ability_power_multiplier
    amount *= native["RecastMultiplier"] ** stacks
    if target.champion.role == "Tank":
        amount *= native["TankMultiplier"]
    _damage(ctx, target, amount, label="akali_ap_kunai")
    if target.alive:
        source.counters.pop("akali_ap_lethal_chain", None)
        return
    source.counters["akali_ap_lethal_chain"] = stacks + 1
    generation = source._combat_generation

    def refund():
        if sim.by_uid.get(source.uid) is source and source._combat_generation == generation:
            sim.grant_mana(source, native["RefundByLevel"][row], reason="akali_ap_refund")

    delay = source.mana_locked_until - sim.t
    if delay > 0:
        sim.schedule_effect(delay, refund)
    else:
        refund()


def _approve_fourth(unit):
    return approved_form(unit.champion)


register_fourth_principal(EFFECT, _approve_fourth)
