"""Veigar's blast and owned permanent AP (doc 99 entry 161.34)."""

from engine.effects import register
from engine.stats import StatBonuses


@register("ability_DA_18_Veigar")
def veigar(ctx) -> None:
    """Credit the direct lethal packet, including nested zero-HP cleanup."""
    from engine.combat import DamageType

    source, target = ctx.source, ctx.target
    if (not source.alive or source.current_hp <= 0 or source.position is None
            or ctx.sim.by_uid.get(source.uid) is not source
            or target is None or not target.alive or target.current_hp <= 0
            or target.is_untargetable or target.position is None
            or target.team != 1 - source.team
            or ctx.sim.by_uid.get(target.uid) is not target):
        return
    field = "LowHealthDamage" if target.health_fraction < ctx.number("HPThreshold") else "Damage"
    amount = ctx.number(field) * source.derived_stats().ability_power_multiplier
    gain = ctx.number("APOnKill")
    ctx.sim.deal_damage(
        source, target, amount, DamageType.MAGIC, source_label="veigar_blast",
        on_kill=lambda: source.add_permanent_bonuses(StatBonuses({"ability_power": gain})),
    )
