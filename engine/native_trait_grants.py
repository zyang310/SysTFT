"""Source-gated owned native trait-augment bench grants.

Pool conservation and pending retry are explicit model policies. Native actor
creation/overflow handling is not claimed. Unknown imported history is inert;
only an admitted real pick may issue a new receipt.
"""
from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace

SOURCES = {
    'DA_18_SprykinAugment': ('SprykinAugmentNative', 'augment_DA_18_SprykinAugment'),
    'DA_18_FaeTraitAugment': ('FaeAugmentNative', 'augment_DA_18_FaeTraitAugment'),
    'DA_18_RivalsAugment': ('RivalAugmentNative', 'augment_DA_18_RivalsAugment'),
    **{key: ('CovenAugmentNative', f'augment_{key}')
       for key in ('DA_18_CovenTraitAugment', 'DA_18_CovenTraitAugment_LootToAP')},
    **{key: ('PrimalAugmentNative', f'augment_{key}')
       for key in ('DA_18_PrimalAugment_Nidalee', 'DA_18_PrimalAugment_Sivir',
                   'DA_18_PrimalAugmentPlus_Nidalee', 'DA_18_PrimalAugmentPlus_Sivir')},
}


def _require(condition, message):
    if not condition:
        raise ValueError('Native trait grants: '+message)


def _integer(value, *, minimum=0):
    try:
        valid = type(value) is int and value >= minimum and math.isfinite(value)
    except OverflowError:
        valid = False
    _require(valid, 'finite integer required')


@dataclass(frozen=True)
class GrantRequest:
    augment_id: str
    entry_index: int
    copy_index: int
    champion_id: str

    @property
    def identity(self):
        return self.augment_id, self.entry_index, self.copy_index


@dataclass(frozen=True)
class NativeTraitGrantState:
    history_known: bool
    issued: tuple = ()
    pending: tuple = ()
    delivered: tuple = ()
    inflight: GrantRequest | None = None
    revision: int = 0
    version: int = 1


