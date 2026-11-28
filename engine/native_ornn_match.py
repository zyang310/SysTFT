"""Actual owned Ornn damage tracking, with private Match/result authority."""

from dataclasses import dataclass, field, replace
from types import MappingProxyType
from weakref import WeakKeyDictionary, ref

from engine.native_artifacts import NativeArtifactSourceContext
from engine.set18_ornn import capture_forge_damage, settle_forge_damage


@dataclass
class _OwnerCapture:
    player: object
    is_pvp: bool
    originals: dict
    initial_states: dict
    receipts: dict = field(default_factory=dict)


@dataclass
class _FightCapture:
    epoch: int
    owners: list = field(default_factory=list)
    callback: object = None
    closed: bool = False
    settled: bool = False
    abandoned: bool = False
    seen: set = field(default_factory=set)
    observing: bool = False
    actual_result: object = None


@dataclass(frozen=True, eq=False)
class OrnnSettlementPlan:
    owners: tuple


class OrnnCoordinator:
    def __init__(self, data, players, *, authority, round_getter):
        self.data = data
        self.players = tuple(players)
        self.rules = data.native_ornn
        self._authority = authority
        self._round_getter = round_getter
        self._fights = WeakKeyDictionary()
        self._plans = WeakKeyDictionary()
        self._next_epoch = 1
        self._previous_pvp = {}
        self._planning_epochs = {}
        self._next_planning_epoch = 1

    def bind_combat(self, player, round_id, sim, side, *, authority, is_pvp):
        if self.rules is None:
            return None
        if (
            authority is not self._authority
            or self._round_getter() != round_id
            or not any(player is owner for owner in self.players)
            or type(side) is not int
            or side not in (0, 1)
            or type(is_pvp) is not bool
        ):
            raise ValueError("native forge requires actual current owned combat entry")
        originals = {
            unit.native_owned_actor_id: unit
            for unit in player.board.values()
            if unit.native_owned_actor_id is not None
        }
        if len(originals) != sum(
            unit.native_owned_actor_id is not None for unit in player.board.values()
        ) or any(
            not any(actual is unit for actual in sim.teams[side])
            for unit in player.board.values()
        ):
            raise ValueError("native forge requires exact original owner board")
        fight = self._fights.get(sim)
        if fight is None:
            fight = _FightCapture(self._next_epoch)
            self._next_epoch += 1
            self._fights[sim] = fight

            simulation = ref(sim)

            def callback(event):
                original = simulation()
                if original is not None:
                    self._on_damage(original, fight, event)

            fight.callback = callback
            sim._native_ornn_coordinator = self
        if fight.closed or any(capture.player is player for capture in fight.owners):
            raise ValueError("native forge combat already bound/closed")
        from engine.native_context import current_owner_context

        context = current_owner_context(player)
        if context is None:
            context = NativeArtifactSourceContext(army_uid=player.player_id)
        context = replace(
            context,
            stage=round_id.stage,
            round_in_stage=round_id.round,
            phase=self.rules.forge_program["combat_phase"],
            actual_pvp=is_pvp,
            combat_epoch=fight.epoch,
        )
        if player.native_artifact_planning_context is not None:
            player.native_artifact_planning_context = context
        for unit in player.board.values():
            unit._native_artifact_combat_context = context
        states = player.native_ornn_states
        selected = {}
        if is_pvp and states is not None:
            for uid, unit in originals.items():
                ability = unit.champion.ability
                state = states.get(uid)
                if state is not None:
                    from engine.set18_ornn import dump_ornn_state, parse_ornn_state

                    parse_ornn_state(
                        dump_ornn_state(state),
                        owner_army_uid=player.player_id,
                        original_owned_uid=uid,
                    )
                if (
                    ability is not None
                    and "OrnnNative" in ability.params
                    and state is not None
                    and state.known
                ):
                    selected[uid] = state
        capture = _OwnerCapture(
            player, is_pvp, originals, selected, {uid: [] for uid in selected}
        )
        fight.owners.append(capture)
        if selected and not fight.observing:
            sim.native_damage.subscribe(fight.callback)
            fight.observing = True
        return fight.epoch

    def enter_planning(self, player, round_id, *, authority):
        """Actual owner entry; headless planning runs authored craft to its marker."""
        if self.rules is None:
            return None
        if (
            authority is not self._authority
            or self._round_getter() != round_id
            or not any(player is owner for owner in self.players)
        ):
            raise ValueError(
                "native forge requires actual current owned planning entry"
            )
        states, armory = player.native_ornn_states, player.native_armory_state
        if states is None or armory is None or not armory.known:
            from engine.native_context import current_owner_context

            key = (round_id, player.player_id)
            if key not in self._planning_epochs:
                epoch = self._next_planning_epoch
                self._next_planning_epoch += 1
                self._planning_epochs[key] = epoch
                context = current_owner_context(player)
                if context is None:
                    context = NativeArtifactSourceContext(army_uid=player.player_id)
                player.native_artifact_planning_context = replace(
                    context,
                    stage=round_id.stage,
                    round_in_stage=round_id.round,
                    phase=self.rules.forge_program["planning_phase"],
                    phase_epoch=epoch,
                )
            return None
        from engine.native_armory import (
            advance_armory_clock,
            collect_key_orb,
            mint_key_orb,
            reenter_offgrid_keys,
        )
        from engine.native_inventory import (
            allocate_owned_actor_id,
            validate_owned_inventory,
        )
        from engine.set18_ornn import (
            advance_forge_print,
            dump_ornn_state,
            parse_ornn_state,
            prepare_forge_print,
        )

        validate_owned_inventory(player)
        for uid, state in states.items():
            parse_ornn_state(
                dump_ornn_state(state),
                owner_army_uid=player.player_id,
                original_owned_uid=uid,
            )
        key = (round_id, player.player_id)
        if key in self._planning_epochs:
            return armory
        # Imported epoch receipts retain authority; a fresh coordinator cannot
        # accidentally reuse a prior numeric phase identity.
        epoch = max(
            self._next_planning_epoch,
            max(
                (e for state in states.values() for e in state.checked_planning_epochs),
                default=0,
            )
            + 1,
        )
        projected = dict(states)
        selected = []
        if self._previous_pvp.get(player.player_id) is True:
            for unit in player.all_units:
                uid = unit.native_owned_actor_id
                state = states.get(uid)
                ability = unit.champion.ability
                if (
                    state is None
                    or not state.known
                    or ability is None
                    or "OrnnNative" not in ability.params
                ):
                    continue
                projected[uid] = prepare_forge_print(
                    state,
                    self.rules,
                    owner_army_uid=player.player_id,
                    original_owned_uid=uid,
                    phase=self.rules.forge_program["planning_phase"],
                    phase_epoch=epoch,
                    now=armory.planning_clock,
                    print_uid=f"forge-print:{player.player_id}:{uid}:{epoch}",
                )
                selected.append(uid)
        # All source/history/occupancy checks precede global logical ID allocation.
        occupied = tuple(i for i, unit in enumerate(player.bench) if unit is not None)
        armory = reenter_offgrid_keys(
            armory,
            self.data.native_armories,
            owner_army_uid=player.player_id,
            occupied_bench_slots=occupied,
        )
        marker = max(
            (
                projected[uid].pending_print.forge_marker_at
                for uid in selected
                if projected[uid].pending_print is not None
            ),
            default=armory.planning_clock,
        )
        for uid in selected:

            def grant(key_data_id, policy, receipt, uid=uid):
                nonlocal armory
                if (
                    key_data_id != self.rules.forge_program["key_data_id"]
                    or policy != self.rules.forge_program["grant_policy"]
                ):
                    raise ValueError("native forge actual key route differs")
                key_uid = allocate_owned_actor_id()
                armory = mint_key_orb(
                    armory,
                    key_uid=key_uid,
                    owner_army_uid=player.player_id,
                    source_uid=uid,
                    grant_receipt_uid=receipt,
                )
                return True

            projected[uid] = advance_forge_print(
                projected[uid],
                self.rules,
                owner_army_uid=player.player_id,
                original_owned_uid=uid,
                phase_epoch=epoch,
                now=marker,
                grant_key_orb=grant,
            )
        armory = advance_armory_clock(
            armory, owner_army_uid=player.player_id, now=marker
        )
        # Qualified next-planning ground pickup; no native spatial vacuum claim.
        for key_uid in tuple(armory.orbs):
            armory = collect_key_orb(
                armory,
                self.data.native_armories,
                key_uid=key_uid,
                owner_army_uid=player.player_id,
                occupied_bench_slots=occupied,
                operation_uid=f"forge-key-pickup:{player.player_id}:{key_uid}",
            )
        player.native_ornn_states = projected
        player.native_armory_state = armory
        from engine.native_context import current_owner_context

        context = current_owner_context(player)
        if context is not None:
            player.native_artifact_planning_context = replace(
                context, phase_epoch=epoch
            )
        self._planning_epochs[key] = epoch
        self._next_planning_epoch = epoch + 1
        return armory

    def _on_damage(self, sim, fight, event):
        if (
            fight.closed
            or fight.abandoned
            or event.phase != "PostApply"
            or not sim.native_damage.is_active_event(event)
            or event.application_id in fight.seen
        ):
            return
        fight.seen.add(event.application_id)
        for capture in fight.owners:
            for uid in capture.initial_states:
                unit = capture.originals[uid]
                identity = event.target_identity
                if (
                    event.target is not unit
                    or identity is None
                    or identity.original is not unit
                    or identity.generation != unit._combat_generation
                    or sim.by_uid.get(unit.uid) is not unit
                    or sim._prepared_unit_generations.get(unit.uid)
                    != (unit, unit._combat_generation)
                ):
                    continue
                from engine.native_levels import native_level

                receipt = capture_forge_damage(
                    self.rules,
                    owner_army_uid=capture.player.player_id,
                    original_owned_uid=uid,
                    combat_epoch=fight.epoch,
                    packet_uid=f"forge:{fight.epoch}:{uid}:{event.application_id}",
                    phase=self.rules.forge_program["combat_phase"],
                    actual_pvp=True,
                    admitted=True,
                    ability_level=native_level(unit),
                    pre_mitigated=event.pre_mitigated,
                    post_mitigated=event.post_mitigated,
                    economic_authority=True,
                )
                if receipt is not None:
                    capture.receipts[uid].append(receipt)

    def close_combat(self, sim):
        fight = self._fights.get(sim)
        if fight is None or fight.closed:
            return
        fight.closed = True
        if fight.observing:
            sim.native_damage.unsubscribe(fight.callback)

    def abandon(self, sim):
        self.close_combat(sim)
        fight = self._fights.get(sim)
        if fight is not None:
            fight.abandoned = True
            self._release(fight)

    @staticmethod
    def _release(fight):
        # Original Unit providers may capture the simulator; weak keys alone
        # do not break a strong value -> original -> simulator cycle.
        fight.owners.clear()
        fight.seen.clear()
        fight.callback = None
        fight.actual_result = None

    def prepare_settlement(self, sim, result, *, authority):
        fight = self._fights.get(sim)
        if fight is None:
            return None
        if (
            authority is not self._authority
            or fight.abandoned
            or fight.settled
            or result is not fight.actual_result
            or result.settlement_token is not sim._settlement_token
            or result.log is not sim.log
        ):
            raise ValueError(
                "native forge settlement requires actual unsettled simulator result"
            )
        updates = []
        for capture in fight.owners:
            player = capture.player
            if not capture.initial_states:
                continue
            states = player.native_ornn_states
            if states is None or any(
                states.get(uid) is not state
                for uid, state in capture.initial_states.items()
            ):
                raise ValueError(
                    "native forge original owned history changed before settlement"
                )
            projected = dict(states)
            for uid, state in capture.initial_states.items():
                projected[uid] = settle_forge_damage(
                    state,
                    owner_army_uid=player.player_id,
                    original_owned_uid=uid,
                    combat_epoch=fight.epoch,
                    receipts=tuple(capture.receipts[uid]),
                )
            updates.append((player, states, MappingProxyType(projected)))
        plan = OrnnSettlementPlan(tuple(updates))
        self._plans[plan] = (
            ref(sim),
            fight,
            tuple((player, tuple(before.items())) for player, before, after in updates),
        )
        return plan

    def validate_settlement(self, plan, *, authority):
        if plan is None:
            return
        witness = self._plans.get(plan)
        if authority is not self._authority or witness is None:
            raise ValueError("native forge settlement plan lacks actual authority")
        simulation, fight, snapshots = witness
        sim = simulation()
        if (
            sim is None
            or self._fights.get(sim) is not fight
            or fight.settled
            or fight.abandoned
            or fight.actual_result is None
        ):
            raise ValueError("native forge settlement plan is stale/replayed")
        if any(
            player.native_ornn_states is not before
            for player, before, after in plan.owners
        ) or any(
            tuple(player.native_ornn_states.items()) != entries
            for player, entries in snapshots
        ):
            raise ValueError(
                "native forge original owned history changed before settlement"
            )

    def commit_settlement(self, plan, *, authority):
        if plan is None:
            return ()
        self.validate_settlement(plan, authority=authority)
        simulation, fight, _snapshots = self._plans.pop(plan)
        sim = simulation()
        self.close_combat(sim)
        fight.settled = True
        for capture in fight.owners:
            self._previous_pvp[capture.player.player_id] = capture.is_pvp
        for player, _before, states in plan.owners:
            player.native_ornn_states = dict(states)
        self._release(fight)
        return tuple(player.player_id for player, before, states in plan.owners)

    def settle(self, sim, result, *, authority):
        return self.commit_settlement(
            self.prepare_settlement(sim, result, authority=authority),
            authority=authority,
        )


def close(sim):
    coordinator = getattr(sim, "_native_ornn_coordinator", None)
    if coordinator is not None:
        coordinator.close_combat(sim)


def capture_result(sim, result):
    coordinator = getattr(sim, "_native_ornn_coordinator", None)
    if coordinator is None:
        return
    fight = coordinator._fights.get(sim)
    if fight is None:
        return
    if fight.actual_result is not None and fight.actual_result is not result:
        raise ValueError("native forge actual result already captured")
    if (
        getattr(sim, "_native_artifact_result_witness", None) is not result
        or result.settlement_token is not sim._settlement_token
        or result.log is not sim.log
    ):
        raise ValueError("native forge result witness differs")
    fight.actual_result = result
