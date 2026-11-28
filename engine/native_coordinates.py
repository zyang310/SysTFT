"""Exact forced coordinate primitive; occupancy is a declared headless model."""

from engine.hexgrid import Hex


def preflight(sim, target, destination):
    if (
        target is None
        or type(target.uid) is not int
        or type(target._combat_generation) is not int
        or target._combat_generation < 0
        or target.position not in sim.board
        or sim.by_uid.get(target.uid) is not target
        or sim._prepared_unit_generations.get(target.uid)
        != (target, target._combat_generation)
    ):
        raise ValueError("forced coordinate requires actual prepared original")
    if (
        type(destination) is not Hex
        or type(destination.q) is not int
        or type(destination.r) is not int
        or destination not in sim.board
    ):
        raise ValueError("forced coordinate requires exact representable board hex")
    if destination in sim.occupied and destination != target.position:
        raise ValueError("forced coordinate destination is occupied")


def force_coordinate(sim, target, destination, *, source_label):
    preflight(sim, target, destination)
    if type(source_label) is not str or not source_label:
        raise ValueError("forced coordinate requires actual command identity")
    if not target.alive or target.current_hp <= 0 or target.position == destination:
        return False
    from engine.combat import EventKind

    sim.close_attack_session(target)
    target.position = destination
    sim._attack_sessions.invalidate_ineligible()
    sim.log.add(
        sim.t,
        sim.tick_index,
        EventKind.MOVE,
        target,
        to=str(destination),
        via=source_label,
    )
    return True
