"""Data-driven owned augment grants and lifecycle fences (doc 99 entry 161.43).

Descriptors are immutable definitions; only PlayerState owns progress. Missing
imported history stays unknown and cannot authorize finite or on-pick rewards.
"""
from __future__ import annotations

import logging
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

EFFECT_ID = 'augment_grant_program'
EVENTS = frozenset({'pick', 'round_start', 'stage_start', 'level_reached', 'player_combat_end', 'wisp_purchase'})
ROUND_KINDS = frozenset({'pve', 'carousel', 'player_combat'})
ITEM_POOLS = frozenset({'component', 'advanced', 'emblem', 'radiant', 'artifact'})
log = logging.getLogger(__name__)
_reported_unknown: set[str] = set()
_COMPONENT_RECIPE = 'crafted_from:'


@dataclass(frozen=True)
class ChampionGrant:
    cost: int
    star: int
    repeat_group: str | None = None
    role: str | None = None
    exclude_role: str | None = None


@dataclass(frozen=True)
class GrantSpec:
    gold: int = 0
    xp: int = 0
    rerolls: int = 0
    health: int = 0
    max_health: int = 0
    health_cost: int = 0
    reset_health: int = 0
    artifact_anvils: int = 0
    growth: tuple[tuple[str, float], ...] = ()
    items: tuple[str, ...] = ()
    random_items: tuple[str, ...] = ()
    champions: tuple[str | int | ChampionGrant, ...] = ()


@dataclass(frozen=True)
class ProgramStep:
    event: str
    grants: GrantSpec
    limit: int | None = None
    level: int | None = None
    condition: str | None = None
    exclude_round_kinds: tuple[str, ...] = ()
    delay: int = 0
    bonus_on_win: bool = False
    health_below: int | None = None


@dataclass(frozen=True)
class AugmentProgramProgress:
    known: bool
    step_uses: tuple[int, ...]
    picked: bool | None = None
    last_round: tuple[int, int] | None = None
    last_stage: int | None = None
    last_player_combat: tuple[int, int] | None = None


@dataclass(frozen=True)
class GrantDelivery:
    gold_delta: int = 0
    rerolls_delta: int = 0
    xp_requested: int = 0
    xp_call_attempted: bool = False
    xp_call_completed: bool = False
    xp_state_before: tuple[int, int] | None = None
    xp_state_after: tuple[int, int] | None = None
    items_requested: tuple[str, ...] = ()
    items_delivered: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProgramReceipt:
    augment_id: str
    step_index: int
    event: str
    trigger: str
    round_id: tuple[int, int] | None
    eligible: bool
    reason: str
    delivery: GrantDelivery


def publish_receipt(receipt: ProgramReceipt) -> ProgramReceipt:
    """Dynamic identity seam for probe accounting; never attached to an owner."""
    return receipt


def _integer(value, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f'expected integer >= {minimum}, got {value!r}')
    return value


def _sequence(value):
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ValueError('expected a descriptor sequence')
    return value


def _champion_grant(value, data):
    if type(value) is int and 1 <= value <= 5:
        return value
    if isinstance(value, str) and value and (data is None or value in data.champions):
        return value
    if not isinstance(value, Mapping) or value.keys() - {'cost', 'star', 'repeat_group', 'role', 'exclude_role'}:
        raise ValueError('invalid champion grant')
    cost, star = value.get('cost'), value.get('star', 1)
    if type(cost) is not int or not 1 <= cost <= 5 or type(star) is not int or not 1 <= star <= 3:
        raise ValueError('champion grants require a valid cost and star level')
    filters = {key: value[key] for key in ('repeat_group', 'role', 'exclude_role') if key in value}
    if any(not isinstance(entry, str) or not entry for entry in filters.values()):
        raise ValueError('champion grant filters must be nonempty strings')
    if filters.get('role') == filters.get('exclude_role') and 'role' in filters:
        raise ValueError('champion grant role filters conflict')
    return ChampionGrant(cost, star, **filters)


def _valid_item_pool(kind, data):
    if not isinstance(kind, str):
        return False
    if kind in ITEM_POOLS:
        return True
    if not kind.startswith(_COMPONENT_RECIPE):
        return False
    component = kind.removeprefix(_COMPONENT_RECIPE)
    return bool(component) and (data is None or (component in data.items and data.items[component].is_component))


