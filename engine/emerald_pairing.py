"""Owned Emerald choice and actual-board projection (doc 99 entry 161.39)."""

from engine.hexgrid import axial_to_offset, offset_to_axial

TRAIT = "DA_Emerald18"
EFFECT = "ability_DA_Taric18"


def enabled(data):
    return TRAIT in data.traits


def native(unit):
    return (
        not unit.is_summon
        and TRAIT in unit.champion.traits
        and unit.champion.ability is not None
        and unit.champion.ability.effect_id == EFFECT
    )


def source_for(player):
    candidates = [(h, u) for h, u in player.board.items() if native(u)]
    return (
        min(candidates, key=lambda x: (-x[1].star_level, -x[1].champion.cost, x[0]))[1]
        if candidates
        else None
    )


def can_set(player, unit):
    if not player.alive or not enabled(player.data):
        return False
    if unit is None:
        return any(u.emerald_choice for u in player.all_units)
    source = source_for(player)
    return (
        source is not None
        and unit is not source
        and not unit.is_summon
        and not unit.emerald_choice
        and any(u is unit for u in player.all_units)
    )


def set_choice(player, unit):
    from engine.player import IllegalAction

    if not can_set(player, unit):
        raise IllegalAction("illegal Emerald partner")
    for u in player.all_units:
        u.emerald_choice = u is unit


def activate(team, board):
    for u in team:
        u.emerald_partner_uid = None
    candidates = [u for u in team if native(u) and u.position is not None]

    def own_position(u):
        row, col = axial_to_offset(u.position)
        if u.team == 1:
            row, col = board.rows - 1 - row, board.cols - 1 - col
        return offset_to_axial(row, col)

    if not candidates:
        return
    source = min(
        candidates,
        key=lambda u: (-u.combat_level, -u.champion.cost, own_position(u), u.uid),
    )
    partners = [
        u
        for u in team
        if u is not source
        and u.emerald_choice
        and not u.is_summon
        and u.position is not None
    ]
    if partners:
        source.emerald_partner_uid = min(
            partners, key=lambda u: (own_position(u), u.uid)
        ).uid


def next_choice(player):
    source = source_for(player)
    if source is None:
        return None
    candidates = [
        (h, u) for h, u in player.board.items() if u is not source and not u.is_summon
    ]
    if not candidates:
        return None
    unit = min(candidates, key=lambda x: (-x[1].star_level, -x[1].champion.cost, x[0]))[
        1
    ]
    return unit if can_set(player, unit) else None


def choose_for_teacher(player):
    unit = next_choice(player)
    if unit is not None:
        set_choice(player, unit)
