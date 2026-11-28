"""Data-driven owned augment grants and lifecycle fences (doc 99 entry 161.43).

Descriptors are immutable definitions; only PlayerState owns progress. Missing
imported history stays unknown and cannot authorize finite or on-pick rewards.
"""
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

EFFECT_ID = 'augment_grant_program'
EVENTS = frozenset({'pick', 'round_start', 'stage_start', 'level_reached', 'player_combat_end'})
ROUND_KINDS = frozenset({'pve', 'carousel', 'player_combat'})
log = logging.getLogger(__name__)
_reported_unknown: set[str] = set()


@dataclass(frozen=True)
class GrantSpec:
    gold: int = 0
    xp: int = 0
    rerolls: int = 0
    items: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProgramStep:
    event: str
    grants: GrantSpec
    limit: int | None = None
    level: int | None = None
    condition: str | None = None
    exclude_round_kinds: tuple[str, ...] = ()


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


def compile_program(augment, data=None) -> tuple[ProgramStep, ...]:
    """Validate authored shape and optionally canonical item references."""
    if augment.effect_id != EFFECT_ID:
        return ()
    raw = _sequence(augment.params.get('GrantProgram'))
    if not raw:
        raise ValueError('GrantProgram must contain at least one step')
    steps = []
    for row in raw:
        if not isinstance(row, Mapping) or set(row) - {'event', 'grants', 'limit', 'level', 'condition', 'exclude_round_kinds'}:
            raise ValueError('invalid program step fields')
        event = row.get('event')
        if not isinstance(event, str) or event not in EVENTS:
            raise ValueError('unknown program event')
        grants = row.get('grants')
        if not isinstance(grants, Mapping) or set(grants) - {'gold', 'xp', 'rerolls', 'items'}:
            raise ValueError('invalid program grants')
        amounts = {key: _integer(grants.get(key, 0)) for key in ('gold', 'xp', 'rerolls')}
        items = tuple(_sequence(grants.get('items', ())))
        if any(not isinstance(item, str) or not item for item in items):
            raise ValueError('item grants require canonical string IDs')
        if data is not None and any(item not in data.items for item in items):
            raise ValueError('program references an unknown canonical item')
        if not any(amounts.values()) and not items:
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
        if condition is not None and (not isinstance(condition, str) or event != 'player_combat_end' or condition not in {'won', 'not_won', 'bench_empty'}):
            raise ValueError('invalid combat condition')
        exclusions = tuple(_sequence(row.get('exclude_round_kinds', ())))
        if any(not isinstance(kind, str) or kind not in ROUND_KINDS for kind in exclusions) or (exclusions and event != 'round_start'):
            raise ValueError('invalid round-kind exclusion')
        steps.append(ProgramStep(event, GrantSpec(**amounts, items=items), limit, level, condition, exclusions))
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
        if maximum is not None and used > maximum:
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


def _deliver(player, grants, delivery):
    # Operation deltas are recorded before nested XP dispatch; net owner deltas
    # would misattribute a level reward to its outer XP-only grant.
    before = player.gold
    player.gold += grants.gold
    delivery['gold_delta'] = player.gold - before
    before = player.free_rerolls
    player.free_rerolls += grants.rerolls
    delivery['rerolls_delta'] = player.free_rerolls - before
    for item in grants.items:
        player.add_item(item)
        delivery['items_delivered'] += (item,)
    if grants.xp:
        delivery['xp_call_attempted'] = True
        delivery['xp_state_before'] = (player.level, player.xp)
        try:
            player.grant_xp(grants.xp)
            delivery['xp_call_completed'] = True
        finally:
            delivery['xp_state_after'] = (player.level, player.xp)


def _dispatch(player, augment, steps, event, *, trigger=None, round_id=None,
              round_kind=None, won=False, bench_empty=False, old_level=None,
              new_level=None, skip_reason=None):
    receipts = []
    for index, step in enumerate(steps):
        if step.event != event:
            continue
        record = _state(player, augment, steps)
        reason = skip_reason
        if reason is None and not player.alive:
            reason = 'owner_dead'
        if reason is None and not record.known and (event == 'pick' or step.limit is not None):
            reason = 'unknown_history'
            if augment.id not in _reported_unknown:
                _reported_unknown.add(augment.id)
                log.warning('augment %r has unknown imported history; finite/pick rewards skipped', augment.id)
        maximum = 1 if event == 'pick' else step.limit
        if reason is None and maximum is not None and record.step_uses[index] >= maximum:
            reason = 'limit_exhausted'
        if reason is None and event == 'level_reached':
            reached = new_level >= step.level and (old_level is None or old_level < step.level)
            if not reached:
                reason = 'level_not_reached'
        if reason is None and round_kind in step.exclude_round_kinds:
            reason = 'excluded_round_kind'
        conditions = {'won': won, 'not_won': not won, 'bench_empty': bench_empty}
        if reason is None and step.condition is not None and not conditions[step.condition]:
            reason = 'condition_failed'
        delivery = dict(gold_delta=0, rerolls_delta=0, xp_requested=0,
                        xp_call_attempted=False, xp_call_completed=False,
                        xp_state_before=None, xp_state_after=None,
                        items_requested=(), items_delivered=())
        if reason is None:
            uses = list(record.step_uses)
            uses[index] += 1
            player.augment_progress[augment.id] = replace(record, step_uses=tuple(uses))
            delivery['xp_requested'] = step.grants.xp
            delivery['items_requested'] = step.grants.items
            try:
                _deliver(player, step.grants, delivery)
            except Exception:
                publish_receipt(ProgramReceipt(augment.id, index, event, trigger or event,
                                              round_id, True, 'grant_error', GrantDelivery(**delivery)))
                raise
        receipt = ProgramReceipt(augment.id, index, event, trigger or event, round_id,
                                 reason is None, reason or 'delivered', GrantDelivery(**delivery))
        receipts.append(publish_receipt(receipt))
    return tuple(receipts)


def apply_on_pick(player, augment):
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
    receipts = _dispatch(player, augment, steps, 'pick', round_id=current, skip_reason=reason)
    receipts += _dispatch(player, augment, steps, 'level_reached', trigger='pick_level_catchup',
                          round_id=current, new_level=player.level, skip_reason=reason)
    return receipts


def apply_round_start(player, round_id, round_kind):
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
                                  skip_reason='duplicate' if duplicate or not future_stage else None)
        receipts += _dispatch(player, augment, steps, 'round_start', round_id=current,
                              round_kind=round_kind, skip_reason='duplicate' if duplicate else None)
    return receipts


def apply_level_reached(player, old_level, new_level):
    receipts = ()
    for augment, steps in _programs(player):
        receipts += _dispatch(player, augment, steps, 'level_reached', trigger='level_crossing',
                              round_id=_context_round(player), old_level=old_level, new_level=new_level)
    return receipts


def apply_player_combat_end(player, round_id, *, won, bench_empty):
    """Match authenticates owner and result; this fence survives state copying."""
    current = _round_id(round_id)
    receipts = ()
    for augment, steps in _programs(player):
        record = _state(player, augment, steps)
        duplicate = record.last_player_combat == current
        player.augment_progress[augment.id] = replace(record, last_player_combat=current)
        receipts += _dispatch(player, augment, steps, 'player_combat_end', round_id=current,
                              won=won, bench_empty=bench_empty,
                              skip_reason='duplicate' if duplicate else None)
    return receipts
