"""Immutable owned Teemo history. No owner, RNG, health, or inventory is invented."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

COLORS = ('red', 'green', 'yellow')


def _require(value, message):
    if not value:
        raise ValueError('Teemo forage: ' + message)


def _int(value, minimum=0):
    _require(type(value) is int and value >= minimum, 'nonnegative integer required')
    return value


def _finite(value):
    try:
        return type(value) in (int,float) and math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class Collectible:
    id: str
    owner_id: int
    round_id: tuple[int, int]
    source_uid: int
    owned_source_id: int
    generation: int
    death_serial: int
    cast_serial: int
    throw_index: int
    color: str
    data_id: str
    payload: str
    source_position: tuple[int, int]
    created_at: float
    vacuum_at: float | None
    phase: str


@dataclass(frozen=True)
class RerollEntitlement:
    id: str
    collection_receipt: str
    level: int = 1
    inhibited: bool = False
    consumed_receipt: str | None = None


@dataclass(frozen=True)
class NativeTeemoForageState:
    version: int
    known: bool
    owner_id: int
    revision: int = 0
    selected_green: int = 0
    issued_color_counts: tuple[int, int, int] = (0, 0, 0)
    parent_color_counts: tuple[tuple[int, int, int, int], ...] = ()
    actor_sequence: int = 0
    collectibles: tuple[Collectible, ...] = ()
    issue_receipts: tuple[str, ...] = ()
    collection_receipts: tuple[str, ...] = ()
    reroll_entitlements: tuple[RerollEntitlement, ...] = ()
    rng_state: tuple | None = None


def _tuple_tree(value):
    return tuple(_tuple_tree(v) for v in value) if isinstance(value, (list, tuple)) else value


def create_owned_forage_state(owner_id, seed=None, *, known=True):
    _int(owner_id)
    _require(type(known) is bool, 'known flag required')
    _require(seed is None or (type(seed) is int and seed >= 0), 'seed required')
    rng = None
    if known:
        import random
        _require(seed is not None, 'known history requires explicit seed')
        rng = random.Random(seed).getstate()
    return NativeTeemoForageState(1, known, owner_id, rng_state=rng)


def dump_owned_forage_state(state):
    _require(type(state) is NativeTeemoForageState, 'typed history required')
    # Return JSON primitives, no mutable aliases into the owned record.
    import json
    try:
        return json.loads(json.dumps(asdict(state), allow_nan=False))
    except (TypeError,OverflowError) as exc:
        raise ValueError('Teemo forage: JSON primitive state required') from exc


def parse_owned_forage_state(raw, owner_id, *, forage_profile=None):
    _int(owner_id)
    _require(type(raw) is dict and set(raw) == set(NativeTeemoForageState.__dataclass_fields__), 'exact state fields required')
    _require(type(raw['version']) is int and raw['version'] == 1 and type(raw['known']) is bool, 'version/known flag differs')
    _require(_int(raw['owner_id']) == owner_id, 'foreign owner')
    for key in ('revision', 'selected_green', 'actor_sequence'):
        _int(raw[key])
    counts = raw['issued_color_counts']
    _require(type(counts) is list and len(counts) == 3, 'complete color counts required')
    for v in counts:
        _int(v)
    parents = raw['parent_color_counts']
    _require(type(parents) is list and all(type(v) is list and len(v) == 4 for v in parents), 'parent counts required')
    for row in parents:
        for v in row:
            _int(v)
    _require(len({v[0] for v in parents}) == len(parents), 'duplicate parent identity')
    actors = []
    _require(type(raw['collectibles']) is list, 'actor array required')
    for value in raw['collectibles']:
        _require(type(value) is dict and set(value) == set(Collectible.__dataclass_fields__), 'exact actor fields required')
        for key in ('owner_id','source_uid','owned_source_id','generation','death_serial','cast_serial','throw_index'):
            _int(value[key])
        _require(value['owner_id'] == owner_id, 'actor owner/throw differs')
        for key in ('id','data_id','payload'):
            _require(type(value[key]) is str and value[key], 'actor identity required')
        _require(value['color'] in COLORS and value['phase'] in ('issuing','ground','collecting','collected','collection_unknown','failed'), 'actor color/phase differs')
        _require(type(value['round_id']) is list and len(value['round_id']) == 2, 'round required')
        for v in value['round_id']:
            _int(v, 1)
        _require(type(value['source_position']) is list and len(value['source_position']) == 2
                 and all(type(v) is int for v in value['source_position']), 'source position required')
        for key in ('created_at','vacuum_at'):
            v = value[key]
            _require((key == 'vacuum_at' and v is None) or
                     (_finite(v) and v >= 0), 'finite actor clock required')
        _require(value['vacuum_at'] is None or (value['color'] == 'green' and value['vacuum_at'] >= value['created_at']), 'invalid vacuum clock')
        actors.append(Collectible(**{**value,'round_id':tuple(value['round_id']),'source_position':tuple(value['source_position'])}))
    _require(len({v.id for v in actors}) == len(actors) == raw['actor_sequence'], 'actor sequence differs')
    receipts = {}
    for key in ('issue_receipts','collection_receipts'):
        values = raw[key]
        _require(type(values) is list and all(type(v) is str and v for v in values)
                 and len(set(values)) == len(values), 'unique receipts required')
        receipts[key] = tuple(values)
    _require(set(receipts['issue_receipts']) == {v.id for v in actors}, 'issue receipt closure differs')
    _require(set(receipts['collection_receipts']) == {v.id for v in actors if v.phase in ('collecting','collected','collection_unknown')}, 'collection receipt closure differs')
    completed = tuple(v for v in actors if v.phase != 'issuing')
    _require(all(sum(row[i+1] for row in parents) == counts[i] for i in range(3)), 'parent count closure differs')
    _require({row[0] for row in parents} == {v.owned_source_id for v in completed}
             and all(row[i+1] == sum(v.owned_source_id == row[0] and v.color == color for v in completed)
                     for row in parents for i,color in enumerate(COLORS)), 'stable owned parent count closure differs')
    _require(sum(counts) == len(completed) and all(counts[i] == sum(v.color == c for v in completed) for i,c in enumerate(COLORS)), 'color counts contradict actors')
    handles = []
    _require(type(raw['reroll_entitlements']) is list, 'reroll array required')
    for value in raw['reroll_entitlements']:
        _require(type(value) is dict and set(value) == set(RerollEntitlement.__dataclass_fields__), 'exact reroll fields required')
        _require(type(value['id']) is str and type(value['collection_receipt']) is str and value['id'] == 'reroll:'+value['collection_receipt'] and value['collection_receipt'] in receipts['collection_receipts']
                 and type(value['level']) is int and value['level'] == 1 and type(value['inhibited']) is bool
                 and (value['consumed_receipt'] is None or (type(value['consumed_receipt']) is str and value['consumed_receipt'])), 'invalid reroll handle')
        _require(any(v.id == value['collection_receipt'] and v.color == 'red' and v.phase == 'collected' for v in actors), 'reroll lacks red collection')
        handles.append(RerollEntitlement(**value))
    _require({v.collection_receipt for v in handles} == {v.id for v in actors if v.color == 'red' and v.phase == 'collected'}, 'red collection handle closure differs')
    _require(len({v.id for v in handles}) == len(handles)
             and len({v.collection_receipt for v in handles}) == len(handles), 'duplicate reroll handle')
    rng = _tuple_tree(raw['rng_state'])
    _require((raw['known'] and rng is not None) or (not raw['known'] and rng is None), 'known RNG history differs')
    if rng is not None:
        _require(type(rng) is tuple and len(rng) == 3 and type(rng[0]) is int and rng[0] == 3
                 and type(rng[1]) is tuple and len(rng[1]) == 625
                 and all(type(v) is int and 0 <= v <= 2**32-1 for v in rng[1][:-1])
                 and type(rng[1][-1]) is int and 0 <= rng[1][-1] <= 624
                 and (rng[2] is None or (_finite(rng[2]))), 'strict seeded RNG state required')
        import random
        try:
            random.Random(0).setstate(rng)
        except (TypeError,ValueError,OverflowError) as exc:
            raise ValueError('Teemo forage: invalid RNG state') from exc
    if not raw['known']:
        _require(not actors and not handles and not any(counts) and raw['selected_green'] == 0, 'unknown history cannot claim rewards')
    if forage_profile is not None:
        _require(type(forage_profile) is dict, 'actual source forage profile required')
        cap = forage_profile.get('MaxSelectedGreenPerGame')
        indices = forage_profile.get('ThrowIndices')
        _require(type(cap) is int and cap >= 0 and type(indices) is list
                 and all(type(v) is int and v >= 0 for v in indices), 'actual source cap/throw domain required')
        _require(raw['selected_green'] <= cap, 'selected green cap exceeded')
        _require(all(v.throw_index in indices for v in actors), 'actor outside source throw domain')
    return NativeTeemoForageState(1,raw['known'],owner_id,raw['revision'],raw['selected_green'],tuple(counts),
        tuple(tuple(v) for v in parents),raw['actor_sequence'],tuple(actors),receipts['issue_receipts'],
        receipts['collection_receipts'],tuple(handles),rng)


def available_rerolls(player):
    state = getattr(player, 'native_teemo_state', None)
    if state is None:
        return 0
    from engine.set18_teemo import native_profile
    profile = native_profile(player.data)
    state = parse_owned_forage_state(dump_owned_forage_state(state), player.player_id,
        forage_profile=None if profile is None else profile['Forage'])
    return sum(not v.inhibited and v.consumed_receipt is None for v in state.reroll_entitlements) if state.known else 0


def consume_reroll(player):
    """Commit after an actual successful player roll; callers reserve against reentrancy."""
    reservation = prepare_reroll(player)
    return False if reservation is None else commit_reroll(player,reservation)



@dataclass(frozen=True)
class RerollReservation:
    owner: object
    owner_id: int
    handle_id: str
    collection_receipt: str


def prepare_reroll(player):
    """Capture a specific live handle. Player holds its transaction lock during the real roll."""
    if getattr(player,'_native_reroll_inflight',None) is not None or not available_rerolls(player):
        return None
    handle = next(v for v in player.native_teemo_state.reroll_entitlements if not v.inhibited and v.consumed_receipt is None)
    return RerollReservation(player,player.player_id,handle.id,handle.collection_receipt)


def commit_reroll(player,reservation):
    _require(type(reservation) is RerollReservation and reservation.owner is player
             and reservation.owner_id == player.player_id, 'actual reserved reroll owner required')
    lock = getattr(player,'_native_reroll_inflight',None)
    _require(lock is None or lock is reservation, 'actual reserved reroll transaction differs')
    from engine.set18_teemo import native_profile
    profile = native_profile(player.data)
    state = parse_owned_forage_state(dump_owned_forage_state(player.native_teemo_state),player.player_id,
        forage_profile=None if profile is None else profile['Forage'])
    handle = next((v for v in state.reroll_entitlements if v.id == reservation.handle_id),None)
    _require(state.known and handle is not None and handle.collection_receipt == reservation.collection_receipt
             and not handle.inhibited and handle.consumed_receipt is None, 'reserved handle no longer available')
    receipt = 'roll:' + str(state.revision+1) + ':' + handle.id
    player.native_teemo_state = replace(state,revision=state.revision+1,reroll_entitlements=tuple(
        replace(v,consumed_receipt=receipt) if v.id == handle.id else v for v in state.reroll_entitlements))
    return True
