"""Bind known owned scalar facts without inventing imported native context."""

from dataclasses import replace

from engine.native_artifacts import NativeArtifactSourceContext


def current_owner_context(player):
    context = player.native_artifact_planning_context
    if context is None:
        return None
    if type(context) is not NativeArtifactSourceContext:
        raise ValueError("native owner context must be typed or unknown")
    clock = getattr(player, "native_armory_state", None)
    time = (
        clock.planning_clock
        if clock is not None and clock.known
        else context.world_time
    )
    return replace(
        context,
        army_gold=player.gold if context.army_gold is not None else None,
        world_time=time,
    )


def owned_inventory_identity(player):
    if player.data.native_artifacts is None:
        return ()
    states = player.native_ornn_states
    return (
        player.native_artifact_ledger,
        player.native_artifact_bag_refs,
        player.native_armory_state,
        None if states is None else tuple(sorted(states.items())),
        current_owner_context(player),
        tuple(
            (unit.uid, unit.native_owned_actor_id, unit.native_artifact_refs)
            for unit in player.all_units
        ),
    )


def bind_owned_unit(player, unit):
    if player.data.native_artifacts is None:
        return
    unit.native_artifact_defaults = player.data.native_artifacts.constructor_defaults
    from engine.native_hull import facts_for_unit

    unit.native_artifact_planning_fact_provider = lambda: facts_for_unit(player, unit)
    unit.set_native_artifact_context(
        current_owner_context(player), provider=lambda: current_owner_context(player)
    )


def enter_planning(player, round_id):
    """Only an actual Match planning entry supplies a new known round."""
    if player.data.native_artifacts is None:
        return None
    context = current_owner_context(player)
    if context is None:
        context = NativeArtifactSourceContext(army_uid=player.player_id)
    if context is not None:
        context = replace(
            context,
            stage=round_id.stage,
            round_in_stage=round_id.round,
            phase=player.data.native_ornn.forge_program["planning_phase"],
            combat_epoch=None,
            actual_pvp=None,
        )
        player.native_artifact_planning_context = context
    for unit in player.all_units:
        bind_owned_unit(player, unit)
    return context


def project_fresh_actor_history(player, unit):
    """An actual kept new owned actor has fresh history; imports never call this."""
    if player.data.native_artifacts is None:
        return player.native_ornn_states
    ability = unit.champion.ability
    if ability is None or "OrnnNative" not in ability.params:
        return player.native_ornn_states
    from engine.set18_ornn import fresh_ornn_state

    uid = unit.native_owned_actor_id
    if uid is None:
        raise ValueError("fresh native owned actor requires logical identity")
    states = (
        {} if player.native_ornn_states is None else dict(player.native_ornn_states)
    )
    if uid in states:
        raise ValueError("fresh native owned actor history already exists")
    states[uid] = fresh_ornn_state(
        player.data.native_ornn, original_owned_uid=uid, owner_army_uid=player.player_id
    )
    return states
