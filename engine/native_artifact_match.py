"""Authenticated physical-artifact fight binding and atomic owned settlement.

Owned roster hero classification, combat-local neutral army identities, and
one callback per actual engine result are
explicit simulator projections. No inventory, physical item or history is minted.
"""

from dataclasses import dataclass, field, replace
from types import MappingProxyType
from weakref import WeakKeyDictionary, ref

from engine.native_artifact_integration import ArtifactActorBinding, NativeArtifactPort
from engine.native_artifact_loot import project_requests
from engine.native_artifact_ownership import (
    ArtifactCombatView,
    ArtifactReceipt,
    apply_item_settlement,
)
from engine.native_artifacts import (
    FISHBONES_PROGRAM_ID,
    GAMBLER_PROGRAM_ID,
    NativeArtifactSourceContext,
    UnknownArtifactContext,
    _number,
    create_runtime,
    freeze_json,
    parse_fishbones_program_state,
    parse_gambler_program_state,
)
from engine.native_context import current_owner_context
from engine.native_inventory import capture_inventory_history, validate_owned_inventory


def _require(value, message):
    if not value:
        raise ValueError("artifact coordinator: " + message)


def _unit_snapshot(unit):
    return (
        unit,
        unit.native_owned_actor_id,
        unit.champion,
        unit.star_level,
        tuple(unit.items),
        unit.native_artifact_refs,
        tuple(unit.item_grants),
        tuple(unit.temporary_item_grants),
        unit.temporary_ownership_known,
        unit.temporary_unit_lease,
    )


def _inventory_snapshot(player):
    # No HP/position/generation snapshot: genuine combat changes these fields.
    # Independent Ornn state is validated but not pinned to an old identity.
    capture_inventory_history(player)
    context = current_owner_context(player)
    if context is not None:
        context = tuple(
            (name, getattr(context, name))
            for name in context.__dataclass_fields__
            if name != "army_gold"
        ) + (("army_gold_known", context.army_gold is not None),)
    return (
        tuple((slot, _unit_snapshot(unit)) for slot, unit in player.board.items()),
        tuple(None if unit is None else _unit_snapshot(unit) for unit in player.bench),
        tuple(player.item_bag),
        player.native_artifact_bag_refs,
        context,
    )


def _same_snapshot(before, after):
    if (
        before[3:] != after[3:]
        or len(before[0]) != len(after[0])
        or len(before[1]) != len(after[1])
    ):
        return False

    def same_unit(a, b):
        return (a is None and b is None) or (
            a is not None
            and b is not None
            and a[0] is b[0]
            and a[2] is b[2]
            and a[1:2] == b[1:2]
            and a[3:] == b[3:]
            and all(x is y for x, y in zip(a[4], b[4], strict=True))
        )

    return (
        all(
            a[0] == b[0] and same_unit(a[1], b[1])
            for a, b in zip(before[0], after[0], strict=True)
        )
        and all(same_unit(a, b) for a, b in zip(before[1], after[1], strict=True))
        and len(before[2]) == len(after[2])
        and all(a is b for a, b in zip(before[2], after[2], strict=True))
    )


@dataclass(frozen=True)
class ArtifactOwnerProjection:
    player: object
    before_ledger: object
    after_ledger: object
    before_loot: object
    after_loot: object


@dataclass(frozen=True)
class ArtifactSettlementPlan:
    epoch: int
    owners: tuple[ArtifactOwnerProjection, ...]


@dataclass
class ArtifactCapture:
    epoch: int
    round_id: object
    owners: tuple
    snapshots: tuple
    port: object = None
    runtime: object = None
    actual_result: object = None
    history: object = None
    requests: tuple = ()
    pending: object = None
    closed: bool = False
    settled: bool = False
    abandoned: bool = False
    simulation: object = None
    generations: tuple = ()
    before_ledgers: tuple = ()
    before_loot: tuple = ()
    donors: tuple = field(default_factory=tuple)
    gold_providers: tuple = ()
    qualifications: frozenset[str] = frozenset()