def compile_program(augment, data=None) -> tuple[ProgramStep, ...]:
    """Validate authored shape and optionally canonical item references."""
    if augment.effect_id != EFFECT_ID:
        return ()
    raw = _sequence(augment.params.get('GrantProgram'))
    if not raw:
        raise ValueError('GrantProgram must contain at least one step')
    steps = []
    for row in raw:
        if not isinstance(row, Mapping) or set(row) - {'event', 'grants', 'limit', 'level', 'condition', 'exclude_round_kinds', 'delay', 'bonus_on_win', 'health_below'}:
            raise ValueError('invalid program step fields')
        event = row.get('event')
        if not isinstance(event, str) or event not in EVENTS:
            raise ValueError('unknown program event')
        grants = row.get('grants')
        resource_keys = ('gold', 'xp', 'rerolls', 'health', 'max_health', 'health_cost', 'reset_health', 'artifact_anvils')
        if not isinstance(grants, Mapping) or set(grants) - {*resource_keys, 'growth', 'items', 'random_items', 'champions'}:
            raise ValueError('invalid program grants')
        amounts = {key: _integer(grants.get(key, 0)) for key in resource_keys}
        raw_growth = grants.get('growth', {})
        from engine.stats import bonuses_from_params

        if not isinstance(raw_growth, Mapping):
            raise ValueError('growth requires a stat mapping')
        growth = bonuses_from_params(raw_growth).values
        if growth.keys() != raw_growth.keys():
            raise ValueError('growth references an unknown stat')
        items = tuple(_sequence(grants.get('items', ())))
        if any(not isinstance(item, str) or not item for item in items):
            raise ValueError('item grants require canonical string IDs')
        if data is not None and any(item not in data.items for item in items):
            raise ValueError('program references an unknown canonical item')
        random_items = tuple(_sequence(grants.get('random_items', ())))
        if any(not _valid_item_pool(kind, data) for kind in random_items):
            raise ValueError('unknown random item pool')
        champions = tuple(_champion_grant(unit, data) for unit in _sequence(grants.get('champions', ())))
        if champions and event == 'level_reached':
            raise ValueError('level grants do not have a shared pool')
        if not any(amounts.values()) and not (items or random_items or champions or growth):
            raise ValueError('program step must grant a resource')
        limit = row.get('limit')
        if limit is not None:
            _integer(limit, minimum=1)
        level = row.get('level')
        if event == 'level_reached':
            _integer(level, minimum=1)
            if limit != 1:
                raise ValueError('level rewards must have a one-use limit')
        elif level is not None:
            raise ValueError('level applies only to level_reached')
        condition = row.get('condition')
        if condition is not None and (not isinstance(condition, str) or event != 'player_combat_end' or condition not in {'won', 'lost', 'not_won', 'bench_empty', 'bench_full', 'item_bag_empty'}):
            raise ValueError('invalid combat condition')
        exclusions = tuple(_sequence(row.get('exclude_round_kinds', ())))
        if any(not isinstance(kind, str) or kind not in ROUND_KINDS for kind in exclusions) or (exclusions and event != 'round_start'):
            raise ValueError('invalid round-kind exclusion')
        delay = _integer(row.get('delay', 0))
        if delay and event not in {'round_start', 'stage_start', 'player_combat_end'}:
            raise ValueError('delay requires a repeated event')
        bonus_on_win = row.get('bonus_on_win', False)
        if type(bonus_on_win) is not bool or (bonus_on_win and (event != 'round_start' or not delay)):
            raise ValueError('win acceleration requires a delayed round event')
        health_below = row.get('health_below')
        if health_below is not None:
            _integer(health_below, minimum=1)
            if event != 'player_combat_end':
                raise ValueError('held health threshold requires a combat result')
        spec = GrantSpec(**amounts, growth=tuple(growth.items()), items=items,
                         random_items=random_items, champions=champions)
        steps.append(ProgramStep(event, spec, limit, level, condition, exclusions, delay,
                                 bonus_on_win, health_below))
    return tuple(steps)


