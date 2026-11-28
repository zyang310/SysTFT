"""Pure joint owned Teemo transport. Unknown facts never create fresh game history."""
from __future__ import annotations

from engine import teemo_forage as forage
from engine.army_health import validate_max_health
from engine.set18_teemo import native_profile

_TRANSIENT_PHASES = frozenset(('issuing','collecting'))


def _require(condition,message):
    if not condition:
        raise ValueError('Teemo transport: '+message)


def validate_owned_actor_ids(actor_ids):
    _require(type(actor_ids) in (tuple,list), 'ordered owned logical identity cohort required')
    values = tuple(actor_ids)
    _require(all(v is None or (type(v) is int and v >= 0) for v in values), 'strict logical identity required')
    known = tuple(v for v in values if v is not None)
    _require(len(set(known)) == len(known), 'duplicate owned logical identity')
    return values


def economic_context_known(state,actor_ids):
    ids = validate_owned_actor_ids(actor_ids)
    _require(state is None or type(state) is forage.NativeTeemoForageState, 'typed known/unknown history required')
    if state is None:
        return False
    state = forage.parse_owned_forage_state(forage.dump_owned_forage_state(state),state.owner_id)
    return state.known and all(v is not None for v in ids)


def collection_outcomes(state):
    _require(type(state) is forage.NativeTeemoForageState, 'typed owned history required')
    state = forage.parse_owned_forage_state(forage.dump_owned_forage_state(state),state.owner_id)
    return {'attempted':len(state.collection_receipts),
            'fulfilled':sum(v.phase == 'collected' for v in state.collectibles),
            'unknown':sum(v.phase == 'collection_unknown' for v in state.collectibles)}


def preflight_native_teemo(data,owner_id,hp,native_max_hp,state,actor_ids=()):
    """Validate before allocation/UID mutation. None is unobserved, never starting health."""
    _require(type(owner_id) is int and owner_id >= 0, 'actual owner identity required')
    validate_max_health(native_max_hp,hp)
    profile = native_profile(data)
    if profile is None:
        ids = validate_owned_actor_ids(actor_ids)
        from engine.native_artifacts import NativeArtifactCatalog
        if type(getattr(data,'native_artifacts',None)) is not NativeArtifactCatalog:
            _require(all(v is None for v in ids), 'source-absent native identities must be empty')
        _require(native_max_hp is None and state is None, 'source-absent native fields must be empty')
        return None,None
    validate_owned_actor_ids(actor_ids)
    if state is None:
        state = forage.create_owned_forage_state(owner_id,known=False)
    elif type(state) is forage.NativeTeemoForageState:
        state = forage.parse_owned_forage_state(forage.dump_owned_forage_state(state),owner_id,forage_profile=profile['Forage'])
    else:
        state = forage.parse_owned_forage_state(state,owner_id,forage_profile=profile['Forage'])
    _require(not any(v.phase in _TRANSIENT_PHASES for v in state.collectibles), 'transient native operation cannot be captured')
    for actor in state.collectibles:
        payload = profile['Forage']['Colors'][actor.color]
        _require(actor.data_id == payload['LootDataID'] and actor.payload == payload['Payload'], 'actual source payload differs')
    return native_max_hp,state


def _owned_units(player):
    board = tuple(player.board.values())
    bench = tuple(v for v in player.bench if v is not None)
    return (*board,*bench)


def capture_native_teemo(player,units=None):
    """Read-only live capture; reentrant snapshot/export may not freeze half-delivered effects."""
    _require(getattr(player,'_native_reroll_inflight',None) is None, 'native reroll operation is in flight')
    _require(getattr(player,'_native_teemo_inflight',None) is None, 'native Teemo operation is in flight')
    if native_profile(player.data) is None:
        return preflight_native_teemo(player.data,player.player_id,player.hp,
            getattr(player,'native_max_hp',None),getattr(player,'native_teemo_state',None))
    members = _owned_units(player) if units is None else tuple(units)
    _require(len({id(v) for v in members}) == len(members), 'duplicate actual owned actor')
    ids = tuple(getattr(v,'native_owned_actor_id',None) for v in members)
    return preflight_native_teemo(player.data,player.player_id,player.hp,
        getattr(player,'native_max_hp',None),getattr(player,'native_teemo_state',None),ids)


def dump_native_teemo(data,owner_id,hp,native_max_hp,state,actor_ids=()):
    maximum,history = preflight_native_teemo(data,owner_id,hp,native_max_hp,state,actor_ids)
    return {'native_max_hp':maximum,
            'native_teemo_state':None if history is None else forage.dump_owned_forage_state(history)}
