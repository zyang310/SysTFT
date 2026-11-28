"""Explicit owner augment identity projection into combat (161.69)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class DeathIdentity:
    sim: object
    unit: object
    generation: int
    serial: int
    position: object


def owner_augment_ids(player):
    if player.data.combat_children is None:
        return ()
    augments = tuple(player.augments)
    if (any(player.data.augments.get(augment.id) is not augment for augment in augments)
            or len({augment.id for augment in augments}) != len(augments)):
        raise ValueError('combat owner augments require unique actual catalog definitions')
    return tuple(sorted(augment.id for augment in augments))