def _round_id(value):
    if hasattr(value, 'stage') and hasattr(value, 'round'):
        value = (value.stage, value.round)
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError('round must be a stage/round tuple')
    return tuple(_integer(n, minimum=1) for n in value)


def validate_progress(augment, record) -> None:
    """Pure codec validator; invalid or inferred history raises ValueError."""
    steps = compile_program(augment)
    if not isinstance(record, AugmentProgramProgress) or type(record.known) is not bool:
        raise ValueError('progress requires an explicit known boolean')
    if not steps or not isinstance(record.step_uses, tuple) or len(record.step_uses) != len(steps):
        raise ValueError('progress step count differs from its definition')
    for used, step in zip(record.step_uses, steps, strict=True):
        _integer(used)
        maximum = 1 if step.event == 'pick' else step.limit
        if maximum is not None and used > maximum + step.delay:
            raise ValueError('progress exceeds the authored use limit')
    if record.picked is not None and type(record.picked) is not bool:
        raise ValueError('invalid picked marker')
    for marker in (record.last_round, record.last_player_combat):
        if marker is not None:
            _round_id(marker)
    if record.last_stage is not None:
        _integer(record.last_stage, minimum=1)


def _state(player, augment, steps):
    record = player.augment_progress.get(augment.id)
    if record is None:
        record = AugmentProgramProgress(False, (0,) * len(steps))
        player.augment_progress[augment.id] = record
    else:
        validate_progress(augment, record)
    return record


def _programs(player):
    for augment in tuple(player.augments):
        if augment.effect_id == EFFECT_ID:
            yield augment, compile_program(augment, player.data)


def _context_round(player):
    return None if player.augment_round is None else player.augment_round[:2]


def _item_candidates(data, kind):
    from engine.items import generated_item_eligible

    for item in data.items.values():
        if kind == 'advanced':
            eligible = generated_item_eligible(item)
        elif kind.startswith(_COMPONENT_RECIPE):
            eligible = generated_item_eligible(item) and kind.removeprefix(_COMPONENT_RECIPE) in item.recipe
        elif kind == 'radiant':
            eligible = item.radiant_version_of is not None
        elif kind == 'component':
            eligible = item.is_component and not any(
                item.id in capacity.recipe for capacity in data.items.values()
                if capacity.params.get('MaxArmySizeIncrease')
            )
        else:
            eligible = item.category == kind
        if eligible:
            yield item.id


def _champion_choices(player, pool, request, rng, augment_id):
    if isinstance(request, str):
        return [request], 1
    if type(request) is int:
        available = pool.available_in_tier(request)
        rng.shuffle(available)
        return available, 1
    candidates = sorted(
        identity for identity in player.data.pool_champion_ids
        if (champion := player.data.champions[identity]).cost == request.cost
        and (request.role is None or champion.role == request.role)
        and (request.exclude_role is None or champion.role != request.exclude_role)
    )
    if request.repeat_group is not None and candidates:
        selection = random.Random(
            f'{player.avatar_seed}:{player.player_id}:{augment_id}:{request.repeat_group}'
        )
        return [selection.choice(candidates)], request.star
    rng.shuffle(candidates)
    return candidates, request.star


def _deliver(player, grants, delivery, *, augment_id, random_seed, pool, skip_blocked_items):
    # Operation deltas are recorded before nested XP dispatch; net owner deltas
    # would misattribute a level reward to its outer XP-only grant.
    before = player.gold
    player.gold += grants.gold
    delivery['gold_delta'] = player.gold - before
    before = player.free_rerolls
    player.free_rerolls += grants.rerolls
    delivery['rerolls_delta'] = player.free_rerolls - before
    rng = random.Random(random_seed) if grants.random_items or grants.champions else None
    random_items = []
    for kind in grants.random_items:
        candidates = sorted(_item_candidates(player.data, kind))
        if candidates:
            random_items.append(rng.choice(candidates))
    delivery['items_requested'] = (*grants.items, *random_items)
    for item in delivery['items_requested']:
        if not skip_blocked_items or player.can_add_item(item):
            player.add_item(item)
            delivery['items_delivered'] += (item,)
    if pool is not None:
        for request in grants.champions:
            candidates, star = _champion_choices(player, pool, request, rng, augment_id)
            for identity in candidates:
                if star > 1:
                    granted = player.grant_champion(identity, pool, star_level=star)
                else:
                    granted = player.grant_champion(identity, pool)
                if granted is not None:
                    break
    if grants.health_cost:
        player.take_damage(min(grants.health_cost, player.hp - 1))
    if grants.max_health and player.native_max_hp is not None:
        player.apply_native_max_health_delta(grants.max_health)
    if grants.reset_health and player.native_max_hp is not None:
        player.native_max_hp = player.hp = grants.reset_health
    for ordinal in range(grants.artifact_anvils):
        _grant_artifact_anvil(player, f'augment-anvil:{random_seed}:{ordinal}')
    if grants.health:
        player.gain_hp(grants.health)
    if grants.xp:
        delivery['xp_call_attempted'] = True
        delivery['xp_state_before'] = (player.level, player.xp)
        try:
            player.grant_xp(grants.xp)
            delivery['xp_call_completed'] = True
        finally:
            delivery['xp_state_after'] = (player.level, player.xp)