def _requests(augment, data):
    _require(hasattr(augment, "id") and type(augment.id) is str and hasattr(augment, "params")
             and isinstance(augment.params, Mapping), "typed augment definition required")
    if augment.id not in SOURCES:
        return None
    namespace, effect = SOURCES[augment.id]
    if namespace not in augment.params:
        return None
    _require(data is not None and augment == data.augments.get(augment.id) and augment.effect_id == effect,
             'actual source augment definition required')
    if namespace == 'CovenAugmentNative':
        from engine.set18_coven import validate_augment

        native = validate_augment(augment)
        _require(all(key in data.pool_champion_ids for key in native['DataIDs']),
                 'Coven champion grant bindings differ')
        return tuple(GrantRequest(augment.id, i, 0, key) for i, key in enumerate(native['DataIDs']))
    if namespace == 'RivalAugmentNative':
        native = augment.params[namespace]
        _require(type(native) is dict and native == {
            'ArmyTag': 'Augment.Variant.RivalsAugment.HasRivalsAugment', 'Stages': [2, 3],
            'RequiredTrait': 'DA_18_Rival', 'DataIDs': ['DA_18_Rengar', 'DA_18_KhaZix'],
        } and all(key in data.pool_champion_ids for key in native['DataIDs']), 'Rival augment bindings differ')
        return tuple(GrantRequest(augment.id, i, 0, key) for i, key in enumerate(native['DataIDs']))
    if namespace == 'PrimalAugmentNative':
        native = augment.params[namespace]
        _require(type(native) is dict and set(native) == {'ArmyTag', 'Delay', 'DataIDs', 'Stage'}
                 and native['ArmyTag'] == 'Set18.Trait.Primal.HasPrimalAugment', 'Primal augment program differs')
        ids = native['DataIDs']
        _require(type(ids) is list and len(ids) == 2 and len(set(ids)) == 2
                 and all(key in data.pool_champion_ids for key in ids), 'Primal champion grant bindings differ')
        delay = native['Delay']
        _require((delay is None) == ('Plus' in augment.id)
                 and native['Stage'] == (4 if delay is None else 3), 'Primal augment delay variant differs')
        if delay is not None:
            _require(type(delay) is dict and set(delay) == {'EntryIndex', 'Rounds', 'PlanningSeconds'}
                     and delay['EntryIndex'] == 1 and delay['Rounds'] == 3
                     and delay['PlanningSeconds'] == 2, 'Primal augment delay differs')
        return tuple(GrantRequest(augment.id, i, 0, key) for i, key in enumerate(ids))
    if namespace == 'SprykinAugmentNative':
        from engine.sprykin_capabilities import validate_sprykin_capability
        from engine.sprykin_ownership import enabled
        _require(enabled(data), 'native parent Sprykin capability required')
        validate_sprykin_capability(augment.params, augment=True)
    else:
        from engine.fae import compile_fae_capability, native_fae_enabled
        _require(native_fae_enabled(data), 'native parent Fae capability required')
        compile_fae_capability(data)
    native = augment.params[namespace]
    bag = native['BenchGrant']
    _require(type(bag) is dict and set(bag) == {'DataIDs','CopiesAvailable','Destination','SlotIndex',
             'FallbackPolicy','LootDataID','RequestStarUpAfterEach','ModelSettlement'}, 'complete source BenchGrant required')
    _require(type(bag['DataIDs']) is list and bool(bag['DataIDs'])
             and all(type(k) is str and k in data.champions for k in bag['DataIDs']), 'actual champion grant bindings required')
    _require(type(bag['CopiesAvailable']) is int and bag['CopiesAvailable'] == 1,
             'reviewed native one-copy-per-entry contract required')
    _require(bag['Destination'] == 'Bench' and type(bag['SlotIndex']) is int and bag['SlotIndex'] == -1
             and bag['FallbackPolicy'] == 'Overflow' and bag['LootDataID'] == 'DA_BlueOrb_Empty'
             and bag['RequestStarUpAfterEach'] is True
             and bag['ModelSettlement'] == 'InventorySharedPoolConservationPendingRetry', 'native/model grant policy differs')
    return tuple(GrantRequest(augment.id,i,j,key) for i,key in enumerate(bag['DataIDs'])
                 for j in range(bag['CopiesAvailable']))


def catalog(data):
    return {key: requests for key in SOURCES if (augment := data.augments.get(key)) is not None
            and (requests := _requests(augment,data)) is not None}


def enabled(data):
    return bool(catalog(data))


def has_owned_native_augments(player):
    sources = catalog(player.data)
    return any(a.id in sources for a in player.augments)


def initial_state(data, *, history_known=True):
    _require(type(history_known) is bool, 'history flag must be boolean')
    return NativeTraitGrantState(history_known) if enabled(data) else None


def unknown_state(data):
    return initial_state(data, history_known=False)


