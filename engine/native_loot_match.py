"""Owned Match adapter for the optional qualified native loot projection.

Source-bound leaf operations and inventory commits run during owner planning.
Unsupported requests remain in immutable progress for a later adapter.
"""
from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace

from engine import board_transitions
from engine import native_loot as loot
from engine.player import IllegalAction, PlayerState
from engine.unit import UnitInstance


def _require(value,message):
    if not value:
        raise ValueError('native loot coordinator: '+message)


def _round(value):
    if hasattr(value,'stage') and hasattr(value,'round'):
        value=(value.stage,value.round)
    _require(type(value) is tuple and len(value)==2
             and all(type(v) is int and v>=1 for v in value),'invalid round identity')
    return value


@dataclass(frozen=True)
class BoundBody:
    original: UnitInstance
    uid: int
    generation: int


@dataclass(frozen=True)
class CombatCapture:
    player: PlayerState
    round_id: tuple[int,int]
    simulation: object
    bodies: tuple[BoundBody,...]
    on_progress: Callable | None = None


@dataclass(frozen=True)
class PlanningSettlement:
    owner_id: int
    round_id: tuple[int,int]
    before: loot.OwnedLootState | None
    after: loot.OwnedLootState | None
    gold_delta: int
    xp_requested: int
    level_before: int
    level_after: int
    applied: bool
    reason: str


def _validate_orb_graph(policy):
    """Bound interpreted virtual pickup; opaque deferred programs stay opaque."""
    def leaves(key):
        if key in policy.support_tables:
            return ()
        table=policy.tables[key]
        if table.deferred_properties is not None:
            return ()
        output=[]
        for row in table.rows:
            if row.data is None:
                continue
            if row.data.kind=='table':
                output.extend(leaves(row.data.key))
            else:
                output.append(row.data)
        return tuple(output)
    graph={}
    for key,orb in policy.orbs.items():
        data=(*orb.specific,*(leaves(orb.table) if orb.table is not None else ()))
        graph[key]=tuple(v.key for v in data if v.kind=='orb' and v.key in policy.orbs)
    visiting=set()
    done=set()
    def visit(key):
        _require(key not in visiting,'cyclic interpreted orb graph')
        if key in done:
            return
        visiting.add(key)
        for child in graph[key]:
            visit(child)
        visiting.remove(key)
        done.add(key)
    for key in graph:
        visit(key)


