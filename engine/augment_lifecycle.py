"""Owned augment effects that span planning, PvP settlement, and loot."""
import random
from dataclasses import replace

from engine.stats import StatBonuses, bonuses_from_params


def _rules(player):
    for augment in player.augments:
        if rule := augment.params.get("OwnedAugment"):
            yield augment.id, rule


def _state(player, identity, name):
    return player.trait_progress.get(f"augment:{identity}:{name}", 0)


def _set(player, identity, name, value):
    player.trait_progress[f"augment:{identity}:{name}"] = float(value)


def _rng(player, identity, event):
    return random.Random(f"{player.avatar_seed}:{player.player_id}:{identity}:{event}")


def _gift(player, pool, identity, event, *, gold=0, rerolls=0, items=(), random_items=(), champions=()):
    from engine.augment_programs import ChampionGrant, GrantSpec, _deliver

    gifts = tuple(ChampionGrant(value["cost"], value.get("star", 1), value.get("repeat"),
                                exclude_role=value.get("exclude_role"))
                  if isinstance(value, dict) or hasattr(value, "keys") else value
                  for value in champions)
    grant = GrantSpec(gold=gold, rerolls=rerolls, items=tuple(items),
                      random_items=tuple(random_items), champions=gifts)
    _deliver(player, grant, {"items_delivered": ()}, augment_id=identity,
             random_seed=f"{player.avatar_seed}:{player.player_id}:{identity}:{event}",
             pool=pool, skip_blocked_items=True)


def _choose_reward(player, pool, identity, event, rule):
    rng = _rng(player, identity, event)
    rewards = rule["roll"]
    if count := rule.get("dice"):
        total = sum(rng.randint(1, 6) for _ in range(count))
        index = (total - count) * len(rewards) // (count * 5 + 1)
    else:
        index = rng.randrange(len(rewards))
    _gift(player, pool, identity, event, **rewards[index])


def _gray_orbs(player, count):
    from engine.native_loot import _enqueue

    state = player.native_loot_state
    if state is None or not state.known:
        return
    policy = player.data.loot_rules
    stage = player.augment_round[0] if player.augment_round is not None else 2
    lookup = "DA_SilverOrb_Stage12" if stage < 3 else "DA_SilverOrb_Stage3Plus"
    key = next((key for key in policy.orbs if key.rsplit(".", 1)[-1] == lookup), None)
    if key is None:
        return
    for _ in range(count):
        state = _enqueue(state, key, tracked=False)
    player.native_loot_state = replace(state, revision=state.revision + 1)


def on_pick(player, augment, pool):
    from engine import board_transitions

    rule, identity = augment.params["OwnedAugment"], augment.id
    if dummy := rule.get("dummy_from_army"):
        _set(player, identity, "dummy_health",
             sum(unit.derived_stats().max_health for unit in player.all_units) * dummy["health"])
        _set(player, identity, "dummy_attack",
             sum(unit.derived_stats().attack_damage for unit in player.all_units) * dummy.get("attack", 0))
    if rule.get("clear"):
        board_transitions.commit_owned_transition(player, board_transitions.plan_owned_transition(
            player, "augment_clear", pool=pool, sale_credit=rule["clear"] == "sell"), pool)
    if rule.get("escrow"):
        _set(player, identity, "escrow", player.gold)
        player.gold = 0
    if rule.get("lock_shop"):
        player.shop.discard(pool)
        _set(player, identity, "shop_lock", rule["lock_shop"] + 1)
    if gift := rule.get("pick"):
        _gift(player, pool, identity, "pick", **gift)
    if rule.get("roll"):
        _choose_reward(player, pool, identity, "pick", rule)
    if count := rule.get("gray_orbs"):
        _gray_orbs(player, count)
    _preparation(player, identity, rule, increment=False)


def shop_locked(player):
    return any(rule.get("lock_shop") and _state(player, identity, "shop_lock") > 0
               for identity, rule in _rules(player))


