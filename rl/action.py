"""Action space definition and action -> engine-call mapping (doc 03 sec 3.2).

The planning phase is modelled as a short sub-episode: the agent takes up to
``max_actions_per_round`` discrete actions, each returning a fresh observation,
and ends early with ``END_PLANNING``. That avoids a combinatorial joint action
space and makes masking trivial (doc 03 sec 3.2).

The action space is a flat ``Discrete(n)`` laid out as contiguous blocks:

    [ BUY x shop_slots ]
    [ SELL x (board_hexes + bench_slots) ]
    [ MOVE x (board_hexes + bench_slots)^... ]  -- see below
    [ EQUIP x (item_bag_slots * unit_slots) ]
    [ PICK_AUGMENT x augment_choices ]
    [ PICK_OFFERING x realm_offerings ]
    [ REROLL ][ BUY_XP ][ END_PLANNING ]

``MOVE`` is the only combinatorially awkward one. A full from x to product over
37 slots would be ~1400 actions, so it is decomposed into a two-step
*select-then-place* interaction: ``SELECT(slot)`` marks a unit, and the next
``PLACE(slot)`` moves it there. That keeps the space at O(slots) rather than
O(slots^2) and mirrors how a human drags a unit.

Every action validates through ``PlayerState``, which raises
:class:`~engine.player.IllegalAction`; the mask exists so a well-behaved agent
never triggers one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from typing import TYPE_CHECKING

from engine.hexgrid import Hex
from engine.player import IllegalAction, PlayerState

if TYPE_CHECKING:
    from engine.shop import SharedPool


class ActionKind(IntEnum):
    BUY = 0
    SELL = 1
    SELECT = 2
    PLACE = 3
    EQUIP = 4
    REROLL = 5
    BUY_XP = 6
    END_PLANNING = 7
    PICK_AUGMENT = 8
    PICK_OFFERING = 9
    SET_ALPHA = 10
    SET_EMERALD = 11
    CHOOSE_COMPONENT_ANVIL = 12
    SET_SPRYKIN_RIDER = 13
    CHOOSE_NATIVE_ARTIFACT = 14
    CHOOSE_LUCKY_CHEST = 15
    MOVE_ELDERWOOD_PLANT = 16
    BUY_WISP = 17


SPRYKIN_RIDER_MODES = ('ordinary', 'augment')


@dataclass(frozen=True)
class Action:
    """A decoded action: a kind plus up to two operands."""

    kind: ActionKind
    a: int = 0
    b: int = 0

    def __repr__(self) -> str:
        if self.kind in (ActionKind.REROLL, ActionKind.BUY_XP, ActionKind.END_PLANNING):
            return self.kind.name
        if self.kind in (ActionKind.PICK_AUGMENT, ActionKind.PICK_OFFERING):
            return f"{self.kind.name}(choice={self.a})"
        if self.kind is ActionKind.EQUIP:
            return f"{self.kind.name}(item={self.a}, unit={self.b})"
        if self.kind is ActionKind.MOVE_ELDERWOOD_PLANT:
            return f"{self.kind.name}(plant={self.a}, board_slot={self.b})"
        return f"{self.kind.name}({self.a})"


class ActionSpace:
    """Flat discrete action space, built from the loaded config's dimensions.

    Slot indexing, used by SELL / SELECT / PLACE:

    * ``0 .. board_slots-1``            -- board hexes, in sorted own-frame order
    * ``board_slots .. board_slots+bench_size-1`` -- bench slots
    """

    def __init__(
        self,
        config,
        item_bag_slots: int = 10,
        *,
        alpha_slots: int = 0,
        pairing: bool = False,
        anvil_choices: int = 0,
        sprykin_riders: bool = False,
        native_artifact_choices: int = 0,
        lucky_chest_choices: int = 0,
        elderwood_slots: int = 0,
        natural_wisps: bool = False,
    ) -> None:
        if type(sprykin_riders) is not bool:
            raise ValueError('Sprykin action capability flag must be boolean')
        if type(native_artifact_choices) is not int or native_artifact_choices < 0:
            raise ValueError("native artifact action count must be a nonnegative integer")
        self.native_artifact_choices = native_artifact_choices
        if type(lucky_chest_choices) is not int or lucky_chest_choices < 0:
            raise ValueError("Lucky Item Chest action count must be a nonnegative integer")
        self.lucky_chest_choices = lucky_chest_choices
        if type(elderwood_slots) is not int or elderwood_slots < 0:
            raise ValueError("Elderwood roster action count must be a nonnegative integer")
        self.elderwood_slots = elderwood_slots
        self.natural_wisps = natural_wisps
        self.sprykin_riders = sprykin_riders
        self.alpha_slots = alpha_slots
        self.pairing = pairing
        self.anvil_choices = anvil_choices
        self.shop_slots = config.shop_slots
        self.bench_size = config.bench_size
        self.board_slots = 0  # filled in by bind_board
        self.item_bag_slots = item_bag_slots
        self.config = config
        # One action per augment choice. Sized from the config even when
        # augments are disabled, so the observation and action layouts do not
        # silently change shape with a data edit; the extra actions are simply
        # never legal.
        self.augment_choices = config.augments.choices
        # Sized for the largest line-up the draft can produce: one offering
        # per seat plus the spares that make the last pick a real choice.
        self.realm_offerings = (
            config.round_structure.players + config.realm.extra_offerings
            if config.realm.enabled
            else 0
        )
        self._hexes: tuple[Hex, ...] = ()

    def bind_board(self, hexes: tuple[Hex, ...]) -> None:
        """Fix the board-hex ordering the slot indices refer to."""
        self._hexes = tuple(sorted(hexes))
        self.board_slots = len(self._hexes)
        self._build_offsets()

    def _build_offsets(self) -> None:
        self.unit_slots = self.board_slots + self.bench_size
        self.buy_offset = 0
        self.sell_offset = self.buy_offset + self.shop_slots
        self.select_offset = self.sell_offset + self.unit_slots
        self.place_offset = self.select_offset + self.unit_slots
        self.equip_offset = self.place_offset + self.unit_slots
        self.augment_offset = self.equip_offset + self.item_bag_slots * self.unit_slots
        self.offering_offset = self.augment_offset + self.augment_choices
        self.reroll_index = self.offering_offset + self.realm_offerings
        self.buy_xp_index = self.reroll_index + 1
        self.end_index = self.buy_xp_index + 1
        self.alpha_offset = self.end_index + 1
        self.emerald_offset = self.alpha_offset + self.alpha_slots * (
            self.unit_slots + 1
        )
        self.anvil_offset = self.emerald_offset + (self.unit_slots + 1 if self.pairing else 0)
        self.sprykin_offset = self.anvil_offset + self.anvil_choices
        self.native_artifact_offset = self.sprykin_offset + (len(SPRYKIN_RIDER_MODES) * (self.board_slots + 1)
                                       if self.sprykin_riders else 0)
        self.lucky_chest_offset = self.native_artifact_offset + self.native_artifact_choices
        self.elderwood_offset = self.lucky_chest_offset + self.lucky_chest_choices
        self.wisp_index = self.elderwood_offset + self.elderwood_slots * self.board_slots
        self.n = self.wisp_index + int(self.natural_wisps)

    # -- slot <-> location -------------------------------------------------

    def hex_for_slot(self, slot: int) -> Hex | None:
        if 0 <= slot < self.board_slots:
            return self._hexes[slot]
        return None

    def bench_index_for_slot(self, slot: int) -> int | None:
        if self.board_slots <= slot < self.unit_slots:
            return slot - self.board_slots
        return None

    def slot_for_hex(self, hex_: Hex) -> int:
        return self._hexes.index(hex_)

    def slot_for_bench(self, index: int) -> int:
        return self.board_slots + index

    # -- encode / decode --------------------------------------------------

    def decode(self, index: int) -> Action:
        if (self.sprykin_riders or self.native_artifact_choices or self.lucky_chest_choices or self.elderwood_slots) and type(index) is not int:
            raise ValueError('native action index must be a genuine integer')
        if not 0 <= index < self.n:
            raise ValueError(f"action {index} out of range 0..{self.n - 1}")
        if self.natural_wisps and index == self.wisp_index:
            return Action(ActionKind.BUY_WISP)
        if self.elderwood_slots and index >= self.elderwood_offset:
            plant, slot = divmod(index - self.elderwood_offset, self.board_slots)
            return Action(ActionKind.MOVE_ELDERWOOD_PLANT, plant, slot)
        if self.lucky_chest_choices and index >= self.lucky_chest_offset:
            return Action(ActionKind.CHOOSE_LUCKY_CHEST, index - self.lucky_chest_offset)
        if self.native_artifact_choices and index >= self.native_artifact_offset:
            return Action(ActionKind.CHOOSE_NATIVE_ARTIFACT,index-self.native_artifact_offset)
        if self.sprykin_riders and index >= self.sprykin_offset:
            mode, target = divmod(index - self.sprykin_offset, self.board_slots + 1)
            return Action(ActionKind.SET_SPRYKIN_RIDER, mode, target)
        if index >= self.anvil_offset:
            return Action(ActionKind.CHOOSE_COMPONENT_ANVIL, index - self.anvil_offset)
        if self.pairing and index >= self.emerald_offset:
            return Action(ActionKind.SET_EMERALD, index - self.emerald_offset)
        if index >= self.alpha_offset:
            ordinal, target = divmod(index - self.alpha_offset, self.unit_slots + 1)
            return Action(ActionKind.SET_ALPHA, ordinal, target)
        if index == self.end_index:
            return Action(ActionKind.END_PLANNING)
        if index == self.buy_xp_index:
            return Action(ActionKind.BUY_XP)
        if index == self.reroll_index:
            return Action(ActionKind.REROLL)
        if index >= self.offering_offset:
            return Action(ActionKind.PICK_OFFERING, index - self.offering_offset)
        if index >= self.augment_offset:
            return Action(ActionKind.PICK_AUGMENT, index - self.augment_offset)
        if index >= self.equip_offset:
            offset = index - self.equip_offset
            return Action(
                ActionKind.EQUIP, offset // self.unit_slots, offset % self.unit_slots
            )
        if index >= self.place_offset:
            return Action(ActionKind.PLACE, index - self.place_offset)
        if index >= self.select_offset:
            return Action(ActionKind.SELECT, index - self.select_offset)
        if index >= self.sell_offset:
            return Action(ActionKind.SELL, index - self.sell_offset)
        return Action(ActionKind.BUY, index - self.buy_offset)

    def encode(self, action: Action) -> int:
        match action.kind:
            case ActionKind.BUY_WISP:
                if not self.natural_wisps or action.a != 0 or action.b != 0:
                    raise ValueError("Wisp action is unavailable")
                return self.wisp_index
            case ActionKind.MOVE_ELDERWOOD_PLANT:
                if (type(action.kind) is not ActionKind or type(action.a) is not int or type(action.b) is not int
                        or not 0 <= action.a < self.elderwood_slots or not 0 <= action.b < self.board_slots):
                    raise ValueError("Elderwood plant move operands out of bounds")
                return self.elderwood_offset + action.a * self.board_slots + action.b
            case ActionKind.CHOOSE_LUCKY_CHEST:
                if (type(action.kind) is not ActionKind or type(action.a) is not int
                        or type(action.b) is not int or action.b != 0
                        or not 0 <= action.a < self.lucky_chest_choices):
                    raise ValueError("Lucky Item Chest choice operand out of bounds")
                return self.lucky_chest_offset + action.a
            case ActionKind.CHOOSE_NATIVE_ARTIFACT:
                if (type(action.kind) is not ActionKind or type(action.a) is not int
                        or type(action.b) is not int or action.b != 0
                        or not 0 <= action.a < self.native_artifact_choices):
                    raise ValueError("native artifact choice operand out of bounds")
                return self.native_artifact_offset + action.a
            case ActionKind.SET_SPRYKIN_RIDER:
                if (not self.sprykin_riders or type(action.kind) is not ActionKind
                        or type(action.a) is not int or type(action.b) is not int
                        or not 0 <= action.a < len(SPRYKIN_RIDER_MODES)
                        or not 0 <= action.b <= self.board_slots):
                    raise ValueError('Sprykin action operand out of bounds')
                return self.sprykin_offset + action.a * (self.board_slots + 1) + action.b
            case ActionKind.CHOOSE_COMPONENT_ANVIL:
                if type(action.a) is not int or not 0 <= action.a < self.anvil_choices:
                    raise ValueError("anvil choice out of bounds")
                return self.anvil_offset + action.a
            case ActionKind.SET_EMERALD:
                if not self.pairing or not 0 <= action.a <= self.unit_slots:
                    raise ValueError("Emerald action operand out of bounds")
                return self.emerald_offset + action.a
            case ActionKind.SET_ALPHA:
                if not (
                    0 <= action.a < self.alpha_slots
                    and 0 <= action.b <= self.unit_slots
                ):
                    raise ValueError("Alpha action operand out of bounds")
                return self.alpha_offset + action.a * (self.unit_slots + 1) + action.b
            case ActionKind.BUY:
                return self.buy_offset + action.a
            case ActionKind.SELL:
                return self.sell_offset + action.a
            case ActionKind.SELECT:
                return self.select_offset + action.a
            case ActionKind.PLACE:
                return self.place_offset + action.a
            case ActionKind.EQUIP:
                return self.equip_offset + action.a * self.unit_slots + action.b
            case ActionKind.PICK_AUGMENT:
                return self.augment_offset + action.a
            case ActionKind.PICK_OFFERING:
                return self.offering_offset + action.a
            case ActionKind.REROLL:
                return self.reroll_index
            case ActionKind.BUY_XP:
                return self.buy_xp_index
            case ActionKind.END_PLANNING:
                return self.end_index
        raise ValueError(f"unknown action kind {action.kind}")


class ActionExecutor:
    """Applies decoded actions to a :class:`PlayerState`, and builds the mask.

    Holds the one piece of interaction state the action space needs: which unit
    slot is currently *selected* for a move.
    """

    def __init__(self, space: ActionSpace) -> None:
        self.space = space
        self.selected: int | None = None
        self.wisp_match = None

    def _wisp_context(self, player):
        if self.wisp_match is None:
            raise IllegalAction("no actual Wisp planning window")
        from engine.wisps import WispError

        try:
            return self.wisp_match.natural_wisp_context(player)
        except WispError as exc:
            raise IllegalAction(str(exc)) from exc

    def reset(self) -> None:
        self.selected = None

    def _validate_selection(self, player: PlayerState) -> None:
        """Drop a selection whose unit has gone.

        A selected unit can vanish without being explicitly sold -- buying its
        third copy combines it away -- which would otherwise leave ``selected``
        pointing at an empty slot.
        """
        if self.selected is not None and self.unit_at(player, self.selected) is None:
            self.selected = None

    # -- legality ---------------------------------------------------------

    def unit_at(self, player: PlayerState, slot: int):
        hex_ = self.space.hex_for_slot(slot)
        if hex_ is not None:
            return player.board.get(hex_)
        bench_index = self.space.bench_index_for_slot(slot)
        if bench_index is not None and bench_index < len(player.bench):
            return player.bench[bench_index]
        return None

    def legal_mask(self, player: PlayerState, pool: SharedPool | None = None) -> list[bool]:
        """A boolean mask over the whole action space.

        Doc 03 sec 3.2: illegal actions are excluded rather than punished, so
        the agent never has to learn the rules of the interface.
        """
        from engine.board_transitions import previewing_action_mask

        with previewing_action_mask(player):
            return self._legal_mask(player, pool)

    def _legal_mask(self, player: PlayerState, pool: SharedPool | None) -> list[bool]:
        space = self.space
        from engine.wisp_ownership import validate_wisp_ownership_policy_projection

        validate_wisp_ownership_policy_projection(player, getattr(self, "round_id", None) or player.wisp_state.round_id, bag_limit=space.item_bag_slots)
        from engine.wisp_commerce import validate_fixed_facts

        validate_fixed_facts(player)
        self._validate_selection(player)
        mask = [False] * space.n

        for slot in range(space.shop_slots):
            mask[space.buy_offset + slot] = player.can_buy(slot)

        for slot in range(space.unit_slots):
            occupied = self.unit_at(player, slot) is not None
            key = None
            if space.native_artifact_choices:
                from engine.native_armory_planning import key_at_bench_slot
                bench_index=space.bench_index_for_slot(slot)
                key=key_at_bench_slot(player,bench_index) if bench_index is not None else None
            mask[space.sell_offset + slot] = (player.can_open_native_armory_key(key.key_uid)
                if key is not None else occupied and player.can_sell(self.unit_at(player,slot)))
            if self.selected is None:
                # Nothing picked up yet: any occupied slot can be selected.
                mask[space.select_offset + slot] = occupied
            else:
                mask[space.place_offset + slot] = self._can_place(player, slot)

        if player.item_bag:
            for item_index in range(min(len(player.item_bag), space.item_bag_slots)):
                for slot in range(space.unit_slots):
                    unit = self.unit_at(player, slot)
                    legal = unit is not None and (
                        player.can_equip_occurrence_from_bag(item_index, unit, pool=pool) if space.native_artifact_choices
                        else player.can_equip_from_bag(player.item_bag[item_index].id, unit, pool=pool))
                    mask[space.equip_offset + item_index * space.unit_slots + slot] = (
                        legal
                    )

        for choice in range(min(len(player.augment_offer), space.augment_choices)):
            mask[space.augment_offset + choice] = True
        for choice in range(min(len(player.realm_offer), space.realm_offerings)):
            mask[space.offering_offset + choice] = player.can_pick_offering(choice)

        for ordinal in range(space.alpha_slots):
            for slot in range(space.unit_slots + 1):
                unit = self.unit_at(player, slot) if slot < space.unit_slots else None
                index = space.alpha_offset + ordinal * (space.unit_slots + 1) + slot
                mask[index] = (
                    player.can_set_alpha(ordinal, unit)
                    if unit is not None or slot == space.unit_slots
                    else False
                )

        if space.pairing:
            for slot in range(space.unit_slots + 1):
                unit = self.unit_at(player, slot) if slot < space.unit_slots else None
                mask[space.emerald_offset + slot] = (
                    player.can_set_emerald_partner(unit)
                    if unit is not None or slot == space.unit_slots
                    else False
                )

        if space.sprykin_riders:
            for mode, name in enumerate(SPRYKIN_RIDER_MODES):
                for slot in range(space.board_slots + 1):
                    unit = self.unit_at(player, slot) if slot < space.board_slots else None
                    index = space.sprykin_offset + mode * (space.board_slots + 1) + slot
                    mask[index] = (player.can_set_sprykin_rider(name, unit)
                                   if unit is not None or slot == space.board_slots else False)

        for choice in range(space.anvil_choices):
            mask[space.anvil_offset + choice] = player.can_choose_component_anvil(choice, bag_limit=space.item_bag_slots)
        for choice in range(space.native_artifact_choices):
            mask[space.native_artifact_offset+choice] = player.can_choose_native_artifact(choice)
        for choice in range(space.lucky_chest_choices):
            mask[space.lucky_chest_offset + choice] = player.can_choose_lucky_chest(choice)
        if space.elderwood_slots:
            from engine.set18_elderwood import project_placements

            placement = project_placements(player)
            if placement is not None:
                occupied = player.board.keys() | {cell for cell in placement.active if cell is not None}
                for plant, origin in enumerate(placement.active):
                    if origin is not None:
                        start = space.elderwood_offset + plant * space.board_slots
                        mask[start:start + space.board_slots] = [cell not in occupied or cell == origin for cell in space._hexes]
        mask[space.reroll_index] = player.can_reroll()
        mask[space.buy_xp_index] = player.can_buy_xp()
        if space.natural_wisps and self.wisp_match is not None and player.wisp_state.offer is not None:
            try:
                context = self._wisp_context(player)
                mask[space.wisp_index] = player.can_purchase_wisp(pool, self.wisp_match.rng, context)
            except IllegalAction:
                pass
        # Real TFT does not let you leave an augment unpicked, so ending the
        # planning phase with an offer outstanding is not an option. Without
        # this the agent could skip every reveal and never learn the choice
        # matters -- and the match would then pick for it anyway.
        mask[space.end_index] = not (
            player.has_pending_augment or player.has_pending_offering
            or (space.native_artifact_choices and player.has_native_artifact_offer)
            or any(mask[space.lucky_chest_offset:space.elderwood_offset])
        )
        return mask

    def _can_place(self, player: PlayerState, slot: int) -> bool:
        """Whether the selected unit may move into ``slot``."""
        if self.selected is None or slot == self.selected:
            return False
        source_is_board = self.space.hex_for_slot(self.selected) is not None
        target_hex = self.space.hex_for_slot(slot)
        occupant = self.unit_at(player, slot)

        if target_hex is not None:
            if not source_is_board:
                return player.can_move_to_board(
                    self.space.bench_index_for_slot(self.selected), target_hex
                )
            return player.can_move_on_board(self.space.hex_for_slot(self.selected), target_hex)
        # Target is a bench slot. Only benching a fielded unit is modelled --
        # bench order carries no meaning in TFT, so bench-to-bench moves are
        # excluded rather than wasting an action on a no-op.
        return (source_is_board and occupant is None
                and player.can_move_to_bench(self.space.hex_for_slot(self.selected),
                                             self.space.bench_index_for_slot(slot)))

    # -- execution --------------------------------------------------------

    def apply(
        self, player: PlayerState, index: int, pool: "SharedPool", rng
    ) -> tuple[Action, bool]:
        """Run one action. Returns ``(action, planning_finished)``.

        Raises :class:`IllegalAction` for anything the mask would have blocked,
        so a mis-masked agent fails loudly rather than silently no-opping.
        """
        space = self.space
        from engine.wisp_ownership import validate_wisp_ownership_policy_projection

        validate_wisp_ownership_policy_projection(player, getattr(self, "round_id", None) or player.wisp_state.round_id, bag_limit=space.item_bag_slots)
        from engine.wisp_commerce import validate_fixed_facts

        validate_fixed_facts(player)
        self._validate_selection(player)
        action = space.decode(index)

        match action.kind:
            case ActionKind.BUY_WISP:
                from engine.wisps import WispError

                try:
                    player.purchase_wisp(pool, rng, self._wisp_context(player))
                except WispError as exc:
                    raise IllegalAction(str(exc)) from exc
            case ActionKind.MOVE_ELDERWOOD_PLANT:
                player.move_elderwood_plant(action.a, space.hex_for_slot(action.b))
            case ActionKind.CHOOSE_LUCKY_CHEST:
                player.choose_lucky_chest(action.a)
            case ActionKind.CHOOSE_NATIVE_ARTIFACT:
                player.choose_native_artifact(action.a)
            case ActionKind.SET_SPRYKIN_RIDER:
                unit = self.unit_at(player, action.b) if action.b < space.board_slots else None
                if unit is None and action.b != space.board_slots:
                    raise IllegalAction('Sprykin target board slot is empty')
                player.set_sprykin_rider(SPRYKIN_RIDER_MODES[action.a], unit)
            case ActionKind.CHOOSE_COMPONENT_ANVIL:
                player.choose_component_anvil(action.a, bag_limit=space.item_bag_slots)
            case ActionKind.SET_EMERALD:
                unit = (
                    self.unit_at(player, action.a)
                    if action.a < space.unit_slots
                    else None
                )
                if unit is None and action.a != space.unit_slots:
                    raise IllegalAction("Emerald target slot is empty")
                player.set_emerald_partner(unit)
            case ActionKind.SET_ALPHA:
                unit = (
                    self.unit_at(player, action.b)
                    if action.b < space.unit_slots
                    else None
                )
                if unit is None and action.b != space.unit_slots:
                    raise IllegalAction("Alpha target slot is empty")
                player.set_alpha(action.a, unit)
            case ActionKind.END_PLANNING:
                if space.native_artifact_choices and player.has_native_artifact_offer:
                    raise IllegalAction("native artifact offer must be resolved before ending planning")
                if any(player.can_choose_lucky_chest(choice) for choice in range(space.lucky_chest_choices)):
                    raise IllegalAction("Lucky Item Chest offer must be resolved before ending planning")
                self.selected = None
                return action, True
            case ActionKind.BUY:
                player.buy(action.a, pool)
            case ActionKind.SELL:
                unit = self.unit_at(player, action.a)
                if unit is None and space.native_artifact_choices:
                    from engine.native_armory_planning import key_at_bench_slot
                    bench_index=space.bench_index_for_slot(action.a)
                    key=key_at_bench_slot(player,bench_index) if bench_index is not None else None
                    if key is not None:
                        player.open_native_armory_key(key.key_uid)
                        return action,False
                if unit is None:
                    raise IllegalAction(f"slot {action.a} is empty")
                player.sell(unit, pool)
                if self.selected == action.a:
                    self.selected = None
            case ActionKind.SELECT:
                if self.unit_at(player, action.a) is None:
                    raise IllegalAction(f"slot {action.a} is empty")
                self.selected = action.a
            case ActionKind.PLACE:
                self._place(player, action.a)
            case ActionKind.EQUIP:
                self._equip(player, action.a, action.b, pool)
            case ActionKind.PICK_AUGMENT:
                player.pick_augment(action.a, pool)
            case ActionKind.PICK_OFFERING:
                player.pick_offering(action.a)
            case ActionKind.REROLL:
                player.reroll(pool, rng)
            case ActionKind.BUY_XP:
                player.buy_xp()
        return action, False

    def _place(self, player: PlayerState, slot: int) -> None:
        if self.selected is None:
            raise IllegalAction("no unit is selected")
        source, self.selected = self.selected, None
        source_hex = self.space.hex_for_slot(source)
        target_hex = self.space.hex_for_slot(slot)

        if source_hex is not None and target_hex is not None:
            player.move_on_board(source_hex, target_hex)
        elif source_hex is not None:
            player.move_to_bench(source_hex, self.space.bench_index_for_slot(slot))
        elif target_hex is not None:
            player.move_to_board(self.space.bench_index_for_slot(source), target_hex)
        else:
            raise IllegalAction("bench-to-bench moves are not modelled")

    def _equip(self, player: PlayerState, item_index: int, slot: int, pool: SharedPool) -> None:
        if item_index >= len(player.item_bag):
            raise IllegalAction(f"item bag has no slot {item_index}")
        unit = self.unit_at(player, slot)
        if unit is None:
            raise IllegalAction(f"slot {slot} is empty")
        if self.space.native_artifact_choices:
            player.equip_occurrence_from_bag(item_index, unit, pool=pool)
        else:
            player.equip_from_bag(player.item_bag[item_index].id, unit, pool=pool)