class NativeLootCoordinator:
    def __init__(self,data,players,seed,*,authority,round_getter,fresh_match=True,
                 context=None,spawn_decider=None,grant_inventory_items=False,shared_pool=None,item_chooser=None,
                 spawn_round_drops=False):
        self.data=data
        self.policy=data.loot_rules
        self.world=None
        self._authority=authority
        self._round_getter=round_getter
        self._players=tuple(players)
        self._captures={}
        self._inflight=set()
        self._spawn_decider=spawn_decider
        self._spawn_round_drops=spawn_round_drops
        self._grant_inventory_items=grant_inventory_items
        self._shared_pool=shared_pool
        self._item_chooser=item_chooser
        self._seed=seed
        if self.policy is None:
            self.context=None
            return
        _require(type(self.policy) is loot.NativeLootPolicy,'typed optional policy required')
        _require(type(authority) is object and callable(round_getter),'opaque authority/current round required')
        _require(type(fresh_match) is bool and type(seed) is int and 0<=seed<2**31,
                 'invalid fresh-match/seed declaration')
        _require(spawn_decider is None or callable(spawn_decider),'spawn decision must be callable')
        _require(context is None or type(context) is loot.LootContext,'typed context required')
        _require(type(grant_inventory_items) is bool,'inventory grant mode must be boolean')
        _require(type(spawn_round_drops) is bool,'combat spawn mode must be boolean')
        _require(shared_pool is None or shared_pool.data is data,'loot shared pool belongs to another dataset')
        _require(item_chooser is None or callable(item_chooser),'loot item chooser must be callable')
        self._source_items = frozenset(self.policy.native_item_tags) | frozenset(
            ref.key
            for ref in (
                *(row.data for table in self.policy.tables.values() for row in table.rows),
                *(ref for orb in self.policy.orbs.values() for ref in orb.specific),
                *self.policy.config['duplicate_rewards'],
            )
            if ref is not None and ref.kind == 'item'
        )
        self._source_champions = frozenset(row.data for table in
            (*self.policy.tables.values(), *(data.native_loot_support or {}).values())
            for row in table.rows if row.data is not None and row.data.kind == 'champion') | frozenset(
                ref for orb in self.policy.orbs.values() for ref in orb.specific if ref.kind == 'champion'
            )
        # Native source arrays are actual known data. Roster/tier remain caller knowledge.
        self.context=loot.LootContext(item_tags=self.policy.native_item_tags) if context is None else context
        seen=set()
        for player in self._players:
            _require(isinstance(player,PlayerState) and player.data is data
                     and type(player.player_id) is int and player.player_id>=0
                     and player.player_id not in seen,'duplicate/foreign actual player')
            seen.add(player.player_id)
            if fresh_match:
                _require(player.native_loot_state is None,'fresh match cannot replace existing history')
            elif player.native_loot_state is not None:
                loot.parse_owned_loot_state(loot.dump_owned_loot_state(player.native_loot_state),
                                            self.policy,player.player_id)
        _validate_orb_graph(self.policy)
        self._owner_ids={id(p):p.player_id for p in self._players}
        if fresh_match:
            world=loot.create_world(self.policy,seed,self.context)
            rng=random.Random(seed)
            states=[(p,loot.create_owned_state(self.policy,p.player_id,world,rng.randrange(2**31)))
                    for p in self._players]
            self.world=world
            for player,state in states:
                player.native_loot_state=state

    def _live_context(self,context):
        support=self.data.native_loot_support
        if self._shared_pool is None or support is None:
            return context
        tiers,counts={},{}
        identities={row.data.key:row.data.id for table in support.values() for row in table.rows
                    if row.data.kind=='champion' and row.data.id in self.data.pool_champion_ids}
        for key,identity in identities.items():
            cost=self.data.champions[identity].cost
            tiers[key]='ETFTShopItemRarity::'+('One','Two','Three','Four','Five')[cost-1]+'Cost'
            counts[key]=self._shared_pool.remaining(identity)
        return replace(context,support_tables=support,registered_champions=frozenset(identities),
                       shop_tiers=tiers,champion_pool=counts)

    def _owner(self,player,authority,round_id=None):
        _require(authority is self._authority,'authority differs')
        _require(any(p is player for p in self._players) and player.data is self.data
                 and type(player.player_id) is int and self._owner_ids[id(player)]==player.player_id,
                 'actual owner identity differs')
        if round_id is not None:
            _require(_round(round_id)==_round(self._round_getter()),'stale/future round')
        state=player.native_loot_state
        if state is not None:
            loot.parse_owned_loot_state(loot.dump_owned_loot_state(state),self.policy,player.player_id)
        return state

    def _known(self,player,authority,round_id):
        state=self._owner(player,authority,round_id)
        return state if state is not None and state.known else None

    def _bodies(self,key,bodies):
        wave=next((w for w in self.data.creep_waves if (w.stage,w.round)==key),None)
        members=tuple(bodies)
        expected=Counter(v.creep_id for v in wave.units) if wave is not None else Counter()
        _require(all(isinstance(unit,UnitInstance) and not unit.is_summon and unit.team==1
                     and unit.champion is self.data.creeps.get(unit.champion.id) for unit in members),
                 'original source creep body required')
        _require(Counter(unit.champion.id for unit in members)==expected
                 and len({unit.uid for unit in members})==len(members),'exact original native wave required')
        return members

    def prepare_round(self,player,round_id,bodies=(),*,authority,context=None):
        if self.policy is None:
            return None
        key=_round(round_id)
        state=self._known(player,authority,key)
        if state is None or key not in self.policy.rounds:
            return state
        if f'round:{key[0]}:{key[1]}' in state.receipts:
            return state
        members=self._bodies(key,bodies)
        original=tuple((u.uid,u.current_hp,u.derived_stats().max_health) for u in members)
        result=loot.prepare_round(self.policy,state,*key,original,self.context if context is None else context)
        player.native_loot_state=result
        return result

    def bind_combat(self,player,round_id,sim,original_enemies,*,authority,on_progress=None):
        """Called by on_units_prepared, before any prestart HP/death callback."""
        if self.policy is None:
            return None
        _require(on_progress is None or callable(on_progress), 'invalid combat loot progress observer')
        key=_round(round_id)
        state=self._known(player,authority,key)
        if state is None or key not in self.policy.rounds:
            return None
        _require(sim.data is self.data and type(getattr(sim,'_health_observers',None)) is list
                 and type(getattr(sim,'_death_observers',None)) is list,'prepared observer-capable simulation required')
        members=self._bodies(key,original_enemies)
        _require(all(sim.by_uid.get(u.uid) is u and any(v is u for v in sim.teams[1]) for u in members),
                 'actual original simulation army required')
        old=self._captures.get(player.player_id)
        if old is not None and old.round_id==key:
            _require(old.simulation is sim and len(old.bodies)==len(members)
                     and all(v.original is u for v,u in zip(old.bodies,members,strict=True)),
                     'round combat capture already bound')
            return old
        prepared=self.prepare_round(player,key,members,authority=authority)
        _require(tuple(v[0] for v in prepared.bodies)==tuple(u.uid for u in members),
                 'prepared round belongs to another original army')
        capture=CombatCapture(player,key,sim,tuple(BoundBody(u,u.uid,u._combat_generation) for u in members),on_progress)
        self._captures[player.player_id]=capture
        sim._health_observers.append(lambda actual,unit:self.record_health(capture,actual,unit,authority=authority))
        sim._death_observers.append(lambda actual,unit:self.record_death(capture,actual,unit,authority=authority))
        return capture

    def _event_state(self,capture,sim,unit,authority):
        _require(authority is self._authority,'authority differs')
        if (type(capture) is not CombatCapture or capture.simulation is not sim
                or self._captures.get(capture.player.player_id) is not capture
                or capture.round_id!=_round(self._round_getter())):
            return None
        state=self._known(capture.player,authority,capture.round_id)
        if state is None:
            return None
        body=next((v for v in capture.bodies if v.original is unit),None)
        if (body is None or unit.uid!=body.uid or unit._combat_generation!=body.generation
                or sim.by_uid.get(body.uid) is not unit or not any(v is unit for v in sim.teams[1])):
            return None
        return state

    def record_health(self,capture,sim,unit,*,authority):
        if self.policy is None:
            return False
        state=self._event_state(capture,sim,unit,authority)
        if state is None:
            return False
        result=loot.observe_health(self.policy,state,unit.uid,unit.current_hp,unit.derived_stats().max_health)
        return self._commit_combat_progress(capture,state,result)

    def record_death(self,capture,sim,unit,*,authority):
        if self.policy is None:
            return False
        state=self._event_state(capture,sim,unit,authority)
        if state is None or (unit.alive and unit.current_hp>0):
            return False
        result=loot.observe_death(self.policy,state,unit.uid)
        return self._commit_combat_progress(capture,state,result)

    def _commit_combat_progress(self,capture,before,after):
        if after is before:
            return False
        if self._spawn_round_drops:
            new_requests = after.pending_spawns[len(before.pending_spawns):]
            if new_requests:
                results = {request.request_id: self._spawn(request) for request in new_requests}
                after = loot.apply_spawn_results(
                    self.policy, after, results, owner_id=capture.player.player_id, authority=True
                )
        if capture.on_progress is not None:
            capture.on_progress(capture.simulation,capture.player,before,after)
        capture.player.native_loot_state=after
        return True

    def _spawn(self,request):
        if request.key not in self.policy.orbs:
            return False
        result=True if self._spawn_decider is None else self._spawn_decider(request)
        _require(type(result) is bool,'spawn decision must be an actual boolean')
        return result

    def queue_coven_cashout(self,player,round_id,*,authority,choose):
        """Pay for one source-backed ritual only after its owned reward is resolvable."""
        from engine import set18_coven as coven

        active=coven._active_params(player)
        program=active[1].get('CovenLootNative') if active is not None else None
        if program is None or self.policy is None:
            return None
        now=_round(round_id)
        state=self._known(player,authority,now)
        receipt=f'coven-cashout:{now[0]}:{now[1]}'
        if state is None or receipt in state.receipts or not player.alive:
            return None
        rules=coven.parse_coven_native(active[1][coven.NATIVE_KEY])
        progress=coven.read_state(player)
        level=coven.offer_level(rules,progress)
        if level is None:
            return None
        accepted=level>rules.choice_levels or bool(choose(level,progress,rules))
        updated,cashout=coven.resolve_offer(rules,progress,level,cash_out=accepted)
        if cashout is not None and not coven.cashout_replaces_loot(player):
            choice=program[str(level)]
            _require(choice['Orb'] in self.policy.orbs and choice['Table'] in self.policy.tables,
                     'Coven reward sources differ')
            rng=loot._rng(state)
            context=self._live_context(self.context)
            sampled=loot.sample_table(self.policy,choice['Table'],context=context,rng=rng)
            if not sampled or any(type(value) is not loot.DataRef for value in sampled):
                return None
            state=loot._enqueue(state,choice['Orb'],attached=sampled,tracked=False)
            state=replace(state,rng_state=rng.getstate())
        coven.award_augment_outcome(player,cashout)
        player.native_loot_state=replace(state,receipts=(*state.receipts,receipt),revision=state.revision+1)
        coven.write_state(player,updated)
        return cashout

    def queue_primal_components(self,player,round_id,phoenix,count,*,authority,origin=None):
        """Reserve the actual owner's Phoenix component orbs for planning pickup."""
        drop={'Orb':phoenix['ComponentOrb'],
              'Table':'/Set_18/Shared/DataTables/DA_18_ItemsTable.DA_18_ItemsTable',
              'Filters':[{'kind':'item_tags','required':phoenix['ComponentRequiredTags'],
                          'excluded':phoenix['ComponentExcludedTags']}], 'Strategy':'Normal'}
        return self.queue_combat_drop(player,round_id,drop,count,authority=authority,origin=origin)

    def queue_combat_drop(self,player,round_id,drop,count,*,authority,origin=None):
        """Resolve a source-authored reward and queue one carrier per picked result."""
        state=self._known(player,authority,round_id)
        _require(state is not None and player.alive and type(count) is int and count>0,
                 'owned combat loot history or grant quantity differs')
        if 'Currency' in drop:
            orb=self.policy.config['currency_to_loot'].get('Gold')
            _require(drop['Currency']=='Gold' and drop['CollectionTiming']=='Default'
                     and orb in self.policy.orbs and drop.get('Orb',orb)==orb,
                     'combat coin carrier or collection timing differs')
            for _ in range(count):
                state=loot._enqueue(state,orb,tracked=False,origin=origin)
            player.native_loot_state=replace(state,revision=state.revision+1)
            return count
        orb=drop['Orb']
        _require(orb in self.policy.orbs,'combat reward carrier is missing')
        rng=loot._rng(state)
        if 'Specific' in drop:
            refs=(loot.DataRef(**drop['Specific']),)*count
        else:
            table=drop['Table']
            _require(table in (self.data.native_loot_support or {}),'combat reward table is missing')
            context=replace(self._live_context(self.context),item_pool={key:entry.count for key,entry in state.item_pool})
            refs=loot.sample_table(self.policy,table,strategy=drop['Strategy'],count=count,context=context,rng=rng,
                                   filters=loot._filters(drop['Filters']))
        _require(all(type(ref) is loot.DataRef and ref.kind in ('item','champion') for ref in refs),
                 'combat reward table is unresolved')
        for ref in refs:
            state=loot._enqueue(state,orb,attached=(ref,),tracked=False,origin=origin)
        player.native_loot_state=replace(state,rng_state=rng.getstate(),revision=state.revision+1)
        return len(refs)

    def _grant(self,player,request,champion_grant):
        if request.data.kind=='champion' and self._shared_pool is not None:
            if request.owner_id!=player.player_id or request.data.id not in self.data.pool_champion_ids:
                return loot.GrantOutcome(False,'unsupported'),0
            if request.data not in self._source_champions:
                return loot.GrantOutcome(False,'unsupported'),0
            identity=request.data.id
            if identity=='DA_Lux18_Base':
                from engine.set18_avatar import chosen_origin, program_for

                serial=int(request.request_id.split(':')[2])
                orb=next((orb for orb in player.native_loot_state.active_orbs if orb.serial==serial),None)
                program=program_for(self.data)
                if (program is not None and orb is not None
                        and orb.key.rsplit('.',1)[-1] in {'DA_Coven18_1StarLux','DA_Coven18_2StarLux'}
                        and chosen_origin(program,player.all_units) is None):
                    identity=program.form_for('DA_18_Coven')
            if champion_grant(identity):
                return loot.GrantOutcome(True,'success'),0
            cost=self.data.champions[request.data.id].cost
            return loot.GrantOutcome(False,'rejected','Gold',cost),0
        if self._grant_inventory_items and request.owner_id==player.player_id and request.data.kind=='anvil':
            artifact_key='/Item_Shared/Character/TFT_ArmoryKeyArtifact/DA_AnvilArtifact.DA_AnvilArtifact'
            if request.data.key==artifact_key and request.data.id=='DA_AnvilArtifact':
                from engine.native_armory import mint_key_orb
                from engine.native_inventory import allocate_owned_actor_id

                armory=player.native_armory_state
                if armory is not None and armory.known:
                    source_uid=int(request.request_id.split(':')[2])
                    player.native_armory_state=mint_key_orb(
                        armory,key_uid=allocate_owned_actor_id(),owner_army_uid=player.player_id,
                        source_uid=source_uid,grant_receipt_uid=f'loot-artifact-key:{request.request_id}',
                    )
                    return loot.GrantOutcome(True,'success'),0
                return loot.GrantOutcome(False,'rejected'),0
            rng=random.Random(f'native-loot-anvil:{self._seed}:{request.request_id}')
            value=grant_anvil(player,request.data.key,rng,self._item_chooser)
            return loot.GrantOutcome(value,'success' if value else 'unsupported'),0
        if (self._grant_inventory_items and request.owner_id==player.player_id
                and request.data.kind=='item' and request.data.id in self.data.items
                and request.data.key in self._source_items
                and request.data.key.rsplit('.',1)[-1]==request.data.id):
            if not player.can_add_item(request.data.id):
                return loot.GrantOutcome(False,'rejected'),0
            player.add_item(request.data.id)
            return loot.GrantOutcome(True,'success'),0
        operations=self.policy.leaf_operations.get(request.data.key,())
        attributes={'Gold','Exp'}
        if self._grant_inventory_items and player.native_max_hp is not None:
            attributes.add('HealthMax')
        if (request.owner_id!=player.player_id or request.data.kind!='payload' or not operations
                or any(op.op!='army_attribute_add' or op.attribute not in attributes
                       or op.duration_policy!='Instant' or type(op.amount) not in (int,float)
                       or not math.isfinite(op.amount) or op.amount<0 or int(op.amount)!=op.amount
                       for op in operations)):
            return loot.GrantOutcome(False,'unsupported'),0
        xp=0
        for operation in operations:
            amount=int(operation.amount)
            if operation.attribute=='Gold':
                player.gold+=amount
            elif operation.attribute=='HealthMax':
                player.apply_native_max_health_delta(amount)
            else:
                player.grant_xp(amount)
                xp+=amount
        return loot.GrantOutcome(True,'success'),xp

    def collect_planning(self,player,round_id,*,authority,context=None,pve_end=False):
        if self.policy is None:
            return None
        key=_round(round_id)
        state=self._owner(player,authority,key)
        phase = 'pve-collection' if pve_end else 'planning'
        receipt=f'{phase}:{key[0]}:{key[1]}'
        if pve_end and (state is None or f'round:{key[0]}:{key[1]}' not in state.receipts
                        or self.data.wave_for(*key) is None):
            return None
        if state is None or not state.known or not player.alive or receipt in state.receipts:
            reason='unknown_history' if state is None or not state.known else 'owner_dead' if not player.alive else 'duplicate'
            return PlanningSettlement(player.player_id,key,state,state,0,0,player.level,player.level,False,reason)
        _require(all(type(v) is int and v>=0 for v in (player.gold,player.xp,player.free_rerolls))
                 and type(player.level) is int and 1<=player.level<=player.max_level,
                 'invalid economic state')
        _require(type(player.item_bag) is list and type(player.augment_progress) is dict,
                 'invalid economic containers')
        _require(player.player_id not in self._inflight,'planning already in progress')
        before=(player.gold,player.level,player.xp,player.free_rerolls,tuple(player.item_bag),dict(player.augment_progress),player.native_artifact_bag_refs)
        before_health=(player.hp,player.native_max_hp)
        before_armory=player.native_armory_state
        checkpoint=None
        outbox=[]

        champion_grant_kind = (
            'loot_champion_grant'
            if self._grant_inventory_items
            and (self.data.native_schedule or {}).get('ChampionPickupOverflowOffGrid') is True
            else 'grant'
        )

        def champion_grant(identity):
            nonlocal checkpoint
            try:
                plan=board_transitions.plan_owned_transition(player,champion_grant_kind,champion_id=identity,pool=self._shared_pool)
            except IllegalAction:
                return False
            if checkpoint is None:
                checkpoint=_ChampionCheckpoint.capture(player,self._shared_pool)
            result,receipts=board_transitions.install_owned_transition(player,plan,self._shared_pool)
            outbox.extend(receipts)
            return result is not None

        xp_requested=0
        self._inflight.add(player.player_id)
        try:
            outcomes={v.request_id:self._spawn(v) for v in loot.plan_spawns(state)
                      if not pve_end or v.tracked}
            current=loot.apply_spawn_results(self.policy,state,outcomes,owner_id=player.player_id,authority=True)
            player.native_loot_state=current
            processed=set()
            while True:
                orb=next((v for v in current.active_orbs if v.serial not in processed and v.phase=='active'
                          and (not pve_end or v.tracked)),None)
                if orb is None:
                    break
                processed.add(orb.serial)
                plan=loot.prepare_collection(self.policy,current,orb.serial,
                                             self._live_context(self.context if context is None else context))
                current=loot.reserve_collection(current,plan,owner_id=player.player_id,authority=True)
                player.native_loot_state=current
                def grant(request):
                    nonlocal xp_requested
                    outcome,amount=self._grant(player,request,champion_grant)
                    xp_requested+=amount
                    return outcome
                observed=loot.evaluate_outcomes(
                    plan,grant,self._spawn,threshold_context=(self.policy,current)
                )
                settlement=loot.settle_collection(self.policy,current,plan,observed)
                current=loot.apply_settlement(current,settlement,owner_id=player.player_id,authority=True)
                player.native_loot_state=current
            current=replace(current,receipts=(*current.receipts,receipt),revision=current.revision+1)
            player.native_loot_state=current
        except Exception:
            if checkpoint is not None:
                checkpoint.restore(player,self._shared_pool)
            player.gold,player.level,player.xp,player.free_rerolls=before[:4]
            player.hp,player.native_max_hp=before_health
            player.item_bag[:]=before[4]
            player.native_artifact_bag_refs=before[6]
            player.native_armory_state=before_armory
            player.augment_progress.clear()
            player.augment_progress.update(before[5])
            player.native_loot_state=state
            raise
        finally:
            self._inflight.discard(player.player_id)
        board_transitions.drain_owned_transition_outbox(outbox)
        from engine.augment_lifecycle import on_orbs_collected

        on_orbs_collected(player, len(processed - {orb.serial for orb in current.active_orbs}))
        current = player.native_loot_state
        return PlanningSettlement(player.player_id,key,state,current,player.gold-before[0],xp_requested,
                                  before[1],player.level,True,'settled')


