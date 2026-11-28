"""Actual Match ownership adapter for native Teemo issuance and qualified pickups."""
from __future__ import annotations

import random
from contextlib import contextmanager
from dataclasses import dataclass, replace

from engine import teemo_forage as forage
from engine.set18_teemo import _present, native_profile


def _require(value, message):
    if not value:
        raise ValueError('Teemo coordinator: ' + message)


@contextmanager
def _native_operation(player,kind,receipt):
    previous = getattr(player,'_native_teemo_inflight',None)
    player._native_teemo_inflight = (kind,receipt,previous)
    try:
        yield
    finally:
        player._native_teemo_inflight = previous


def _round(value):
    if hasattr(value,'stage') and hasattr(value,'round'):
        value = (value.stage,value.round)
    _require(type(value) is tuple and len(value) == 2 and all(type(v) is int and v >= 1 for v in value), 'actual round identity required')
    return value


@dataclass(frozen=True)
class BoundBody:
    original: object
    uid: int
    generation: int
    owned_id: int | None


@dataclass(frozen=True)
class CombatCapture:
    player: object
    round_id: tuple[int,int]
    simulation: object
    team: int
    is_pvp: bool
    bodies: tuple[BoundBody,...]


@dataclass(frozen=True)
class ForageSelection:
    capture: CombatCapture
    source: object
    generation: int
    serial: int
    cast_serial: int
    throw_index: int
    color: str | None


@dataclass(frozen=True)
class PlanningSettlement:
    owner_id: int
    round_id: tuple[int,int]
    collected: tuple[str,...]
    reason: str


