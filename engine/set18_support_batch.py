"""Kobuko, Rakan and RekSai support abilities (doc 99 entry 161.32)."""

from dataclasses import dataclass, field

from engine.abilities import _ap, _damage, _hp
from engine.effects import EffectTrigger, register
from engine.hexgrid import distance
from engine.set18_abilities import _combat_state, _HealingOverTime, _pay_healing_streams
from engine.stats import StatBonuses
from engine.unit import StatusEffect


def _valid_source(ctx):
    source = ctx.source
    return (source.alive and source.position is not None
            and ctx.sim.by_uid.get(source.uid) is source)


@register("ability_DA_18_Kobuko")
def kobuko(ctx):
    if not _valid_source(ctx):
        return
    states = _combat_state(ctx)
    duration = ctx.number("Duration")
    if duration > 0:
        states.setdefault(("kobuko_heal", ctx.source.uid), []).append(_HealingOverTime(
            ctx.sim.t, duration, _ap(ctx, "Heal") + _hp(ctx, "HealHPPercent")))
    states[("kobuko_bash", ctx.source.uid)] = True


@register("ability_DA_18_Kobuko", EffectTrigger.ON_ATTACK_PREPARE)
def kobuko_attack(ctx):
    from engine.combat import AttackPayload, DamageType

    if not _valid_source(ctx):
        return None
    if not _combat_state(ctx).pop(("kobuko_bash", ctx.source.uid), False):
        return None
    return AttackPayload(_ap(ctx, "Damage") + _hp(ctx, "DamageHPPercent"),
                         DamageType.MAGIC, "kobuko_bash")


@register("ability_DA_18_Kobuko", EffectTrigger.PERIODIC)
def kobuko_heal(ctx):
    if _valid_source(ctx):
        _pay_healing_streams(ctx, ("kobuko_heal", ctx.source.uid), "kobuko_heal")


@dataclass
class _RakanDecay:
    started: float
    duration: float
    amount: float
    status: StatusEffect


def _rakan_bonus(sim, caster, recipient, amount, duration):
    if duration <= 0:
        return
    states = sim.__dict__.setdefault("_rakan_decays", {})
    key = (caster.uid, recipient.uid)
    old = states.get(key)
    if old is not None:
        recipient.status_effects = [s for s in recipient.status_effects if s is not old.status]
    status = StatusEffect("rakan_attack_speed", remaining=duration,
                          bonuses=StatBonuses({"attack_speed_pct": amount}))
    recipient.add_status(status)
    state = _RakanDecay(sim.t, duration, amount, status)
    states[key] = state

    def decay():
        if states.get(key) is not state:
            return
        remaining = state.started + state.duration - sim.t
        if (remaining <= 0 or not recipient.alive
                or sim.by_uid.get(recipient.uid) is not recipient
                or not any(s is status for s in recipient.status_effects)):
            recipient.status_effects = [s for s in recipient.status_effects if s is not status]
            recipient._invalidate()
            del states[key]
            return
        status.bonuses = StatBonuses({"attack_speed_pct": state.amount * remaining / state.duration})
        recipient._invalidate()
        sim.schedule_effect(min(sim.config.tick_seconds, remaining), decay)

    sim.schedule_effect(min(sim.config.tick_seconds, duration), decay)


@register("ability_DA_18_Rakan")
def rakan(ctx):
    if not _valid_source(ctx):
        return
    source = ctx.source
    shield, speed = _ap(ctx, "Shield"), _ap(ctx, "BonusAttackSpeed")
    ctx.sim.apply_shield(source, shield, duration=ctx.number("ShieldDuration"), source_label="rakan_shield")
    allies = [ally for ally in ctx.sim.allies_of(source)
              if ally.position is not None and ally.team == source.team
              and ctx.sim.by_uid.get(ally.uid) is ally]
    if allies:
        recipient = min(allies, key=lambda ally: (-ctx.sim.damage_dealt.get(ally.uid, 0.0), ally.uid))
        _rakan_bonus(ctx.sim, source, recipient, speed, ctx.number("AttackSpeedDuration"))


@dataclass
class _RekSaiHealing:
    next_pulse: float = 1.0
    windows: list[tuple[float, float, float]] = field(default_factory=list)


def _reksai_state(ctx):
    return _combat_state(ctx).setdefault(("reksai", ctx.source.uid), _RekSaiHealing())


@register("ability_DA_18_RekSai", EffectTrigger.ON_COMBAT_START)
def reksai_start(ctx):
    _combat_state(ctx)[("reksai", ctx.source.uid)] = _RekSaiHealing(ctx.sim.t + 1.0)


@register("ability_DA_18_RekSai", EffectTrigger.PERIODIC)
def reksai_heal(ctx):
    if not _valid_source(ctx):
        return
    state = _reksai_state(ctx)
    while state.next_pulse <= ctx.sim.t + 1e-9 and ctx.source.alive:
        multiplier = next((boost for start, end, boost in reversed(state.windows)
                           if start < state.next_pulse <= end + 1e-9), 1.0)
        amount = (ctx.number("Heal") + _hp(ctx, "HealHPPercent")) * multiplier
        ctx.sim.heal(ctx.source, amount, source_label="reksai_heal")
        state.next_pulse += 1.0
    state.windows = [window for window in state.windows if window[1] + 1e-9 >= state.next_pulse]


@register("ability_DA_18_RekSai")
def reksai(ctx):
    if not _valid_source(ctx):
        return
    source = ctx.source
    state = _reksai_state(ctx)
    state.windows.append((ctx.sim.t, ctx.sim.t + ctx.number("SpellMultiplierDuration"),
                          ctx.number("PostCastHealMultiplier")))
    damage = _ap(ctx, "Damage")
    victims = sorted((enemy for enemy in ctx.sim.enemies_of(source)
                      if enemy.position is not None and enemy.team == 1 - source.team
                      and ctx.sim.by_uid.get(enemy.uid) is enemy
                      and distance(source.position, enemy.position) <= 1), key=lambda enemy: enemy.uid)
    for target in victims:
        if not source.alive:
            break
        ctx.sim.apply_stun(target, ctx.number("KnockupDuration"), source_label="reksai_knockup")
        _damage(ctx, target, damage, label="reksai_emerge")