def validate_state(data, state, *, augments=(), require_known=False, picking=None):
    _require(type(require_known) is bool, 'known policy must be boolean')
    sources = catalog(data)
    if not sources:
        _require(state is None, 'native state requires actual source namespace')
        return None
    _require(type(state) is NativeTraitGrantState and type(state.version) is int and state.version == 1
             and type(state.history_known) is bool, 'typed supported owned state required')
    _integer(state.revision)
    _require(all(type(v) is tuple for v in (state.issued,state.pending,state.delivered)), 'immutable receipt arrays required')
    _require(not require_known or state.history_known, 'owned grant history unknown')
    owned = []
    for augment in augments:
        if augment.id in sources:
            _require(augment == data.augments[augment.id], 'owned augment differs from actual definition')
            owned.append(augment.id)
    _require(len(set(owned)) == len(owned), 'duplicate owned native augment')
    if not state.history_known:
        _require(not state.issued and not state.pending and not state.delivered and state.inflight is None
                 and state.revision == 0, 'unknown history cannot claim receipts')
        return state
    _require(all(type(k) is str and k in sources for k in state.issued)
             and len(set(state.issued)) == len(state.issued), 'unique actual issuance receipts required')
    allowed = {picking.id} if picking is not None and picking.id in sources else set()
    if picking is not None and picking.id in sources:
        _require(picking == data.augments[picking.id], 'actual pending pick required')
    _require(set(state.issued) <= set(owned) and set(owned)-set(state.issued) <= allowed,
             'known owned native augments disagree with issuance history')
    expected = tuple(request for key in state.issued for request in sources[key])
    by_id = {r.identity:r for r in expected}
    pending = state.pending
    _require(all(type(request) is GrantRequest and type(request.augment_id) is str
                 and type(request.champion_id) is str and type(request.entry_index) is int and request.entry_index >= 0
                 and type(request.copy_index) is int and request.copy_index >= 0
                 and by_id.get(request.identity) == request for request in pending),
             'pending request differs from actual source')
    _require(state.inflight is None or (type(state.inflight) is GrantRequest
             and type(state.inflight.augment_id) is str and type(state.inflight.champion_id) is str
             and type(state.inflight.entry_index) is int and state.inflight.entry_index >= 0
             and type(state.inflight.copy_index) is int and state.inflight.copy_index >= 0
             and by_id.get(state.inflight.identity) == state.inflight), 'invalid inflight reservation')
    for identity in state.delivered:
        _require(type(identity) is tuple and len(identity) == 3 and type(identity[0]) is str
                 and all(type(v) is int for v in identity[1:]) and identity in by_id, 'invalid delivered request identity')
    seen = [r.identity for r in pending]+list(state.delivered)+([state.inflight.identity] if state.inflight else [])
    _require(len(set(seen)) == len(seen) and set(seen) == set(by_id), 'request receipts must partition issued source grants')
    removed = set(state.delivered) | ({state.inflight.identity} if state.inflight else set())
    _require(pending == tuple(r for r in expected if r.identity not in removed), 'pending source order differs')
    return state


def validate_player(player, *, require_known=False, picking=None):
    return validate_state(player.data,getattr(player,'native_trait_grant_state',None),
                          augments=player.augments,require_known=require_known,picking=picking)


def to_primitive(player):
    state = validate_player(player)
    return None if state is None else asdict(state)


def from_primitive(data, raw, *, augments=()):
    if raw is None:
        return unknown_state(data)
    _require(type(raw) is dict and set(raw) == {'history_known','issued','pending','delivered','inflight','revision','version'},
             'exact versioned owned receipt fields required')
    _require(all(type(raw[k]) in (list,tuple) for k in ('issued','pending','delivered')), 'receipt arrays required')
    def request(row):
        _require(type(row) is dict and set(row) == {'augment_id','entry_index','copy_index','champion_id'},
                 'complete request fields required')
        return GrantRequest(**row)
    _require(all(type(row) in (tuple,list) for row in raw['delivered']), 'delivered identity arrays required')
    state = NativeTraitGrantState(raw['history_known'],tuple(raw['issued']),tuple(request(r) for r in raw['pending']),
                                  tuple(tuple(r) for r in raw['delivered']),request(raw['inflight']) if raw['inflight'] is not None else None,
                                  raw['revision'],raw['version'])
    return validate_state(data,state,augments=augments)


def _validate_pool(player, pool):
    from engine.shop import SharedPool
    _require(type(pool) is SharedPool and pool.data is player.data, 'actual same-data shared pool required')
    counts = pool.snapshot()
    _require(type(counts) is dict and counts.keys() == player.data.pool_champion_ids, 'complete shared pool required')
    _require(all(type(value) is int and 0 <= value <= player.data.config.pool_sizes[player.data.champions[key].cost]
                 for key,value in counts.items()), 'shared pool count outside capacity')


def validate_pick(player, augment, pool, *, committed=False):
    _require(type(committed) is bool, 'pick phase must be explicit')
    requests = _requests(augment, player.data)
    if requests is None:
        return None
    state = validate_player(player, require_known=True, picking=augment if committed else None)
    _require(player.alive, 'eliminated owner cannot pick a native grant')
    _validate_pool(player, pool)
    owned = [a for a in player.augments if a.id == augment.id]
    _require((committed and len(owned) == 1) or (not committed and not owned), 'actual new pick/committed owned augment required')
    return state


