"""Owned forage policy facts and complete transaction identity (161.70)."""
from engine.set18_teemo import native_profile
from engine.teemo_forage import available_rerolls
from engine.teemo_transport import (
    capture_native_teemo,
    collection_outcomes,
    economic_context_known,
)


def owned_fingerprint(player):
    if native_profile(player.data) is None:
        return ()
    maximum, state = capture_native_teemo(player)
    identities = tuple((unit.uid, unit.native_owned_actor_id) for unit in
                       (*player.board.values(), *(v for v in player.bench if v is not None)))
    return (maximum, state, identities)


def _bounded(value):
    return value / (1 + value)


def policy_facts(player):
    profile = native_profile(player.data)
    if profile is None:
        return ()
    maximum, state = capture_native_teemo(player)
    ids = tuple(unit.native_owned_actor_id for unit in
                (*player.board.values(), *(v for v in player.bench if v is not None)))
    known = state.known
    cap = profile['Forage']['MaxSelectedGreenPerGame']
    outcomes = collection_outcomes(state)
    pending = tuple(sum(actor.phase == 'ground' and actor.color == color
                        for actor in state.collectibles) for color in ('red', 'green', 'yellow'))
    return (float(maximum is not None), _bounded(maximum) if maximum is not None else 0,
            (maximum - player.hp) / maximum if maximum else 0,
            float(known), float(economic_context_known(state, ids)),
            max(cap - state.selected_green, 0) / cap if known else 0,
            _bounded(available_rerolls(player)), *(_bounded(value) for value in pending),
            _bounded(outcomes['fulfilled']), _bounded(outcomes['unknown']),
            _bounded(sum(state.issued_color_counts)))