def _grant_artifact_anvil(player, receipt):
    from engine.native_armory import collect_key_orb, mint_key_orb
    from engine.native_inventory import allocate_owned_actor_id

    state = player.native_armory_state
    rules = player.data.native_armories
    if rules is None or state is None or not state.known or receipt in state.receipts:
        return
    key = allocate_owned_actor_id()
    minted = mint_key_orb(state, key_uid=key, owner_army_uid=player.player_id,
                          source_uid=key, grant_receipt_uid=receipt)
    player.native_armory_state = collect_key_orb(
        minted, rules, key_uid=key, owner_army_uid=player.player_id,
        occupied_bench_slots={index for index, unit in enumerate(player.bench) if unit is not None},
        operation_uid=f'{receipt}:pickup',
    )


def _dispatch(player, augment, steps, event, *, trigger=None, round_id=None,
              round_kind=None, won=False, lost=False, bench_empty=False, old_level=None,
              new_level=None, skip_reason=None, pool=None):
    receipts = []
    for index, step in enumerate(steps):
        if step.event != event and not (step.bonus_on_win and event == 'player_combat_end' and won):
            continue
        record = _state(player, augment, steps)
        reason = skip_reason
        if reason is None and not player.alive:
            reason = 'owner_dead'
        if reason is None and not record.known and (event == 'pick' or step.limit is not None or step.delay):
            reason = 'unknown_history'
            if augment.id not in _reported_unknown:
                _reported_unknown.add(augment.id)
                log.warning('augment %r has unknown imported history; finite/pick rewards skipped', augment.id)
        maximum = 1 if event == 'pick' else step.limit
        if reason is None and maximum is not None and record.step_uses[index] >= maximum + step.delay:
            reason = 'limit_exhausted'
        if reason is None and event == 'level_reached':
            reached = new_level >= step.level and (old_level is None or old_level < step.level)
            if not reached:
                reason = 'level_not_reached'
        if reason is None and round_kind in step.exclude_round_kinds:
            reason = 'excluded_round_kind'
        conditions = {
            'won': won, 'lost': lost, 'not_won': not won, 'bench_empty': bench_empty,
            'bench_full': not player.free_bench_slots,
            'item_bag_empty': all(item.category == 'consumable' for item in player.item_bag),
        }
        if reason is None and step.condition is not None and not conditions[step.condition]:
            reason = 'condition_failed'
        if reason is None and step.health_below is not None and player.hp >= step.health_below:
            reason = 'health_threshold_not_met'
        delivery = dict(gold_delta=0, rerolls_delta=0, xp_requested=0,
                        xp_call_attempted=False, xp_call_completed=False,
                        xp_state_before=None, xp_state_after=None,
                        items_requested=(), items_delivered=())
        if reason is None:
            uses = list(record.step_uses)
            uses[index] += 1
            player.augment_progress[augment.id] = replace(record, step_uses=tuple(uses))
            if uses[index] <= step.delay:
                reason = 'waiting_for_event_count'
            else:
                delivery['xp_requested'] = step.grants.xp
                seed = f'{player.avatar_seed}:{player.player_id}:{augment.id}:{index}:{uses[index]}'
                try:
                    _deliver(player, step.grants, delivery, augment_id=augment.id, random_seed=seed, pool=pool,
                             skip_blocked_items=bool(augment.params.get('SkipBlockedGrantItems')))
                except Exception:
                    publish_receipt(ProgramReceipt(augment.id, index, event, trigger or event,
                                                  round_id, True, 'grant_error', GrantDelivery(**delivery)))
                    raise
        receipt = ProgramReceipt(augment.id, index, event, trigger or event, round_id,
                                 reason is None, reason or 'delivered', GrantDelivery(**delivery))
        receipts.append(publish_receipt(receipt))
    return tuple(receipts)