def prepare_pick(player, augment, pool):
    from engine import board_transitions

    rule = augment.params["OwnedAugment"]
    if rule.get("clear"):
        board_transitions.plan_owned_transition(
            player, "augment_clear", pool=pool, sale_credit=rule["clear"] == "sell"
        )


def _preparation(player, identity, rule, *, increment=True):
    if rule.get("prepare"):
        for unit in player.all_units:
            key = unit.native_owned_actor_id if unit.native_owned_actor_id is not None else unit.uid
            name = f"prepared:{key}"
            steps = _state(player, identity, name)
            if steps == 0 or (increment and unit in player.bench_units and steps < 4):
                unit.add_permanent_bonuses(bonuses_from_params(rule["prepare"]))
                _set(player, identity, name, steps + 1)


def on_round_start(player, pool, round_id, alive):
    if not player.alive:
        return
    stage, number = round_id.stage, round_id.round
    for identity, rule in _rules(player):
        _preparation(player, identity, rule)
        if rule.get("lock_shop"):
            _set(player, identity, "shop_lock", max(0, _state(player, identity, "shop_lock") - 1))
        if rule.get("slice") and number in (1, 2) and not _state(player, identity, "slice_done"):
            cost = min(5, max(1, stage - 1))
            _gift(player, pool, identity, (stage, number), champions=[cost])
            if cost == 5:
                _set(player, identity, "slice_done", 1)
        if number == 1 and (limit := rule.get("repeat_stages")):
            used = _state(player, identity, "stages")
            if used < limit:
                _choose_reward(player, pool, identity, (stage, number), rule)
                _set(player, identity, "stages", used + 1)
        if (pilfer := rule.get("pilfer")) and (target := int(_state(player, identity, "victim"))):
            catalog = sorted(player.data.pool_champion_ids)
            _set(player, identity, "victim", 0)
            if 0 < target <= len(catalog):
                champion_id = catalog[target - 1]
                if player.grant_champion(champion_id, pool) is not None:
                    total = _state(player, identity, "pilfer_total")
                    earned = total + player.data.champions[champion_id].cost
                    _set(player, identity, "pilfer_total", earned)
                    if total < pilfer <= earned:
                        _gift(player, pool, identity, (stage, number), items=["DA_ThiefsGloves"])
        if (protagonist := rule.get("protagonist")) and _state(player, identity, "rounds") >= 3:
            _gift(player, pool, identity, (stage, number), champions=[{"cost": protagonist, "repeat": identity}])
        if rule.get("scoreboard"):
            ordered = sorted(alive, key=lambda p: (-p.hp, p.player_id))
            leader = player in ordered[:4]
            _set(player, identity, "leader", int(leader))
            if not leader:
                _set(player, identity, "powers", _state(player, identity, "powers") + 1)
        if rule.get("treasure") and number == 1 and stage <= 6:
            _set(player, identity, "chests", _state(player, identity, "chests") + 1)
        if rule.get("golden_quest"):
            check_wealth(player, pool)
        _set(player, identity, "rounds", _state(player, identity, "rounds") + 1)


def check_wealth(player, pool):
    if not player.alive or pool is None:
        return
    for identity, rule in _rules(player):
        target = rule.get("golden_quest")
        if target is None or player.gold < target or _state(player, identity, "wealth"):
            continue
        _set(player, identity, "wealth", 1)
        _gift(player, pool, identity, "wealth", champions=[{"cost": 5, "star": 2}],
              random_items=["advanced", "advanced"])


def on_income(player, interest):
    if player.alive:
        for identity, rule in _rules(player):
            if amount := rule.get("interest_health"):
                _set(player, identity, "interest_health", amount * interest + _state(player, identity, "interest_health"))


def on_paid_reroll(player, paid):
    for identity, rule in _rules(player):
        if (price := rule.get("treasure")) and paid:
            spent = _state(player, identity, "treasure_spend") + paid
            chests = _state(player, identity, "chests")
            if spent >= price and chests and player.can_add_item("DA_LuckyItemChest"):
                player.add_item("DA_LuckyItemChest")
                chests -= 1
                spent -= price
                _set(player, identity, "chests", chests)
            _set(player, identity, "treasure_spend", spent)


