"""Cast-specific Kennen storms and Draven owned bleeds (doc 99 entry 161.33)."""
from engine.abilities import _ad, _damage
from engine.effects import EffectTrigger, register
from engine.hexgrid import _extend, distance, line


def _valid(ctx):
    source = ctx.source
    return (source.alive and source.position is not None
            and ctx.sim.by_uid.get(source.uid) is source)


def _enemies(ctx, targetable=False):
    return [unit for unit in ctx.sim.enemies_of(ctx.source)
            if unit.position is not None and unit.team != ctx.source.team
            and ctx.sim.by_uid.get(unit.uid) is unit
            and (not targetable or not unit.is_untargetable)]


@register('ability_DA_18_Kennen')
def kennen(ctx):
    if not _valid(ctx):
        return
    sim, source = ctx.sim, ctx.source
    enemy_ids = {unit.uid for unit in sim.enemies_of(source)
                 if unit.team != source.team and sim.by_uid.get(unit.uid) is unit}
    burning = {burn.target_uid for burn in [*sim.burns.values(), *sim.stacking_burns.values()]
               if burn.target_uid in enemy_ids and burn.remaining > 0 and burn.pct_max_hp_per_tick > 0}
    multiplier = source.derived_stats().ability_power_multiplier + len(burning) * ctx.number('APPerBurningEnemy') / 100
    shield = ctx.number('Shield') * multiplier
    rush = ctx.number('Damage') * multiplier
    storm = ctx.number('FirestormDamage') * multiplier
    radius, duration = ctx.number('FirestormHexRadius'), ctx.number('FirestormDuration')
    extent = max(0, int(radius))
    sim.apply_shield(source, shield, duration=ctx.number('ShieldDuration'), source_label='kennen_shield')
    origin = source.position
    endpoints = [hex_ for hex_ in sim.board if 0 < distance(origin, hex_) <= extent]
    enemies = _enemies(ctx, targetable=True)
    if endpoints:
        endpoint = min(endpoints, key=lambda hex_: (
            -sum(unit.position in line(origin, hex_) for unit in enemies),
            -distance(origin, hex_), hex_))
        hexes = set(line(origin, endpoint))
        victims = sorted((unit for unit in _enemies(ctx) if unit.position in hexes),
                         key=lambda unit: (distance(origin, unit.position), unit.uid))
        sim.reposition(source, endpoint, max_hexes=extent)
    else:
        victims = []
    center = source.position
    for victim in victims:
        _damage(ctx, victim, rush, label='kennen_rush')
    if duration <= 0:
        return

    def pulse(share):
        occupants = sorted((unit for unit in _enemies(ctx)
                            if distance(center, unit.position) <= radius), key=lambda unit: unit.uid)
        if occupants:
            amount = storm * share / duration / len(occupants)
            for victim in occupants:
                _damage(ctx, victim, amount, label='kennen_storm')

    elapsed = 0.0
    while elapsed < duration:
        share = min(1.0, duration - elapsed)
        elapsed += share
        sim.schedule_effect(elapsed, lambda fraction=share: pulse(fraction))


def _pending(ctx, target):
    return [(identity, stream) for identity, stream in ctx.sim.damage_over_time.items()
            if stream.source_uid == ctx.source.uid and stream.target_uid == target.uid
            and stream.source_label == 'draven_bleed' and stream.total > 0
            and stream.duration > 0 and stream.paid_elapsed < stream.duration]


def _consume(ctx, target):
    streams = _pending(ctx, target)
    for identity, _ in streams:
        ctx.sim.damage_over_time.pop(identity, None)
    for _, stream in streams:
        remaining = stream.total * (1 - stream.paid_elapsed / stream.duration)
        ctx.sim.deal_damage(ctx.source, target, remaining, stream.damage_type,
                            is_crit=stream.is_crit, can_crit=False, source_label='draven_bleed_consume')


@register('ability_DA_Draven18')
def draven(ctx):
    if not _valid(ctx):
        return
    axes = max(0, int(ctx.number('NumAxes')))
    candidates = _enemies(ctx, targetable=True)
    if not axes or not candidates:
        return
    sim, source = ctx.sim, ctx.source
    origin = source.position
    target = min(candidates, key=lambda unit: (-len(_pending(ctx, unit)), distance(origin, unit.position), unit.uid))
    length = max(distance(origin, hex_) for hex_ in sim.board)
    hexes = {hex_ for hex_ in line(origin, _extend(origin, target.position, length)) if hex_ in sim.board}
    victims = sorted((unit for unit in _enemies(ctx) if unit.position in hexes),
                     key=lambda unit: (distance(origin, unit.position), unit.uid))
    outgoing = _ad(ctx, 'OutgoingAxeDamage') / axes
    returning = _ad(ctx, 'ReturningAxeDamage') / axes
    delay = 2 * max(distance(origin, hex_) for hex_ in hexes) / sim.config.projectile_hexes_per_second
    for _ in range(axes):
        for victim in victims:
            _damage(ctx, victim, outgoing, kind='physical', label='draven_outgoing')
            if victim.alive:
                _consume(ctx, victim)

    def return_axes():
        occupants = sorted((unit for unit in _enemies(ctx) if unit.position in hexes),
                           key=lambda unit: (-distance(origin, unit.position), unit.uid))
        for _ in range(axes):
            for victim in occupants:
                _damage(ctx, victim, returning, kind='physical', label='draven_return')

    sim.schedule_effect(delay, return_axes)


@register('ability_DA_Draven18', EffectTrigger.ON_ATTACK_PREPARE)
def draven_attack(ctx):
    from engine.combat import AttackPayload, DamageType

    if not _valid(ctx):
        return None
    sim, source = ctx.sim, ctx.source
    stats = source.derived_stats()
    candidates = sorted((unit for unit in _enemies(ctx, targetable=True)
                         if distance(source.position, unit.position) <= stats.attack_range), key=lambda unit: unit.uid)
    if not candidates:
        return None
    target = sim.rng.choice(candidates)
    chance = min(1.0, max(0.0, ctx.number('SpinningAxeChance') * stats.ability_power_multiplier))
    spinning = sim.rng.random() < chance
    raw = stats.attack_damage * (1 + ctx.number('SpinningAxeDamageRatio') if spinning else 1)
    stacks = max(0, int(ctx.number('SpinningAxeBleedStacks'))) if spinning else 1
    total, duration = _ad(ctx, 'BleedDamage'), ctx.number('BleedDuration')

    def apply_bleeds(hit):
        for _ in range(stacks):
            sim.apply_damage_over_time(source, hit.target, total, duration, DamageType.PHYSICAL,
                                       source_label='draven_bleed')

    return AttackPayload(raw, DamageType.PHYSICAL, 'draven_attack', on_hit=apply_bleeds,
                         is_replacement=False, target_override=target)