@dataclass(frozen=True)
class _ChampionCheckpoint:
    board: dict
    bench: tuple
    units: tuple
    pool: dict
    owned_fields: dict
    shop_state: tuple

    @classmethod
    def capture(cls,player,pool):
        fields=('sprykin_rider_state','native_artifact_ledger','native_ornn_states','avatar_draws','elderwood_placements','offgrid_champions')
        return cls(dict(player.board),tuple(player.bench),tuple((unit,vars(unit).copy()) for unit in player.all_units),
                   pool.snapshot(),{key:getattr(player,key) for key in fields},
                   (player.shop._offers,player.shop.guarantee_state))

    def restore(self,player,pool):
        player.board.clear()
        player.board.update(self.board)
        player.bench[:]=self.bench
        for unit,fields in self.units:
            vars(unit).clear()
            vars(unit).update(fields)
        vars(player).update(self.owned_fields)
        player.shop._offers,player.shop.guarantee_state=self.shop_state
        pool._remaining=dict(self.pool)


def grant_anvil(player,key,rng,choose=None):
    """Collect one item from the locally modeled native armory offer."""
    spec=(player.data.native_loot_anvils or {}).get(key)
    if spec is None or player.data.loot_rules is None:
        return False
    tags=player.data.loot_rules.native_item_tags
    table=next(table for name,table in player.data.native_loot_support.items() if name.endswith('.DA_18_ItemsTable'))
    pool={row.data.key:row.weight for row in table.rows if row.weight>0 and player.can_add_item(row.data.id)}
    items={row.data.key:row.data.id for row in table.rows if row.data.key in pool}
    offered=[]
    for group in spec:
        candidates=[identity for identity in pool
                    if items[identity] not in group['ExcludedItems'] and items[identity] not in offered
                    and all(any(loot._tag(actual,required) for actual in tags.get(identity,())) for required in group['Required'])
                    and not any(loot._tag(actual,excluded) for actual in tags.get(identity,()) for excluded in group['Excluded'])]
        for _ in range(min(group['Count'],len(candidates))):
            selected=rng.choices(candidates,weights=[pool[identity] for identity in candidates],k=1)[0]
            candidates.remove(selected)
            offered.append(items[selected])
    if not offered:
        return False
    selection=offered[0] if choose is None else choose(player,tuple(offered),rng)
    if selection not in offered or not player.can_add_item(selection):
        return False
    player.add_item(selection)
    return True
