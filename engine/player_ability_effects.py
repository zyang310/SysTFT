"""Player-combat ability settlement, separate from tick effects (161.36).

Only Match calls this writer. Combat and search expose immutable facts and
never receive a player, pool, or Match RNG. The returned receipts are diagnostic
facts, not pending inventory or a legal choice.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AbilityRewardReceipt:
    effect_id: str
    source_uid: int
    chance: float
    rolled_success: bool
    champion_id: str | None
    delivered: bool


def leblanc(player, pool, rng, result, participants):
    sources = [
        f
        for f in participants
        if (
            (ability := player.data.champions[f.champion_id].ability) is not None
            and ability.effect_id == "ability_DA_18_LeBlanc"
        )
    ]
    if not sources:
        return ()
    source = max(
        sources,
        key=lambda f: (f.star_level, player.data.champions[f.champion_id].cost, -f.uid),
    )
    ability = player.data.champions[source.champion_id].ability
    chance = min(
        1.0,
        max(
            0.0,
            ability.param_at("CopyChance", source.star_level)
            + ability.param_at("PercentChanceToPrintKillBonus", source.star_level)
            * dict(result.takedowns).get(source.uid, 0),
        ),
    )
    success = rng.random() < chance
    target = rng.choice(participants) if success else None
    delivered = (
        target is not None
        and player.grant_champion(target.champion_id, pool) is not None
    )
    return (
        AbilityRewardReceipt(
            ability.effect_id,
            source.uid,
            chance,
            success,
            target.champion_id if target else None,
            delivered,
        ),
    )


PLAYER_ABILITY_HOOKS = {"ability_DA_18_LeBlanc": leblanc}


def settle(player, pool, rng, result, side):
    """Settle an authorized real side; Match supplies exactly-once ownership."""
    if not player.alive:
        return ()
    participants = tuple(
        f
        for f in result.participants
        if f.team == side and not f.is_summon and f.champion_id in player.data.champions
    )
    identities = {
        a.effect_id
        for f in participants
        if (a := player.data.champions[f.champion_id].ability) is not None
    }
    return tuple(
        receipt
        for identity in sorted(identities)
        if identity in PLAYER_ABILITY_HOOKS
        for receipt in PLAYER_ABILITY_HOOKS[identity](
            player, pool, rng, result, participants
        )
    )
