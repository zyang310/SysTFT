"""Owner-scoped Bounty Seeker armory, combat progress, and rewards."""

from collections import Counter
from dataclasses import dataclass, replace

TRAIT = "DA_DravenUniqueTrait18"
DRAVEN = "DA_Draven18"
NAMESPACE = "DravenBountyNative"
TACTICIAN_ITEMS = frozenset({"DA_TacticiansCape", "DA_TacticiansCrown", "DA_TacticiansShield"})
NON_STANDARD_COMPONENTS = frozenset({"DA_Component_Spatula", "DA_Component_FryingPan"})


@dataclass(frozen=True)
class BountyState:
    choice: str | None = None
    options: tuple[str, ...] = ()
    progress: float = 0.0
    last_combat: object | None = None


@dataclass(frozen=True)
class BountyIntent:
    owner: int
    round_id: object
    state: BountyState
    draven_uid: int


def program_for(data):
    trait = data.traits.get(TRAIT)
    model = trait.breakpoints[0].params.get(NAMESPACE) if trait and trait.breakpoints else None
    if model is not None and (not isinstance(model, dict)
            or model.get("Version") != 1 or model.get("Threshold") != 1):
        raise ValueError("Bounty Seeker program fields differ")
    return model


def strongest(player):
    units = (u for u in player.board.values() if u.champion.id == DRAVEN and not u.is_summon)
    program = program_for(player.data) or {}

    def rank(unit):
        level = 4 if unit.owned_fourth_star else unit.star_level
        items = len(unit.items)
        if program.get("ProviderOrder") == "ItemsThenLevel":
            return -items, -level, unit.uid
        return -level, -items, unit.uid

    return min(units, key=rank, default=None)


def open_bounty(player, round_id, rng, chooser=None):
    program = program_for(player.data)
    if program is None or not player.alive or strongest(player) is None:
        return None
    state = player.draven_bounty or BountyState()
    if state.choice is not None or state.last_combat == round_id:
        return None
    pools = program["Pools"]
    easy = [name for name in pools["Easy"]["Options"]
            if name != "Takedowns" or player.level < program["TakedownLevelBelow"]]
    options = (*rng.sample(easy, pools["Easy"]["Count"]),
               *rng.sample(pools["Hard"]["Options"], pools["Hard"]["Count"]))
    choice = options[0] if chooser is None else chooser(options)
    if choice not in options:
        raise ValueError("Bounty Seeker choice must be in the offered armory")
    player.draven_bounty = replace(state, choice=choice, options=options)
    return player.draven_bounty


def capture(player, round_id):
    state = player.draven_bounty
    if state is None or state.choice is None or state.last_combat == round_id:
        return None
    unit = strongest(player)
    return BountyIntent(player.player_id, round_id, state, unit.uid) if unit is not None else None


def _progress(result, participants, uid, metric, window, *, enemy_side):
    from engine.combat import EventKind

    if metric == "survive":
        return int(any(unit.uid == uid for unit in result.survivors))
    if metric == "casts":
        return sum(event.actor == uid for event in result.log.of_kind(EventKind.CAST))
    if metric == "attacks":
        return sum(event.actor == uid for event in result.log.of_kind(EventKind.ATTACK))
    deaths = result.log.of_kind(EventKind.DEATH)
    if metric == "kills":
        if enemy_side is None:
            return sum(event.target == uid and event.actor not in participants for event in deaths)
        return sum(
            event.target == uid and result.log.team_of(event.actor) == enemy_side
            for event in deaths
        )

    damage = Counter()
    last_hit = {}
    for event in result.log.of_kind(EventKind.DAMAGE):
        enemy = (result.log.team_of(event.target) == enemy_side if enemy_side is not None
                 else event.target not in participants)
        if not enemy or event.actor not in participants:
            continue
        admitted = event.detail.get("hp_lost", 0)
        if admitted > 0:
            damage[event.actor] += admitted
            if event.actor == uid:
                last_hit.setdefault(event.target, []).append(event.t)
    if metric == "takedowns":
        return sum(
            (result.log.team_of(event.actor) == enemy_side if enemy_side is not None
             else event.actor not in participants)
            and (event.target == uid or any(
                0 <= event.t - time <= window for time in last_hit.get(event.actor, ())
            ))
            for event in deaths
        )
    if metric == "most_damage":
        return int(uid == min(participants, key=lambda identity: (-damage[identity], identity)))
    if metric in ("damage", "single_combat"):
        return damage[uid]
    raise ValueError(f"unknown Bounty Seeker metric {metric!r}")


def _deliver(player, pool, rng, kind, amount):
    if kind == "gold":
        player.gold += amount
    elif kind == "xp":
        old_level, old_xp = player.level, player.xp
        player.grant_xp(amount)
        spent = sum(player.xp_to_next_level(level)
                    for level in range(old_level, player.level))
        return spent + player.xp - old_xp
    elif kind == "rerolls":
        player.free_rerolls += amount
    elif kind in ("champions4", "champions5"):
        candidates = pool.available_in_tier(4 if kind == "champions4" else 5)
        picks = rng.sample(candidates, min(amount, len(candidates)))
        return sum(player.grant_champion(identity, pool) is not None for identity in picks)
    elif kind in ("components", "completed_items", "bf_sword"):
        delivered = 0
        for _ in range(amount):
            if kind == "bf_sword":
                candidates = ["DA_Component_BFSword"]
            else:
                category = "component" if kind == "components" else "advanced"
                excluded = NON_STANDARD_COMPONENTS if kind == "components" else TACTICIAN_ITEMS
                candidates = sorted(item.id for item in player.data.items.values()
                                    if item.category == category and item.id not in excluded)
            legal = [identity for identity in candidates if player.can_add_item(identity)]
            if not legal:
                break
            player.add_item(rng.choice(legal) if kind != "bf_sword" else legal[0])
            delivered += 1
        return delivered
    else:
        raise ValueError(f"unknown Bounty Seeker reward {kind!r}")
    return amount


def settle(player, result, side, intent, pool, rng, *, queue_drop=None):
    if (intent is None or intent.owner != player.player_id or player.draven_bounty is not intent.state):
        return None
    if not any(p.uid == intent.draven_uid and p.team == side and p.champion_id == DRAVEN
               and not p.is_summon for p in result.participants):
        return None
    participants = {p.uid for p in result.participants if p.team == side and not p.is_summon}
    program = program_for(player.data)
    row = program["Bounties"][intent.state.choice]
    delta = _progress(
        result, participants, intent.draven_uid, row["Metric"], program["TakedownWindow"],
        enemy_side=1 - side if program.get("KillVictimScope") == "DeployedEnemy" else None,
    )
    progress = delta if row["Metric"] == "single_combat" else intent.state.progress + delta
    if progress < row["Goal"]:
        player.draven_bounty = replace(intent.state, progress=progress, last_combat=intent.round_id)
        return None
    drop = program.get("GoldDrop") if row["Reward"] == "gold" else row.get("Drop")
    delivered = (queue_drop(drop, row["Amount"]) if queue_drop is not None and drop is not None
                 else _deliver(player, pool, rng, row["Reward"], row["Amount"]))
    player.draven_bounty = BountyState(last_combat=intent.round_id)
    return {"bounty": intent.state.choice, "progress": progress, "reward": row["Reward"],
            "requested": row["Amount"], "delivered": delivered}