class TeemoCoordinator:
    def __init__(self,data,players,seed,*,authority,round_getter,fresh_match=True,spawn_decider=None):
        self.data = data
        self.profile = native_profile(data)
        self._players = tuple(players)
        self._authority = authority
        self._round_getter = round_getter
        self._captures = {}
        self._spawn_decider = spawn_decider
        self.economics_unavailable = 0
        self._collecting = set()
        if self.profile is None:
            return
        _require(type(authority) is object and callable(round_getter) and type(fresh_match) is bool
                 and type(seed) is int and seed >= 0 and (spawn_decider is None or callable(spawn_decider)), 'actual owner context required')
        seen = set()
        staged = []
        staged_identities = []
        all_owned_ids = set()
        from engine.player import PlayerState
        for player in self._players:
            _require(isinstance(player,PlayerState) and player.data is data and type(player.player_id) is int
                     and player.player_id >= 0 and player.player_id not in seen, 'unique actual owner required')
            seen.add(player.player_id)
            from engine.army_health import validate_max_health
            validate_max_health(getattr(player,'native_max_hp',None),player.hp)
            for unit in player.board.values():
                identity = getattr(unit,'native_owned_actor_id',None)
                _require(identity is None or (type(identity) is int and identity >= 0), 'strict owned source identity required')
                if identity is None and fresh_match:
                    identity = unit.uid
                    staged_identities.append((unit,identity))
                if identity is not None:
                    _require(identity not in all_owned_ids, 'duplicate logical owned source identity')
                    all_owned_ids.add(identity)
            state = getattr(player,'native_teemo_state',None)
            if state is not None:
                state = forage.parse_owned_forage_state(forage.dump_owned_forage_state(state),player.player_id,forage_profile=self.profile['Forage'])
            if fresh_match:
                _require(state is None or (state.known and state.revision == 0 and state.actor_sequence == 0
                         and state.selected_green == 0 and state.issued_color_counts == (0,0,0)
                         and not state.parent_color_counts and not state.collectibles and not state.issue_receipts
                         and not state.collection_receipts and not state.reroll_entitlements), 'fresh match cannot erase history')
                if state is None:
                    staged.append((player,forage.create_owned_forage_state(player.player_id,seed+player.player_id)))
        for unit,identity in staged_identities:
            unit.native_owned_actor_id = identity
        for player,state in staged:
            player.native_teemo_state = state
        self._owner_ids = {id(p):p.player_id for p in self._players}

    def _owner(self,player,authority,round_id=None):
        _require(authority is self._authority and any(p is player for p in self._players)
                 and player.data is self.data and self._owner_ids[id(player)] == player.player_id, 'actual owner/authority differs')
        if round_id is not None:
            _require(_round(round_id) == _round(self._round_getter()), 'stale/future round')
        from engine.army_health import validate_max_health
        validate_max_health(getattr(player,'native_max_hp',None),player.hp)
        state = getattr(player,'native_teemo_state',None)
        if state is None:
            return None
        state = forage.parse_owned_forage_state(forage.dump_owned_forage_state(state),player.player_id,forage_profile=self.profile['Forage'])
        for actor in state.collectibles:
            payload = self.profile['Forage']['Colors'][actor.color]
            _require(actor.data_id == payload['LootDataID'] and actor.payload == payload['Payload'], 'actual source actor payload differs')
        return state

    def bind_combat(self,player,round_id,sim,team,*,authority,is_pvp):
        if self.profile is None:
            return None
        key = _round(round_id)
        self._owner(player,authority,key)
        _require(type(team) is int and team in (0,1) and type(is_pvp) is bool and sim.data is self.data, 'actual simulation/PvP declaration required')
        members = tuple(player.board.values())
        identities = tuple(getattr(u,'native_owned_actor_id',None) for u in members)
        _require(all(v is None or (type(v) is int and v >= 0) for v in identities)
                 and len({v for v in identities if v is not None}) == sum(v is not None for v in identities),
                 'strict unique logical owned source identities required')
        _require(len({u.uid for u in members}) == len(members) and all(
            not u.is_summon and u.team == team and sim.by_uid.get(u.uid) is u
            and any(v is u for v in sim.teams[team]) and any(v is u for v in sim.units)
            and u.champion is self.data.champions.get(u.champion.id) for u in members), 'actual original owner board admission required')
        _require(all(any(v is u for v in members) for u in sim.teams[team] if not u.is_summon), 'foreign non-original simulation actor')
        previous = self._captures.get(player.player_id)
        if previous is not None and previous.round_id == key:
            _require(previous.simulation is sim and previous.team == team
                     and previous.is_pvp == is_pvp and tuple(v.original for v in previous.bodies) == members
                     and all(v.generation == v.original._combat_generation for v in previous.bodies),
                     'round already bound to another original simulation')
            return previous
        capture = CombatCapture(player,key,sim,team,is_pvp,tuple(BoundBody(u,u.uid,u._combat_generation,getattr(u,'native_owned_actor_id',None)) for u in members))
        self._captures[player.player_id] = capture
        old = getattr(sim,'_teemo_coordinator',None)
        _require(old is None or old is self, 'simulation already belongs to another coordinator')
        sim._teemo_coordinator = self
        return capture

    def _capture(self,sim,source):
        if getattr(sim,'_native_teemo_closed',False) is True:
            return None
        for capture in self._captures.values():
            if (capture.simulation is sim and capture.round_id == _round(self._round_getter())
                    and source.team == capture.team and any(v is source for v in capture.player.board.values()) and self._captures.get(capture.player.player_id) is capture):
                body = next((v for v in capture.bodies if v.original is source),None)
                if (body is not None and body.uid == source.uid and body.generation == source._combat_generation
                        and body.owned_id == getattr(source,'native_owned_actor_id',None) and _present(sim,source,body.generation)):
                    return capture
        return None

    def validate_source(self,sim,source):
        capture = self._capture(sim,source)
        if capture is None:
            return None
        return self._owner(capture.player,self._authority,capture.round_id)

    def prepare_cast(self,sim,job):
        capture = self._capture(sim,job.source)
        if capture is None:
            self.economics_unavailable += 1
            return None
        state = self._owner(capture.player,self._authority,capture.round_id)
        if state is None or not state.known or not capture.player.alive:
            self.economics_unavailable += 1
            return None
        if not capture.is_pvp:
            return None
        eligible = [v.original for v in capture.bodies if v.original.champion.id == 'DA_18_Teemo'
                    and _present(sim,v.original,v.generation)]
        strongest = max(eligible,key=lambda u:(u.combat_level,u.champion.cost,-u.uid),default=None)
        if strongest is not job.source:
            return None
        identity = getattr(job.source,'native_owned_actor_id',None)
        if type(identity) is not int or identity < 0:
            self.economics_unavailable += 1
            return None
        f = job.native['Forage']
        rng = random.Random()
        rng.setstate(state.rng_state)
        success = rng.random() < f['Chance'][job.star-1]
        index = rng.choice(f['ThrowIndices'])  # source draws throw selection even when forage chance fails
        color = None
        selected_green = state.selected_green
        if success:
            value = rng.random()
            cumulative = 0.0
            for candidate,weight in zip(f['ColorOrder'],f['ColorWeights'],strict=True):
                cumulative += weight
                if value < cumulative:
                    color = candidate
                    break
            if color == 'green':
                if selected_green >= f['MaxSelectedGreenPerGame']:
                    color = f['GreenAtCapConvertsTo']
                else:
                    selected_green += 1  # selected before grant, including a later failed actor issuance
        capture.player.native_teemo_state = replace(state,revision=state.revision+1,selected_green=selected_green,rng_state=rng.getstate())
        return ForageSelection(capture,job.source,job.generation,job.serial,job.cast_serial,index,color)

    def issue_throw(self,sim,job,index):
        selection = job.forage
        if (type(selection) is not ForageSelection or selection.color is None or index != selection.throw_index
                or selection.source is not job.source or selection.generation != job.generation
                or selection.serial != job.serial or selection.cast_serial != job.cast_serial
                or not _present(sim,job.source,job.generation,job.serial)
                or self._capture(sim,job.source) is not selection.capture):
            return None
        capture = selection.capture
        state = self._owner(capture.player,self._authority,capture.round_id)
        if state is None or not state.known or not capture.player.alive:
            self.economics_unavailable += 1
            return None
        # Stable source/cast/throw receipt makes callback retries idempotent.
        receipt = f'teemo:{capture.player.player_id}:{capture.round_id[0]}:{capture.round_id[1]}:{job.source.uid}:{job.generation}:{job.cast_serial}:{index}'
        if receipt in state.issue_receipts:
            return next(v for v in state.collectibles if v.id == receipt)
        color = selection.color
        f = job.native['Forage']
        payload = f['Colors'][color]
        actor = forage.Collectible(receipt,capture.player.player_id,capture.round_id,job.source.uid,job.source.native_owned_actor_id,job.generation,
            job.serial,job.cast_serial,index,color,payload['LootDataID'],payload['Payload'],
            (job.source.position.q,job.source.position.r),sim.t,None,'issuing')
        # Reserve immutable issuance before external grant. Source counters are post-call facts.
        capture.player.native_teemo_state = replace(state,revision=state.revision+1,
            actor_sequence=state.actor_sequence+1,collectibles=(*state.collectibles,actor),issue_receipts=(*state.issue_receipts,receipt))
        with _native_operation(capture.player,'issue',receipt):
            success = False
            try:
                success = True if self._spawn_decider is None else self._spawn_decider(capture.player,actor)
                _require(type(success) is bool, 'actual grant result required')
            finally:
                latest = capture.player.native_teemo_state
                counts = list(latest.issued_color_counts)
                counts[forage.COLORS.index(color)] += 1
                parents = {v[0]:list(v[1:]) for v in latest.parent_color_counts}
                parents.setdefault(actor.owned_source_id,[0,0,0])[forage.COLORS.index(color)] += 1
                actor = replace(actor,phase='failed')
                capture.player.native_teemo_state = replace(latest,revision=latest.revision+1,
                    issued_color_counts=tuple(counts),parent_color_counts=tuple((uid,*v) for uid,v in sorted(parents.items())),
                    collectibles=tuple(actor if v.id == receipt else v for v in latest.collectibles))
            if not success:
                return actor
            stages = self.data.config.stage_base_damage
            base = stages.get(min(capture.round_id[0],max(stages)),0)
            vacuum = (color == 'green' and capture.player.hp < base+f['VacuumHealthBaseDamageOffset'])
            actor = replace(actor,phase='ground',vacuum_at=sim.t+f['VacuumDelay'] if vacuum else None)
            latest = capture.player.native_teemo_state
            capture.player.native_teemo_state = replace(latest,revision=latest.revision+1,
                collectibles=tuple(actor if v.id == receipt else v for v in latest.collectibles))
            if vacuum:
                sim.schedule_effect(f['VacuumDelay'],lambda:self._vacuum(capture,sim,receipt))
            return actor

    def _vacuum(self,capture,sim,receipt):
        # Loot ownership persists if its source dies; actual current fight and owner still required.
        if (getattr(sim,'_native_teemo_closed',False) is True
                or self._captures.get(capture.player.player_id) is not capture or capture.simulation is not sim
                or capture.round_id != _round(self._round_getter())
                or not all(v.original._combat_generation == v.generation and sim.by_uid.get(v.uid) is v.original
                           and any(u is v.original for u in sim.teams[capture.team]) for v in capture.bodies)):
            return False
        state = self._owner(capture.player,self._authority,capture.round_id)
        actor = next((v for v in state.collectibles if v.id == receipt),None) if state is not None else None
        if actor is None or actor.vacuum_at is None or sim.t < actor.vacuum_at:
            return False
        return self._collect(capture.player,actor.id)

    def _collect(self,player,receipt):
        state = self._owner(player,self._authority)
        if state is None or not state.known or not player.alive or (player.player_id,receipt) in self._collecting:
            return False
        actor = next((v for v in state.collectibles if v.id == receipt),None)
        if actor is None or actor.phase != 'ground' or receipt in state.collection_receipts:
            return False
        payload = self.profile['Forage']['Colors'][actor.color]
        _require(actor.data_id == payload['LootDataID'] and actor.payload == payload['Payload'], 'actual source payload differs')
        if actor.color == 'green' and getattr(player,'native_max_hp',None) is None:
            self.economics_unavailable += 1
            return False
        if actor.color == 'green':
            from engine.army_health import project_max_health_delta
            project_max_health_delta(player.native_max_hp,player.hp,payload['Magnitude'])
        elif actor.color == 'yellow':
            from engine import economy
            economy.apply_xp(player.config,player.level,player.xp,payload['Magnitude'])
        # Attempt receipt is published before callbacks; fulfilled is a separate terminal phase.
        player.native_teemo_state = replace(state,revision=state.revision+1,
            collectibles=tuple(replace(v,phase='collecting') if v is actor else v for v in state.collectibles),
            collection_receipts=(*state.collection_receipts,receipt))
        self._collecting.add((player.player_id,receipt))
        try:
            with _native_operation(player,'collect',receipt):
                try:
                    if actor.color == 'green':
                        player.apply_native_max_health_delta(payload['Magnitude'])
                    elif actor.color == 'yellow':
                        player.grant_xp(payload['Magnitude'])
                except BaseException:
                    latest = player.native_teemo_state
                    player.native_teemo_state = replace(latest,revision=latest.revision+1,collectibles=tuple(
                        replace(v,phase='collection_unknown') if v.id == receipt else v for v in latest.collectibles))
                    raise
                latest = player.native_teemo_state
                handles = latest.reroll_entitlements
                if actor.color == 'red':
                    handles = (*handles,forage.RerollEntitlement('reroll:'+receipt,receipt))
                player.native_teemo_state = replace(latest,revision=latest.revision+1,reroll_entitlements=handles,
                    collectibles=tuple(replace(v,phase='collected') if v.id == receipt else v for v in latest.collectibles))
        finally:
            self._collecting.remove((player.player_id,receipt))
        return True

    def enter_planning(self,player,round_id,*,authority):
        if self.profile is None:
            return None
        key = _round(round_id)
        state = self._owner(player,authority,key)
        if state is None or not state.known:
            self.economics_unavailable += 1
            return PlanningSettlement(player.player_id,key,(),'unknown_history')
        if not player.alive:
            return PlanningSettlement(player.player_id,key,(),'eliminated')
        collected = []
        for actor in state.collectibles:
            if actor.phase == 'ground' and actor.round_id < key and self._collect(player,actor.id):
                collected.append(actor.id)
        return PlanningSettlement(player.player_id,key,tuple(collected),'settled')