class ArtifactCoordinator:
    def __init__(self, data, players, *, authority, round_getter):
        _require(
            authority is not None and callable(round_getter),
            "explicit authority/round required",
        )
        players = tuple(players)
        _require(len({id(p) for p in players}) == len(players), "duplicate owner")
        ids = [p.player_id for p in players]
        _require(
            all(type(i) is int and i >= 0 for i in ids) and len(set(ids)) == len(ids),
            "owner identities differ",
        )
        _require(all(p.data is data for p in players), "owner source data differs")
        self.data, self.players = data, players
        self._authority, self._round_getter = authority, round_getter
        self._fights = WeakKeyDictionary()
        self._next_epoch = 1

    def _authority_check(self, authority, round_id):
        _require(
            authority is self._authority and self._round_getter() == round_id,
            "actual current round authority required",
        )

    def _owner_inventory(self, player):
        view = validate_owned_inventory(player)
        physical = any(
            item.native_artifact is not None for item in player.item_bag
        ) or any(
            item.native_artifact is not None
            for unit in (*player.board.values(), *filter(None, player.bench))
            for item in unit.items
        )
        if physical and not view.known:
            raise UnknownArtifactContext(
                "artifact physical inventory/history is unobserved"
            )
        if physical:
            for instance in view.ledger.instances.values():
                if instance.location == "retired":
                    continue
                for key in self.data.native_artifacts.constructor_defaults[
                    "item_attributes"
                ]:
                    if key not in instance.history:
                        raise UnknownArtifactContext(
                            "artifact imported item attributes are unobserved"
                        )
                    _number(instance.history[key], "known owned item " + key)
                profile = self.data.native_artifacts.profiles[instance.item_id]
                parser = {
                    GAMBLER_PROGRAM_ID: parse_gambler_program_state,
                    FISHBONES_PROGRAM_ID: parse_fishbones_program_state,
                }.get(profile.runtime_family)
                if parser is not None:
                    programs = instance.history.get("program_state", {})
                    if profile.runtime_family not in programs:
                        raise UnknownArtifactContext(
                            "artifact imported program history is unobserved"
                        )
                    parser(programs[profile.runtime_family])

        snapshot = _inventory_snapshot(player)
        return view, snapshot

    def _context(self, player, round_id, epoch, is_pvp):
        context = current_owner_context(player)
        if context is None:
            context = NativeArtifactSourceContext(army_uid=player.player_id)
        _require(context.army_uid in (None, player.player_id), "foreign source context")
        return replace(
            context,
            army_uid=player.player_id,
            stage=round_id.stage,
            round_in_stage=round_id.round,
            phase=self.data.native_ornn.forge_program["combat_phase"],
            phase_epoch=epoch,
            combat_epoch=epoch,
            actual_pvp=is_pvp,
        )

    def bind_combat(self, sim, round_id, owners, *, authority, is_pvp):
        if self.data.native_artifacts is None:
            return None
        if not any(
            item.native_artifact is not None
            for unit in sim.units
            for item in unit.items
        ):
            return None
        self._authority_check(authority, round_id)
        _require(
            type(is_pvp) is bool and sim.data is self.data, "combat source/kind differs"
        )
        _require(
            sim not in self._fights
            and getattr(sim, "_native_artifact_coordinator", None) is None,
            "fight already bound",
        )
        owners = tuple(owners)
        _require(
            owners and all(type(row) is tuple and len(row) == 2 for row in owners),
            "owner sides required",
        )
        _require(
            all(
                type(side) is int
                and side in (0, 1)
                and any(player is p for p in self.players)
                for side, player in owners
            ),
            "foreign owner/side",
        )
        _require(
            len({side for side, _ in owners}) == len(owners)
            and len({id(p) for _, p in owners}) == len(owners),
            "duplicate owner side",
        )
        validated = {id(p): self._owner_inventory(p) for _, p in owners}
        # Resolve every prepared original before changing context or installing a runtime.
        actors, participating, donors = {}, {}, {}
        owned_sides = dict(owners)
        for side, team in enumerate(sim.teams):
            expected = owned_sides.get(side)
            if expected is not None:
                _require(
                    len(team) == len(expected.board)
                    and all(
                        any(unit is u for u in team) for unit in expected.board.values()
                    ),
                    "exact original owner board required",
                )
            for unit in team:
                _require(
                    sim.by_uid.get(unit.uid) is unit
                    and sim._prepared_unit_generations.get(unit.uid)
                    == (unit, unit._combat_generation),
                    "prepared original actor required",
                )
                _require(
                    unit.uid not in actors and unit.team == side,
                    "actor side/identity differs",
                )
                if expected is not None:
                    player, original, economic = expected, unit, True
                else:
                    matches = [
                        (p, original)
                        for p in self.players
                        for original in p.board.values()
                        if unit is not original
                        and unit.native_owned_actor_id is not None
                        and original.native_owned_actor_id == unit.native_owned_actor_id
                    ]
                    if matches:
                        _require(
                            len(matches) == 1 and is_pvp,
                            "ghost donor identity ambiguous",
                        )
                        player, original = matches[0]
                        _require(
                            not any(player is p for _, p in owners),
                            "owner cannot also be ghost donor",
                        )
                        _require(
                            unit.champion is original.champion
                            and unit.star_level == original.star_level
                            and unit.native_artifact_refs
                            == original.native_artifact_refs
                            and len(unit.items) == len(original.items)
                            and all(
                                a is b
                                for a, b in zip(unit.items, original.items, strict=True)
                            ),
                            "ghost equipment/profile differs",
                        )
                        if id(player) not in validated:
                            validated[id(player)] = self._owner_inventory(player)
                        donors[id(player)] = player
                        economic = False
                    else:
                        _require(
                            not is_pvp
                            and self.data.creeps.get(unit.champion.id) is unit.champion
                            and not unit.items
                            and not any(
                                x is not None for x in unit.native_artifact_refs
                            ),
                            "unbound actor is not actual source neutral",
                        )
                        actors[unit.uid] = ArtifactActorBinding(
                            unit,
                            unit._combat_generation,
                            max((p.player_id for p in self.players), default=-1)
                            + 1
                            + side,
                            None,
                            False,
                            "combat",
                        )
                        continue
                logical = original.native_owned_actor_id
                if any(item.native_artifact is not None for item in unit.items):
                    _require(
                        type(logical) is int, "physical holder logical identity unknown"
                    )
                actors[unit.uid] = ArtifactActorBinding(
                    unit,
                    unit._combat_generation,
                    player.player_id,
                    logical,
                    True,
                    "owned" if logical is not None else "combat",
                )
                participating[unit.uid] = (unit, player, economic)
        _require(
            len(actors) == len(sim.units)
            and all(
                actors.get(u.uid, None) is not None and actors[u.uid].original is u
                for u in sim.units
            ),
            "all actual combat actors must be bound",
        )
        epoch = self._next_epoch
        contexts = {
            id(p): self._context(p, round_id, epoch, is_pvp)
            for _, p, _ in participating.values()
        }
        views = []
        for unit, player, economic in participating.values():
            ledger = player.native_artifact_ledger
            for item, physical in zip(
                unit.items, unit.native_artifact_refs, strict=True
            ):
                if item.native_artifact is None:
                    continue
                _require(
                    item.native_artifact
                    is self.data.native_artifacts.profiles[item.id],
                    "exact catalog profile required",
                )
                instance = ledger.instances[physical]
                views.append(
                    ArtifactCombatView(instance, epoch, contexts[id(player)], economic)
                )
        capture = ArtifactCapture(
            epoch,
            round_id,
            owners,
            tuple(validated[id(p)][1] for _, p in owners),
            simulation=ref(sim),
            generations=tuple((u, u._combat_generation) for u in sim.units),
            before_ledgers=tuple(p.native_artifact_ledger for _, p in owners),
            before_loot=tuple(p.native_loot_state for _, p in owners),
            donors=tuple(
                (p, p.native_artifact_ledger, validated[id(p)][1])
                for p in donors.values()
            ),
        )
        old_contexts = [
            (
                unit,
                unit._native_artifact_combat_context,
                unit.native_artifact_combat_gold_provider,
            )
            for unit, _, _ in participating.values()
        ]
        port = None
        try:
            providers = []
            simulation = ref(sim)
            for unit, player, economic in participating.values():
                context = contexts[id(player)]
                unit._native_artifact_combat_context = context
                if economic and context.army_gold is not None:
                    generation = unit._combat_generation

                    def gold_provider(unit=unit, player=player, generation=generation):
                        current = simulation()
                        if (
                            current is None
                            or current.by_uid.get(unit.uid) is not unit
                            or unit._combat_generation != generation
                            or current._prepared_unit_generations.get(unit.uid)
                            != (unit, generation)
                        ):
                            raise UnknownArtifactContext(
                                "artifact live Gold original owner changed"
                            )
                        return player.gold

                    providers.append(
                        (unit, gold_provider, unit.native_artifact_combat_gold_provider)
                    )
                    unit.native_artifact_combat_gold_provider = gold_provider
                unit._invalidate()
            capture.gold_providers = tuple(providers)
            if views:
                port = NativeArtifactPort(sim, actors)
                capture.port = port
                capture.runtime = create_runtime(
                    sim, self.data.native_artifacts, views, port
                )
        except Exception:
            # Restore known planning/caller context before cleanup derives stats.
            for unit, old, provider in old_contexts:
                unit._native_artifact_combat_context = old
                unit.native_artifact_combat_gold_provider = provider
                unit._invalidate()
            if port is not None:
                port.close()
            raise
        self._fights[sim] = capture
        sim._native_artifact_coordinator = self
        self._next_epoch += 1
        return capture

    def capture_result(self, sim, result):
        capture = self._fights.get(sim)
        _require(
            capture is not None and not capture.abandoned and not capture.settled,
            "unknown/closed fight result",
        )
        _require(
            result is not None
            and result is getattr(sim, "_native_artifact_result_witness", None)
            and result.settlement_token is sim._settlement_token
            and result.log is sim.log,
            "actual transient result witness required",
        )
        _require(
            capture.actual_result is None or capture.actual_result is result,
            "result already captured",
        )
        if capture.actual_result is result:
            return
        _require(
            all(
                unit.native_artifact_combat_gold_provider is provider
                for unit, provider, previous in capture.gold_providers
            ),
            "actual live Gold provider changed before capture",
        )
        history = {} if capture.port is None else dict(capture.port.history_updates())
        if capture.runtime is not None:
            for uid, programs in capture.runtime.program_state_updates().items():
                prior = dict(history.get(uid, {}))
                original = capture.runtime.views[uid].instance.history.get(
                    "program_state", {}
                )
                prior["program_state"] = {
                    **original,
                    **prior.get("program_state", {}),
                    **programs,
                }
                history[uid] = prior
        capture.history = MappingProxyType(
            {uid: freeze_json(value) for uid, value in history.items()}
        )
        capture.requests = () if capture.port is None else capture.port.world_requests()
        capture.qualifications = (
            frozenset()
            if capture.port is None
            else capture.port.protocol_qualifications
        )
        capture.actual_result = result
        self.close_combat(sim)

    def close_combat(self, sim):
        capture = self._fights.get(sim)
        if capture is not None and not capture.closed:
            try:
                if capture.port is not None:
                    capture.port.close()
            finally:
                for unit, provider, previous in capture.gold_providers:
                    if unit.native_artifact_combat_gold_provider is provider:
                        unit.native_artifact_combat_gold_provider = previous
                capture.gold_providers = ()
                capture.closed = True

    def observe_pve_loot_progress(self, sim, player, before, after, *, authority):
        """Advance the loot snapshot only for an admitted original NPC event."""
        from engine.native_loot import OwnedLootState

        _require(authority is self._authority, "owned PvE loot authority required")
        capture = self._fights.get(sim)
        if capture is None:
            return
        self._authority_check(authority, capture.round_id)
        _require(not capture.closed and not capture.abandoned and not capture.settled and capture.pending is None,
                 "PvE loot progress requires a live fight before settlement")
        (index,) = (i for i, (side, owner) in enumerate(capture.owners) if side == 0 and owner is player)
        key = (capture.round_id.stage, capture.round_id.round)
        _require(type(before) is OwnedLootState and type(after) is OwnedLootState
                 and before is capture.before_loot[index] and before is player.native_loot_state
                 and before.owner_id == after.owner_id == player.player_id
                 and before.policy_digest == after.policy_digest
                 and before.round_id == after.round_id == key and after.revision > before.revision,
                 "PvE loot progress differs from the original owner snapshot")
        capture.before_loot = (*capture.before_loot[:index], after, *capture.before_loot[index + 1:])

    def _preflight(self, capture):
        self._authority_check(self._authority, capture.round_id)
        _require(
            not capture.abandoned and not capture.settled, "fight already consumed"
        )
        sim = capture.simulation()
        _require(sim is not None, "original simulator released")
        _require(
            all(
                sim.by_uid.get(u.uid) is u and u._combat_generation == generation
                for u, generation in capture.generations
            ),
            "combat original generation changed",
        )
        for index, (_, player) in enumerate(capture.owners):
            _require(
                player.native_artifact_ledger is capture.before_ledgers[index]
                and player.native_loot_state is capture.before_loot[index],
                "original ledger/loot changed",
            )
            self._owner_inventory(player)
            _require(
                _same_snapshot(capture.snapshots[index], _inventory_snapshot(player)),
                "owned physical inventory/history changed",
            )
        for player, ledger, snapshot in capture.donors:
            _require(
                player.native_artifact_ledger is ledger
                and _same_snapshot(snapshot, _inventory_snapshot(player)),
                "readonly donor history changed",
            )
        return sim

    def prepare_settlement(self, sim, result, *, authority):
        _require(authority is self._authority, "settlement authority differs")
        capture = self._fights.get(sim)
        _require(
            capture is not None
            and result is capture.actual_result
            and result is not None
            and result.settlement_token is sim._settlement_token
            and result.log is sim.log,
            "actual captured result required",
        )
        self._preflight(capture)
        if capture.pending is not None:
            return capture.pending
        updates = []
        for index, (_, player) in enumerate(capture.owners):
            ledger = capture.before_ledgers[index]
            projected = ledger
            if capture.runtime is not None:
                for uid, view in capture.runtime.views.items():
                    if (
                        not view.economic_authority
                        or view.instance.owner_army_uid != player.player_id
                    ):
                        continue
                    receipt = ArtifactReceipt(
                        f"artifact-result:{player.player_id}:{capture.epoch}:{uid}",
                        uid,
                        player.player_id,
                        view.instance.holder_uid,
                        view.instance.generation,
                        capture.epoch,
                        True,
                        gold_delta=0,
                        history_updates=capture.history.get(uid, {}),
                    )
                    projected = apply_item_settlement(
                        projected,
                        original_instance_uid=uid,
                        combat_epoch=capture.epoch,
                        expected_generation=view.instance.generation,
                        authorized_receipts=(receipt,),
                    ).ledger
            requests = tuple(
                r for r in capture.requests if r.owner_army_uid == player.player_id
            )
            before_loot = capture.before_loot[index]
            after_loot = before_loot
            if requests:
                if before_loot is None:
                    raise UnknownArtifactContext(
                        "artifact owned loot history is unobserved"
                    )
                after_loot = project_requests(
                    self.data.loot_rules,
                    before_loot,
                    requests,
                    owner_army_uid=player.player_id,
                )
            updates.append(
                ArtifactOwnerProjection(
                    player, ledger, projected, before_loot, after_loot
                )
            )
        plan = ArtifactSettlementPlan(capture.epoch, tuple(updates))
        capture.pending = plan
        return plan

    def validate_settlement(self, plan, *, authority):
        _require(
            authority is self._authority and type(plan) is ArtifactSettlementPlan,
            "exact settlement plan/authority required",
        )
        captures = [v for v in self._fights.values() if v.pending is plan]
        _require(len(captures) == 1, "foreign/copied/consumed plan")
        self._preflight(captures[0])
        return True

    def commit_settlement(self, plan, *, authority):
        self.validate_settlement(plan, authority=authority)
        capture = next(v for v in self._fights.values() if v.pending is plan)
        # No callbacks/RNG/validation between publications; every owner passed above.
        for owner in plan.owners:
            owner.player.native_artifact_ledger = owner.after_ledger
            owner.player.native_loot_state = owner.after_loot
        capture.settled = True
        self._release(capture)
        return tuple(owner.player.player_id for owner in plan.owners)

    def settle(self, sim, result, *, authority):
        return self.commit_settlement(
            self.prepare_settlement(sim, result, authority=authority),
            authority=authority,
        )

    def abandon(self, sim):
        capture = self._fights.get(sim)
        if capture is not None and not capture.settled:
            self.close_combat(sim)
            capture.abandoned = True
            self._release(capture)

    @staticmethod
    def _release(capture):
        capture.owners = capture.snapshots = capture.generations = ()
        capture.before_ledgers = capture.before_loot = capture.donors = ()
        capture.port = capture.runtime = capture.actual_result = capture.pending = (
            capture.history
        ) = None
        capture.requests = ()


def capture_result(sim, result):
    coordinator = getattr(sim, "_native_artifact_coordinator", None)
    if coordinator is not None:
        coordinator.capture_result(sim, result)


def abandon(sim):
    coordinator = getattr(sim, "_native_artifact_coordinator", None)
    if coordinator is not None:
        coordinator.abandon(sim)
