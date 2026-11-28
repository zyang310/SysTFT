"""Native 18.3/B Lux spell effects and alternate-form riders."""

from engine.effects import EffectTrigger, register
from engine.native_stats import NativeStatModifier
from engine.unit import StatusEffect

BASE_EFFECT = "ability_DA_Lux18_Base"
NAMESPACE = "LuxNative"
FORM_REQUIREMENTS = {
    "DA_18_Lux_Coven": (EffectTrigger.ON_HIT,),
    "DA_18_Lux_Elderwood": (),
    "DA_18_Lux_Fae": (EffectTrigger.ON_HIT,),
    "DA_18_Lux_Inferno": (EffectTrigger.ON_HIT, EffectTrigger.ON_TAKEDOWN),
    "DA_18_Lux_Moonbeam": (EffectTrigger.ON_HIT,),
    "DA_18_Lux_Primal": (),
    "DA_18_Lux_Sunbeam": (),
    "DA_Lux18_Blackthorn": (EffectTrigger.ON_HIT,),
    "DA_Lux18_Blossom": (),
}
FORM_GAPS = {
    "DA_18_Lux_Coven": "pinned Coven effect application has no verified component dispatch",
}


def approved_form(champion):
    """A combat-audited form can share the pinned primary ability's level rows."""
    if (champion.id not in FORM_REQUIREMENTS or champion.ability is None
            or champion.ability.effect_id != BASE_EFFECT):
        return False
    native = champion.ability.params.get(NAMESPACE)
    return native is not None and (
        champion.id != "DA_18_Lux_Coven" or native.get("CovenResistOnly") is True
    )


def damage_factors(ctx, count, reduction):
    native = ctx.params.get(NAMESPACE)
    if native is None:
        return [max(0.0, 1 - index * reduction) for index in range(count)]
    form = ctx.source.champion.id
    floor = native["MinimumFalloffDamageRatio"]
    multipliers = [max(floor, (1 - reduction) ** index) for index in range(count)]
    if multipliers and form == "DA_Lux18_Blossom":
        multipliers[0] *= 1 + native["BlossomBonusDamageRatio"]
    elif form == "DA_18_Lux_Sunbeam":
        unique = {}
        for unit in ctx.sim.teams[ctx.source.team]:
            if not unit.is_summon and unit.champion.cost in native["SolarEligibleShopTiers"]:
                unique.setdefault(unit.champion.id, unit)
        eligible = sum(native["SolarMinLevel"] <= unit.combat_level <= native["SolarMaxLevel"]
                       for unit in unique.values())
        multiplier = 1 + native["SolarBonusDamagePer3StarRadio"] * eligible
        multipliers = [value * multiplier for value in multipliers]
    return multipliers


def _modifier(attribute, operation, value):
    return NativeStatModifier(attribute, operation, 1, value, attribute_owner="TFTDamageAttributes")


def on_cast(ctx):
    native = ctx.params.get(NAMESPACE)
    if native is None:
        return
    source = ctx.source
    if source.champion.id == "DA_18_Lux_Primal":
        speed = _modifier("AttackSpeed", "Multiplicitive", native["PrimalAttackSpeed"])
        ctx.sim.apply_status(source, StatusEffect("lux_primal", native["PrimalASDuration"],
                                                  native_modifiers=(speed,)))
    elif source.champion.id == "DA_18_Lux_Elderwood":
        health = _modifier("HealthMax", "Multiplicitive", native["ElderwoodHealthIncrease"])
        for ally in ctx.sim.living(source.team):
            before = ally.derived_stats().max_health
            ctx.sim.apply_status(ally, StatusEffect("lux_elderwood", native_modifiers=(health,),
                                                  character_scale_bonus=native["ElderwoodScalePerCast"]))
            ally.current_hp += ally.derived_stats().max_health - before


@register(BASE_EFFECT, EffectTrigger.ON_HIT)
def on_hit(ctx):
    native = ctx.params.get(NAMESPACE)
    if native is None or ctx.target is None or ctx.amount <= 0:
        return
    sim, source, victim = ctx.sim, ctx.source, ctx.target
    form = source.champion.id
    if form == "DA_18_Lux_Inferno":
        stamps = sim.__dict__.setdefault("_lux_inferno_hits", {})
        stamps[source.uid, victim.uid] = sim.t
    if ctx.source_label != "lux_laser":
        return
    if form == "DA_Lux18_Blackthorn":
        sim.apply_stun(victim, native["BlackthornStunDuration"], source_label="lux_blackthorn")
    elif form == "DA_18_Lux_Coven":
        resist = -native["CovenResistReduction"]
        sim.apply_status(victim, StatusEffect("lux_coven", native_modifiers=(
            _modifier("Armor", "Additive", resist), _modifier("MagicResist", "Additive", resist),
        )))
    elif form == "DA_18_Lux_Fae":
        allies = sim.living(source.team)
        recipient = min(allies, key=lambda unit: (unit.current_hp / unit.derived_stats().max_health, unit.uid))
        sim.heal(recipient, ctx.amount * native["FaeHealRatio"], source_label="lux_fae")
    elif form == "DA_18_Lux_Moonbeam":
        for effect in victim.status_effects:
            if effect.source == "lux_lunar" and effect.provider_uid == source.uid:
                effect.remaining = native["LunarVulnerableDuration"]
                return
        multiplier = 1 + native["LunarVulnerablePercent"] / 100
        modifier = _modifier("IncomingDamageMultiplier", "MultiplyCompound", multiplier)
        sim.apply_status(victim, StatusEffect("lux_lunar", native["LunarVulnerableDuration"],
                                             provider_uid=source.uid, native_modifiers=(modifier,)))


@register(BASE_EFFECT, EffectTrigger.ON_TAKEDOWN)
def on_takedown(ctx):
    native = ctx.params.get(NAMESPACE)
    if native is None or ctx.source.champion.id != "DA_18_Lux_Inferno":
        return
    stamps = getattr(ctx.sim, "_lux_inferno_hits", {})
    last = stamps.pop((ctx.source.uid, ctx.target.uid), None)
    if last is not None and ctx.sim.t - last <= native["InfernoTakedownWindow"]:
        ctx.sim.grant_mana(ctx.source, native["InfernoManaRestore"], reason="lux_inferno")