def on_pick(player, augment, pool):
    state = validate_pick(player, augment, pool, committed=True)
    if state is None:
        return None
    if augment.id in state.issued:
        return state
    requests = _requests(augment, player.data)
    updated = replace(state, issued=state.issued+(augment.id,), pending=state.pending+requests,
                      revision=state.revision+1)
    validate_state(player.data, updated, augments=player.augments)
    # Issuance and both independent source entries exist before the first
    # callback or pool/inventory effect can reenter the hook.
    player.native_trait_grant_state = updated
    native = augment.params.get('PrimalAugmentNative')
    if native is not None and native['Delay'] is not None:
        key = f"primal18_grant:{augment.id}"
        player.trait_progress[key] = 0.0
        if player.augment_round is not None:
            stage, round_, _ = player.augment_round
            player.trait_progress[f"{key}:round"] = float(_round_marker(player, stage, round_))
    return retry_pending(player, pool)


def _round_marker(player, stage, round_):
    return (stage - 1) * player.config.round_structure.rounds_per_stage + round_


def tick_planning(player, round_id, *, previous_was_pvp):
    """Count each qualifying actual planning entry once for delayed Primal grants."""
    state = validate_player(player)
    if state is None or not state.history_known or not previous_was_pvp:
        return
    marker = _round_marker(player, round_id.stage, round_id.round)
    for request in state.pending:
        delay = _delay(player, request)
        if delay is None:
            continue
        key = f"primal18_grant:{request.augment_id}"
        progress = player.trait_progress
        if progress.get(f"{key}:round", 0) >= marker:
            continue
        progress[f"{key}:round"] = float(marker)
        progress[key] = min(float(delay['Rounds']), progress.get(key, 0.0) + 1.0)


def _delay(player, request):
    native = player.data.augments[request.augment_id].params.get('PrimalAugmentNative')
    delay = native['Delay'] if native is not None else None
    return delay if delay is not None and delay['EntryIndex'] == request.entry_index else None


def retry_pending(player, pool):
    state = validate_player(player)
    if state is None or not state.history_known or state.inflight is not None or not player.alive or not state.pending:
        return state
    _validate_pool(player, pool)
    attempts = tuple(state.pending)
    for request in attempts:
        state = validate_player(player)
        if state.inflight is not None:
            return state
        if request not in state.pending:
            continue
        delay = _delay(player, request)
        if delay is not None and player.trait_progress.get(f"primal18_grant:{request.augment_id}", 0) < delay['Rounds']:
            continue
        reserved = replace(state, pending=tuple(r for r in state.pending if r.identity != request.identity),
                           inflight=request, revision=state.revision+1)
        validate_state(player.data, reserved, augments=player.augments)
        player.native_trait_grant_state = reserved
        # An exception may occur after an inventory commit observer. Retain the
        # reservation and propagate: never guess that the effect did not land.
        delivered = player.grant_champion(request.champion_id, pool)
        _require(player.native_trait_grant_state == reserved, 'grant callback changed reserved ownership state')
        if delivered is None:
            pending_ids = {r.identity for r in reserved.pending} | {request.identity}
            ordered = tuple(r for key in reserved.issued for r in catalog(player.data)[key]
                            if r.identity in pending_ids)
            updated = replace(reserved, pending=ordered, inflight=None, revision=reserved.revision+1)
        else:
            updated = replace(reserved, delivered=reserved.delivered+(request.identity,),
                              inflight=None, revision=reserved.revision+1)
        validate_state(player.data, updated, augments=player.augments)
        player.native_trait_grant_state = updated
    return player.native_trait_grant_state


def observation_catalog(data):
    sources = catalog(data)
    ids = tuple(sorted({request.champion_id for requests in sources.values() for request in requests}))
    return tuple((key,sum(request.champion_id == key for requests in sources.values() for request in requests)) for key in ids)


def observation_facts(player):
    state = validate_player(player)
    if state is None:
        return ()
    table = observation_catalog(player.data)
    if not state.history_known:
        return (0.0, 0.0, *(0.0 for _ in table))
    return (1.0, float(state.inflight is None),
            *(sum(r.champion_id == key for r in state.pending)/maximum for key,maximum in table))