def bonus_stats(player):
    result = StatBonuses()
    for identity, rule in _rules(player):
        if rule.get("interest_health"):
            result.add("health", _state(player, identity, "interest_health"))
        if rule.get("scoreboard"):
            stacks = _state(player, identity, "powers")
            result.add("attack_damage_pct", .015 * stacks)
            result.add("ability_power", 1.5 * stacks)
            result.add("health_multiplier", .1 * _state(player, identity, "leader"))
    return result


def combat_state(player):
    return {identity: {"combats": int(_state(player, identity, "combats")),
                       "bench": sum(v is not None for v in player.bench[-3:]),
                       "dummy_health": _state(player, identity, "dummy_health"),
                       "dummy_attack": _state(player, identity, "dummy_attack")}
            for identity, _ in _rules(player)}


def on_combat(player, pool, result, side, round_id):
    from engine.combat import EventKind

    if not player.alive or not any(True for _ in _rules(player)) or result.log is None:
        return
    participants = {p.uid: p for p in result.participants if not p.is_summon}
    events = [e for e in result.log.events if e.kind is EventKind.DEATH]
    fallen = {e.actor for e in events if e.actor in participants and participants[e.actor].team == side}
    enemies = [participants[e.actor].champion_id for e in events
               if e.actor in participants and participants[e.actor].team != side
               and e.target in participants and participants[e.target].team == side]
    for identity, rule in _rules(player):
        combats = _state(player, identity, "combats") + 1
        _set(player, identity, "combats", combats)
        if (escrow := rule.get("escrow")) and combats == escrow["rounds"]:
            player.gold += int(_state(player, identity, "escrow")) + escrow["bonus"]
        if rule.get("pilfer"):
            catalog = sorted(player.data.pool_champion_ids)
            if enemies and enemies[0] in catalog:
                _set(player, identity, "victim", catalog.index(enemies[0]) + 1)
        if limit := rule.get("solo"):
            if combats <= limit:
                player.grant_xp(len(enemies))
            if combats == limit:
                _gift(player, pool, identity, (round_id.stage, round_id.round), random_items=["component", "component"])
        if requirement := rule.get("death_reward"):
            deaths = _state(player, identity, "deaths") + len(fallen)
            paid = int(_state(player, identity, "death_paid"))
            while paid < 3 and deaths >= requirement * (paid + 1):
                _gift(player, pool, identity, f"death:{paid}", random_items=["component"])
                paid += 1
            _set(player, identity, "deaths", deaths)
            _set(player, identity, "death_paid", paid)
    check_wealth(player, pool)


def on_elimination(players, eliminated):
    from engine.items import generated_item_eligible

    if not any(rule.get("tomb") for player in players if player.alive for _, rule in _rules(player)):
        return
    items = sorted({item.id for item in (*eliminated.item_bag,
                  *(item for unit in eliminated.all_units for item in unit.owned_items))
                    if generated_item_eligible(item)})
    for player in players:
        if not player.alive:
            continue
        for identity, rule in _rules(player):
            used = int(_state(player, identity, "eliminations"))
            if not rule.get("tomb") or used >= rule["tomb"]:
                continue
            options = [item for item in items if player.can_add_item(item)]
            if options:
                player.add_item(_rng(player, identity, used).choice(options))
            _set(player, identity, "eliminations", used + 1)


def on_orbs_collected(player, count):
    if not count:
        return
    for identity, rule in _rules(player):
        if chance := rule.get("bonus_gray"):
            rolls = int(_state(player, identity, "orbs"))
            rng = _rng(player, identity, rolls)
            _set(player, identity, "orbs", rolls + count)
            if awards := sum(rng.random() < chance for _ in range(count)):
                _gray_orbs(player, awards)
