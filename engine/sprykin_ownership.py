"""Owned Rider choices with UID runtime identity and SLOT-only transport.

Selection defaults belong to combat planning, not owned history. Imported
unknown history stays unknown. Only explicit legitimate inventory transitions
may call pruning; incoming contradictory actions/snapshots always reject.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from engine.fae import FaeDeployment
from engine.hexgrid import Board, Hex
from engine.sprykin_capabilities import (
    AUGMENT,
    TRAIT,
    SprykinContext,
    validate_sprykin_capability,
)
from engine.traits import active_traits, unit_traits

_PLANNING_SLOTS = frozenset(Board().half_board_hexes(0))


def _require(condition, message):
    if not condition:
        raise ValueError('Sprykin ownership: ' + message)


@dataclass(frozen=True)
class SprykinRiderState:
    history_known: bool
    ordinary_uid: int | None = None
    augment_uid: int | None = None


@dataclass(frozen=True)
class SprykinChoicePlan:
    player: object
    before: SprykinRiderState
    after: SprykinRiderState
    mode: str
    unit: object


def native_enabled(data):
    trait = data.traits.get(TRAIT)
    if trait is None:
        return False
    capabilities = [validate_sprykin_capability(bp.params) for bp in trait.breakpoints]
    present = [value is not None for value in capabilities]
    _require(not any(present) or all(present), 'mixed native/legacy breakpoints')
    return any(present)


def enabled(data):
    """Data capability alias for transport/observation callers."""
    return native_enabled(data)


def initial_state(data, *, history_known=True):
    _require(type(history_known) is bool, 'history flag must be boolean')
    return SprykinRiderState(history_known) if native_enabled(data) else None


def _structural(state):
    _require(type(state) is SprykinRiderState, 'typed owned state required')
    _require(type(state.history_known) is bool, 'history flag must be boolean')
    for uid in (state.ordinary_uid, state.augment_uid):
        _require(uid is None or type(uid) is int and uid >= 0, 'selection UID must be an integer')
    _require(state.history_known or state.ordinary_uid is None and state.augment_uid is None,
             'unknown history cannot carry explicit selections')
    _require(state.ordinary_uid is None or state.ordinary_uid != state.augment_uid,
             'ordinary and augment cannot share a Rider')
    return state


def _board_index(board):
    _require(isinstance(board, Mapping), 'actual board mapping required')
    indexed = {}
    for slot, unit in board.items():
        _require(type(slot) is Hex and type(slot.q) is int and type(slot.r) is int
                 and slot in _PLANNING_SLOTS,
                 'typed integral board slot required')
        uid = getattr(unit, 'uid', None)
        _require(type(uid) is int and uid >= 0 and uid not in indexed,
                 'board UIDs must be unique integers')
        champion = getattr(unit, 'champion', None)
        _require(champion is not None
                 and isinstance(getattr(champion, 'traits', None), (tuple, list))
                 and isinstance(getattr(champion, 'trait_contributions', None), Mapping)
                 and isinstance(getattr(champion, 'id', None), str) and bool(champion.id)
                 and isinstance(getattr(unit, 'items', None), (tuple, list)),
                 'board value lacks owned definition')
        indexed[uid] = (slot, unit)
    return indexed


def _active(data, board):
    breakpoint = active_traits(tuple(board.values()), data).get(TRAIT)
    return (validate_sprykin_capability(breakpoint.params)
            if breakpoint is not None else None)


def _owned_augment(data, augments):
    owned = [a for a in augments if getattr(a, 'id', None) == AUGMENT]
    if not owned:
        return False
    definition = data.augments.get(AUGMENT)
    _require(definition is not None and all(a == definition for a in owned),
             'owned augment differs from actual definition')
    _require(validate_sprykin_capability(definition.params, augment=True) is not None,
             'owned augment lacks native capability')
    return True


def validate_state(data, state, board, *, augments=(), require_known=False):
    """Pure validation; board values may be allocation-free definition views."""
    _require(type(require_known) is bool, 'known-history policy must be boolean')
    if not native_enabled(data):
        _require(state is None, 'legacy data cannot carry native Rider state')
        return None
    state = _structural(state)
    indexed = _board_index(board)
    owns_augment = _owned_augment(data, augments)
    _require(not require_known or state.history_known, 'owned Rider history unknown')
    active = _active(data, board)
    for mode, uid in (('ordinary', state.ordinary_uid), ('augment', state.augment_uid)):
        if uid is None:
            continue
        _require(active is not None, 'selection requires active native Sprykin tier')
        _require(uid in indexed and TRAIT in unit_traits(indexed[uid][1]),
                 'selected Rider must be an owned board Sprykin')
        if mode == 'augment':
            _require(owns_augment, 'augment Rider requires actual owned native augment')
    return state


def validate_player(player, *, require_known=False):
    return validate_state(player.data, getattr(player, 'sprykin_rider_state', None),
                          player.board, augments=player.augments, require_known=require_known)


def prepare_choice(player, mode, unit):
    from engine.player import IllegalAction
    if not native_enabled(player.data):
        raise IllegalAction('Sprykin ownership: native capability absent')
    before = validate_player(player)
    try:
        _require(before.history_known, 'owned Rider history unknown')
        _require(type(mode) is str and mode in ('ordinary', 'augment'), 'unknown Rider mode')
        _require(player.alive, 'eliminated owner cannot choose a Rider')
        if mode == 'augment':
            _require(_owned_augment(player.data, player.augments),
                     'augment mode requires actual owned native augment')
        uid = None
        if unit is not None:
            indexed = _board_index(player.board)
            uid = getattr(unit, 'uid', None)
            _require(uid in indexed and indexed[uid][1] is unit, 'explicit Rider is not an owned board object')
        after = SprykinRiderState(True,
            uid if mode == 'ordinary' else before.ordinary_uid,
            uid if mode == 'augment' else before.augment_uid)
        validate_state(player.data, after, player.board, augments=player.augments, require_known=True)
        return SprykinChoicePlan(player, before, after, mode, unit)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise IllegalAction(str(error)) from error


def can_set(player, mode, unit):
    from engine.player import IllegalAction
    try:
        prepare_choice(player, mode, unit)
    except IllegalAction:
        return False
    return True


def commit_choice(player, plan):
    from engine.player import IllegalAction
    if type(plan) is not SprykinChoicePlan or plan.player is not player:
        raise IllegalAction('Sprykin ownership: foreign selection plan')
    current = validate_player(player)
    if current != plan.before:
        raise IllegalAction('Sprykin ownership: stale selection plan')
    refreshed = prepare_choice(player, plan.mode, plan.unit)
    if refreshed.after != plan.after:
        raise IllegalAction('Sprykin ownership: selection plan changed')
    player.sprykin_rider_state = plan.after
    return plan.after


def prune_state(data, state, board, *, augments=()):
    """Only for an already authorized real inventory/trait transition."""
    if not native_enabled(data):
        return None
    state = _structural(state)
    indexed = _board_index(board)
    active = _active(data, board)

    def retained(uid):
        return uid if (active is not None and uid in indexed
                       and TRAIT in unit_traits(indexed[uid][1])) else None

    ordinary = retained(state.ordinary_uid)
    augment = retained(state.augment_uid)
    if augment is not None and not _owned_augment(data, augments):
        augment = None
    return SprykinRiderState(state.history_known, ordinary, augment)


def to_primitive(player):
    state = validate_player(player)
    if state is None:
        return None
    indexed = _board_index(player.board)

    def slot(uid):
        return [indexed[uid][0].q, indexed[uid][0].r] if uid is not None else None

    return {'version': 1, 'history_known': state.history_known,
            'ordinary': slot(state.ordinary_uid), 'augment': slot(state.augment_uid)}


def from_primitive(data, raw, board, *, augments=()):
    if not native_enabled(data):
        _require(raw is None, 'legacy data cannot decode native Rider primitive')
        return None
    if raw is None:
        return SprykinRiderState(False)
    _require(isinstance(raw, Mapping) and set(raw) == {'version', 'history_known', 'ordinary', 'augment'},
             'exact Rider primitive fields required')
    _require(type(raw['version']) is int and raw['version'] == 1, 'unsupported Rider version')
    _require(type(raw['history_known']) is bool, 'history flag must be boolean')
    _board_index(board)

    def uid(value):
        if value is None:
            return None
        _require(isinstance(value, (list, tuple)) and len(value) == 2
                 and all(type(v) is int for v in value), 'selection must be an integral slot pair')
        slot = Hex(*value)
        _require(slot in board, 'explicit Rider slot absent from board')
        return board[slot].uid

    state = SprykinRiderState(raw['history_known'], uid(raw['ordinary']), uid(raw['augment']))
    return validate_state(data, state, board, augments=augments)


def project_context(player, stage):
    if not native_enabled(player.data):
        return None
    _require(type(stage) is int and stage > 0, 'positive actual stage required')
    state = validate_player(player)
    if _active(player.data, player.board) is not None:
        _require(state.history_known, 'active owned Rider history unknown for deployment')
    return SprykinContext(stage, state.ordinary_uid, state.augment_uid,
                          _owned_augment(player.data, player.augments))


class SprykinDeployment(FaeDeployment):
    def __init__(self, units, rival_context, *, sprykin_context=None, **kwargs):
        super().__init__(units, rival_context, **kwargs)
        self.sprykin_context = sprykin_context

    def __deepcopy__(self, memo):
        copied = super().__deepcopy__(memo)
        copied.sprykin_context = self.sprykin_context
        return copied


def attach_context(player, units, side, stage):
    if not native_enabled(player.data):
        return units
    _require(type(side) is int and side in (0, 1), 'actual deployment side required')
    context = project_context(player, stage)
    _require(len(units) == len(player.board) and
             all(any(u is owned for owned in player.board.values()) and u.team == side for u in units)
             and len({id(u) for u in units}) == len(units), 'deployment differs from actual owned board')
    return SprykinDeployment(units, getattr(units, 'rival_context', None),
        sprykin_context=context, fae_context=getattr(units, 'fae_context', None),
        wisp_context=getattr(units, 'wisp_context', None),
        wisp_effect_context=getattr(units, 'wisp_effect_context', None),
        wisp_ownership_context=getattr(units, 'wisp_ownership_context', None))
