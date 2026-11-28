"""Nidalee's shipped AP-form finite javelins (doc 99 entry 161.30).

The AD cougar form and attack-range reconciliation remain separate system and
source work. Launch targeting, snapshots and refreshes are named conventions.
"""

from dataclasses import dataclass

from engine.abilities import _ap
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance
from engine.stats import StatBonuses
from engine.unit import StatusEffect


@dataclass
class _Javelins:
    remaining: int
    status: StatusEffect


def _states(sim):
    return sim.__dict__.setdefault("_nidalee_javelins", {})


@register("ability_DA_Nidalee18_AP")
def nidalee(ctx):
    source = ctx.source
    if not source.alive or source.position is None:
        return
    count = int(ctx.number("NumEmpoweredAttacks"))
    if count <= 0:
        return
    states = _states(ctx.sim)
    previous = states.get(source.uid)
    if previous is not None:
        source.status_effects = [status for status in source.status_effects if status is not previous.status]
    status = StatusEffect("nidalee_attack_speed", bonuses=StatBonuses({
        "attack_speed_pct": ctx.number("BonusAttackSpeed")}))
    source.add_status(status)
    states[source.uid] = _Javelins(count, status)


@register("ability_DA_Nidalee18_AP", EffectTrigger.ON_ATTACK_PREPARE)
def nidalee_attack(ctx):
    from engine.combat import AttackPayload, DamageType

    source = ctx.source
    if not source.alive or source.position is None:
        return None
    states = _states(ctx.sim)
    state = states.get(source.uid)
    if state is None or state.remaining <= 0:
        return None
    final = state.remaining == 1
    selected = None
    if final:
        candidates = [enemy for enemy in ctx.sim.targetable_enemies_of(source)
                      if enemy.position is not None and enemy.team == 1 - source.team
                      and ctx.sim.by_uid.get(enemy.uid) is enemy]
        if not candidates:
            return None
        selected = min(candidates, key=lambda enemy: (
            len(enemy.items), -distance(source.position, enemy.position), enemy.uid))
    damage = _ap(ctx, "FinalDamage" if final else "Damage")
    state.remaining -= 1
    if state.remaining == 0:
        source.status_effects = [status for status in source.status_effects if status is not state.status]
        source._invalidate()
        del states[source.uid]
    return AttackPayload(damage, DamageType.MAGIC,
                         "nidalee_final_javelin" if final else "nidalee_javelin",
                         target_override=selected)
