"""Mirror Image's committed primary and adjacent splash (161.36)."""

from engine.abilities import _ap, _damage
from engine.effects import register
from engine.set18_burn_leap import _valid


@register("ability_DA_18_LeBlanc")
def leblanc(ctx):
    source, target, sim = ctx.source, ctx.target, ctx.sim
    if (
        not _valid(ctx)
        or target is None
        or not target.alive
        or target.current_hp <= 0
        or target.is_untargetable
        or target.position is None
        or target.team == source.team
        or sim.by_uid.get(target.uid) is not target
    ):
        return
    neighbors = set(sim.board.neighbors(target.position))
    adjacent = sorted(
        (
            u
            for u in sim.enemies_of(source)
            if u is not target
            and u.position in neighbors
            and sim.by_uid.get(u.uid) is u
        ),
        key=lambda u: u.uid,
    )
    primary, splash = _ap(ctx, "Damage"), _ap(ctx, "SecondaryDamage")
    _damage(ctx, target, primary, label="leblanc_mirror")
    for enemy in adjacent:
        if enemy.alive and enemy.current_hp > 0:
            _damage(ctx, enemy, splash, label="leblanc_splash")