def apply_on_pick(player, augment, pool=None):
    """Initialize known progress only for a real new pick, before any grants."""
    steps = compile_program(augment, player.data)
    previous = player.augment_progress.get(augment.id)
    duplicate = previous is not None and previous.picked is True
    current = _context_round(player)
    if not duplicate:
        player.augment_progress[augment.id] = AugmentProgramProgress(
            True, (0,) * len(steps), True, current,
            None if current is None else current[0])
    reason = 'duplicate' if duplicate else None
    receipts = _dispatch(player, augment, steps, 'pick', round_id=current, skip_reason=reason, pool=pool)
    receipts += _dispatch(player, augment, steps, 'level_reached', trigger='pick_level_catchup',
                          round_id=current, new_level=player.level, skip_reason=reason)
    return receipts


def apply_round_start(player, round_id, round_kind, *, pool=None):
    """Real seat setup, once per round; current context also precedes a pick."""
    current = _round_id(round_id)
    if round_kind not in ROUND_KINDS:
        raise ValueError('invalid round kind')
    player.augment_round = (*current, round_kind)
    receipts = ()
    for augment, steps in _programs(player):
        record = _state(player, augment, steps)
        duplicate = record.last_round == current
        future_stage = current[1] == 1 and record.last_stage != current[0]
        player.augment_progress[augment.id] = replace(
            record, last_round=current,
            last_stage=current[0] if future_stage else record.last_stage)
        if current[1] == 1:
            receipts += _dispatch(player, augment, steps, 'stage_start', round_id=current,
                                  skip_reason='duplicate' if duplicate or not future_stage else None, pool=pool)
        receipts += _dispatch(player, augment, steps, 'round_start', round_id=current,
                              round_kind=round_kind, skip_reason='duplicate' if duplicate else None, pool=pool)
    return receipts


def apply_level_reached(player, old_level, new_level):
    receipts = ()
    for augment, steps in _programs(player):
        receipts += _dispatch(player, augment, steps, 'level_reached', trigger='level_crossing',
                              round_id=_context_round(player), old_level=old_level, new_level=new_level)
    return receipts


def apply_player_combat_end(player, round_id, *, won, bench_empty, pool=None, lost=False):
    """Match authenticates owner and result; this fence survives state copying."""
    current = _round_id(round_id)
    receipts = ()
    for augment, steps in _programs(player):
        record = _state(player, augment, steps)
        duplicate = record.last_player_combat == current
        player.augment_progress[augment.id] = replace(record, last_player_combat=current)
        receipts += _dispatch(player, augment, steps, 'player_combat_end', round_id=current,
                              won=won, lost=lost, bench_empty=bench_empty,
                              skip_reason='duplicate' if duplicate else None, pool=pool)
    return receipts


def apply_wisp_purchase(player, receipt, pool):
    """The shop calls this only for a committed purchase with consumed authority."""
    for augment, steps in _programs(player):
        if any(step.event == 'wisp_purchase' for step in steps):
            _dispatch(player, augment, steps, 'wisp_purchase', round_id=receipt.round_id, pool=pool)
        trait = augment.params.get('WispChampionTrait')
        if not trait:
            continue
        candidates = [champion for champion in player.data.champions.values()
                      if champion.id in player.data.pool_champion_ids and trait in champion.traits]
        rng = random.Random(f'{player.avatar_seed}:{player.player_id}:{augment.id}:{receipt.offer_token}')
        rng.shuffle(candidates)
        candidates.sort(key=lambda champion: abs(champion.cost - receipt.price_gold))
        for champion in candidates:
            if player.grant_champion(champion.id, pool) is not None:
                break
