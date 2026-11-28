"""Kayle's sourced native1–3star passive leaf (doc99entry161.54).

Fourth Ascension and Solar promotion remain missing. Launch, Precision, Shred
and board-ray conventions follow the explicit selected54 model.
"""

import math

from engine.effects import EffectTrigger, register
from engine.hexgrid import _extend, distance, line
from engine.schema import STAR_LEVELS
from engine.unit import StatusEffect


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Kayle source contract requires finite nonnegative quantities")
    return float(value)


def _contract(ctx):
    params = ctx.params
    try:
        stages = params["AscensionStages"]
        if (
            type(stages) not in (list, tuple)
            or len(stages) != 3
            or any(type(stage) is not int or stage <= 0 for stage in stages)
            or sorted(set(stages)) != list(stages)
        ):
            raise ValueError(
                "Kayle source contract requires three ordered positive stages"
            )
        for key in ("Damage", "SecondaryDamage", "ShredLevel", "ShredDuration"):
            value = params[key]
            if type(value) in (list, tuple):
                if len(value) != STAR_LEVELS:
                    raise ValueError("Kayle source contract requires populated values")
                for part in value:
                    _number(part)
            else:
                _number(value)
        shred, duration = ctx.number("ShredLevel"), ctx.number("ShredDuration")
        if shred > 1 or duration <= 0:
            raise ValueError("Kayle source contract Shred fraction/lifetime invalid")
        return stages, shred, duration
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Kayle complete source contract required") from exc


def _shred(sim, target, source_uid, fraction, duration):
    if not target.alive:
        return
    target.status_effects = [
        effect
        for effect in target.status_effects
        if not (effect.source == "kayle_shred" and effect.provider_uid == source_uid)
    ]
    target._invalidate()
    sim.apply_status(
        target,
        StatusEffect(
            "kayle_shred",
            remaining=duration,
            shred_pct=fraction,
            provider_uid=source_uid,
        ),
    )


@register("ability_DA_18_Kayle", EffectTrigger.ON_ATTACK_PREPARE)
def kayle_attack(ctx):
    from engine.combat import AttackPayload, DamageType

    source, primary, sim = ctx.source, ctx.target, ctx.sim
    if (
        not source.alive
        or source.current_hp <= 0
        or source.position is None
        or sim.by_uid.get(source.uid) is not source
        or primary is None
        or not primary.alive
        or primary.current_hp <= 0
        or primary.position is None
        or primary.is_untargetable
        or primary.team == source.team
        or sim.by_uid.get(primary.uid) is not primary
    ):
        return None
    stages, shred, duration = _contract(ctx)
    star = source.star_level
    if star < stages[0]:
        return None
    stats = source.derived_stats()
    origin, toward = source.position, primary.position
    cohort = []
    if star >= stages[2]:
        length = max(distance(origin, hex_) for hex_ in sim.board)
        hexes = set(line(origin, _extend(origin, toward, length))) & set(sim.board)
        cohort = sorted(
            (
                enemy
                for enemy in sim.enemies_of(source)
                if enemy is not primary and enemy.position in hexes
            ),
            key=lambda enemy: (distance(origin, enemy.position), enemy.uid),
        )

    # Precision decisions and AP are captured independently of the later
    # ordinary attack crit roll. Live defenses/amplification remain native.
    def snapshot(target, key):
        amount = ctx.number(key) * stats.ability_power_multiplier
        critical = bool(
            source.has_precision
            and stats.crit_chance > 0
            and sim.rng.random() < stats.crit_chance
        )
        return target, amount * (stats.crit_damage if critical else 1), critical

    primary_packet = snapshot(primary, "Damage")
    waves = tuple(snapshot(enemy, "SecondaryDamage") for enemy in cohort)
    use_shred = star >= stages[1]
    source_uid = source.uid

    def impact(hit):
        for recipient, amount, critical in (primary_packet, *waves):
            if not recipient.alive:
                continue
            if use_shred:
                _shred(sim, recipient, source_uid, shred, duration)
            sim.deal_damage(
                source,
                recipient,
                amount,
                DamageType.MAGIC,
                source_label="kayle_bonus" if recipient is primary else "kayle_wave",
                is_crit=critical,
                can_crit=False,
            )

    return AttackPayload(
        stats.attack_damage,
        DamageType.PHYSICAL,
        "auto",
        impact,
        is_replacement=False,
        on_hit_requires_living_target=False,
    )
