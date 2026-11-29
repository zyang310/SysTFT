"""Adapt the single-seat TFT simulator to the harness contracts."""

import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict
from itertools import combinations_with_replacement, groupby
from threading import RLock
from typing import Literal

from engine.augment_programs import compile_program
from engine.clock import PlanningClock, SimulatedClock, WallClock
from engine.economy import xp_to_next_level
from engine.hexgrid import Hex
from engine.native_armory_planning import key_at_bench_slot
from engine.player import PlayerState
from engine.schema import AugmentDef, GameData
from engine.set18_elderwood import placement_program, project_placements
from engine.traits import trait_counts
from engine.unit import UnitInstance
from rl.action import SPRYKIN_RIDER_MODES, Action, ActionKind
from rl.env import DEFAULT_MAX_ACTIONS_PER_ROUND, TFTEnv
from rl.evaluate import greedy_action_policy, scripted_policy
from rl.opponents import STRATEGIES, _field_choice, _strength
from systft.env.base import ActResult, GameState, LegalAction, Offer, OfferChoice

ClockMode = Literal["wall", "wall-paused", "sim"]
# How a scripted seat plays its economy plan: tft_rl's scripted_policy (arm S),
# or the action-space form of the opponents' GreedyPolicy (arm S2, D-55).
SEAT_POLICIES = ("scripted", "greedy")
MAX_ACTIONS_PER_ROUND = DEFAULT_MAX_ACTIONS_PER_ROUND


def make_clock(
    clock_mode: ClockMode,
    clock: PlanningClock | None = None,
    *,
    default_cost: float = 0.5,
    action_costs: Mapping[str, float] | None = None,
) -> PlanningClock:
    """The planning clock for a clock mode, unless one is given."""
    if clock_mode not in ("wall", "wall-paused", "sim"):
        raise ValueError(f"unknown clock mode {clock_mode!r}")
    if clock is None:
        if clock_mode == "sim":
            costs = {"END_PLANNING": 0.0, **(action_costs or {})}
            clock = SimulatedClock(costs, default_cost=default_cost)
        else:
            clock = WallClock()
    if clock_mode == "wall-paused" and not isinstance(clock, WallClock):
        raise ValueError("wall-paused requires a WallClock")
    return clock


class TftEnvironment:
    """Expose scalar game state and action indices for one external seat."""

    def __init__(
        self,
        *,
        clock_mode: ClockMode = "wall",
        clock: PlanningClock | None = None,
        default_cost: float = 0.5,
        action_costs: Mapping[str, float] | None = None,
        data: GameData | None = None,
        agent_seat: int = 0,
        agent_strategy: str | None = None,
        agent_policy: str = "scripted",
    ) -> None:
        clock = make_clock(
            clock_mode, clock, default_cost=default_cost, action_costs=action_costs
        )
        if agent_policy not in SEAT_POLICIES:
            raise ValueError(
                f"unknown scripted seat policy {agent_policy!r}; "
                f"expected one of {sorted(SEAT_POLICIES)}"
            )
        econ = None
        if agent_strategy is not None:
            econ = STRATEGIES.get(agent_strategy.lower())
            if econ is None:
                raise ValueError(
                    f"unknown scripted seat strategy {agent_strategy!r}; "
                    f"expected one of {sorted(STRATEGIES)}"
                )
        self._attach(TFTEnv(data, agent_seat=agent_seat, clock=clock), clock_mode)
        if econ is not None:
            factory = (
                greedy_action_policy if agent_policy == "greedy" else scripted_policy
            )
            self._scripted_policy = factory(self._env, econ=econ)
            self._env.register_external_policy(self._scripted_policy)

    def _attach(self, env: TFTEnv, clock_mode: ClockMode, lock=None) -> None:
        """Bind to one seat's TFTEnv; a lobby passes its shared lock."""
        self.clock = env.clock
        self.clock_mode = clock_mode
        self._env = env
        self._scripted_policy = None
        self._auto_place_index = env.action_space_helper.n
        self._clock_lock = lock or RLock()
        self._clock_epoch = 0
        self._clock_holds = 0
        self._last_manual_placement: tuple[UnitInstance, bool] | None = None

    @classmethod
    def from_arm_config(
        cls, config: Mapping, *, data: GameData | None = None
    ) -> "TftEnvironment":
        """Build from a parsed arm TOML with a single external seat."""
        seats = config.get("agent_seats", [0])
        if len(seats) != 1:
            raise ValueError("the TFT adapter supports exactly one agent seat")
        clock = config.get("clock", {})
        sim = clock.get("sim", {})
        # Arm S configs name the strategy under [seat] (configs/arm_s.toml).
        strategy = config.get("agent_strategy") or config.get("seat", {}).get(
            "strategy"
        )
        return cls(
            agent_seat=seats[0],
            agent_strategy=strategy,
            agent_policy=config.get("seat", {}).get("policy", "scripted"),
            clock_mode=clock.get("mode", "wall"),
            default_cost=sim.get("default_cost", 0.5),
            action_costs=sim.get("action_costs"),
            data=data,
        )

    @property
    def scripted(self) -> bool:
        """True when a scripted strategy, not an agent, plays the seat."""
        return self._scripted_policy is not None

    @property
    def rounds_played(self) -> int:
        """Rounds the match has played, including ones without a planning phase."""
        match = self._env.match
        return 0 if match is None else match.rounds_played

    @property
    def n_players(self) -> int:
        return self._env.n_players

    def scripted_action(self) -> int:
        """Choose an action for the configured scripted seat."""
        if self._scripted_policy is None:
            raise RuntimeError("no scripted seat strategy configured")
        # scripted_policy reads the player directly and only uses the mask.
        return int(self._scripted_policy(None, self._env.action_mask()))

    @contextmanager
    def observe_combat(
        self, callback: Callable[[GameState, str], None]
    ) -> Iterator[None]:
        """Provide a planner snapshot once boards lock, before combat runs."""
        env = self._env
        previous = env.before_combat

        def notify() -> None:
            match = env.match
            round_id = match.round_id
            next_round = round_id.next(match.structure.rounds_in_stage(round_id.stage))
            callback({**self.state(), "seconds_left": 0.0}, str(next_round))

        env.before_combat = notify
        try:
            yield
        finally:
            env.before_combat = previous

    @contextmanager
    def pause_for_model(self) -> Iterator[None]:
        """Pause the wall-paused clock until the last overlapping call returns."""
        if self.clock_mode != "wall-paused":
            yield
            return
        with self._hold_clock():
            yield

    @contextmanager
    def _simulator_time(self) -> Iterator[None]:
        """Keep the simulator's own compute time off a wall clock.

        Live TFT applies an action instantly, but the simulator takes about a
        second per act or legal-action call by stage 4, which would otherwise
        cut rounds short. The deadline is still checked when the action
        arrives, because the pause freezes the clock at that moment.
        """
        if not isinstance(self.clock, WallClock):
            yield
            return
        with self._hold_clock():
            yield

    @contextmanager
    def _hold_clock(self) -> Iterator[None]:
        """Pause the wall clock until the last overlapping holder returns."""
        clock = self.clock
        assert isinstance(clock, WallClock)
        with self._clock_lock:
            epoch = self._clock_epoch
            if not self._clock_holds:
                clock.pause()
            self._clock_holds += 1
        try:
            yield
        finally:
            with self._clock_lock:
                if epoch == self._clock_epoch:
                    self._clock_holds -= 1
                    if not self._clock_holds:
                        clock.resume()

    def reset(self, seed: int) -> GameState:
        with self._clock_lock:
            self._clock_epoch += 1
            self._clock_holds = 0
            self._last_manual_placement = None
            self._env.reset(seed=seed)
        return self.state()

    @property
    def done(self) -> bool:
        match = self._env.match
        return match is not None and (match.finished or not self._env.player.alive)

    def state(self) -> GameState:
        env = self._env
        match = env.match
        if match is None:
            raise RuntimeError("call reset() before reading game state")
        player = env.player
        offer = self.offers()
        xp_target = xp_to_next_level(
            env.config, player.level, cost_delta=player.encounter_xp_delta
        )
        with self._clock_lock:
            seconds_left = 0.0 if self.done else self.clock.remaining()
        components = [item for item in player.item_bag if item.is_component]
        component_counts = Counter(item.id for item in components)
        bag_components = {item.id: item for item in components}
        bag_recipes: dict[str, dict[str, str]] = {}
        for first, second in combinations_with_replacement(bag_components.values(), 2):
            if first.id == second.id and component_counts[first.id] < 2:
                continue
            if item := player.registry.combine(first.id, second.id):
                completed = player.registry.get(item).display_name
                bag_recipes.setdefault(first.display_name, {})[completed] = (
                    second.display_name
                )
                bag_recipes.setdefault(second.display_name, {})[completed] = (
                    first.display_name
                )

        def unit_state(unit: UnitInstance, cell: Hex | None = None) -> dict:
            state = _unit_state(unit, cell)
            completions = {}
            for incoming in bag_components.values():
                for held in unit.owned_items:
                    if held.is_component and (
                        item := player.registry.combine(held.id, incoming.id)
                    ):
                        completions[incoming.display_name] = player.registry.get(
                            item
                        ).display_name
                        break
            if completions:
                state["item_completions"] = completions
            return state

        return {
            "round": str(match.round_id),
            "seconds_left": seconds_left,
            "actions_left": 0 if self.done else env.actions_left,
            "hp": player.hp,
            "gold": player.gold,
            "level": player.level,
            "xp": player.xp,
            "xp_to_next_level": None
            if xp_target is None
            else max(0, xp_target - player.xp),
            "streak": -player.streak_count
            if player.streak_type == "loss"
            else player.streak_count,
            "shop": [self._shop_unit(champion_id) for champion_id in player.shop.slots],
            "bench": [unit_state(unit) if unit else None for unit in player.bench],
            "bench_free": len(player.free_bench_slots),
            "board": [
                unit_state(unit, cell) for cell, unit in sorted(player.board.items())
            ],
            "item_bag": [item.display_name for item in player.item_bag],
            "item_bag_recipes": bag_recipes,
            "active_traits": self._active_traits(player),
            "opponents": [
                self._opponent_state(other)
                for other in match.players
                if other is not player
            ],
            "pending_offer": asdict(offer) if offer else None,
        }

    def _opponent_state(self, player: PlayerState) -> dict:
        main = sorted(
            player.board_units,
            key=lambda unit: (
                -sum(not item.is_component for item in unit.owned_items),
                -unit.star_level,
                -unit.champion.cost,
                unit.champion.display_name,
            ),
        )[:4]
        return {
            "seat": player.player_id,
            "hp": player.hp,
            "level": player.level,
            "active_traits": self._active_traits(player),
            "main_units": [
                {"name": unit.champion.display_name, "star_level": unit.star_level}
                for unit in main
            ],
            "unit_names": sorted(
                {unit.champion.display_name for unit in player.all_units}
            ),
        }

    def _shop_unit(self, champion_id: str | None) -> dict | None:
        if champion_id is None:
            return None
        data = self._env.data
        champion = data.champions[champion_id]
        return {
            "name": champion.display_name,
            "cost": champion.cost,
            "traits": [
                data.traits[trait_id].display_name for trait_id in champion.traits
            ],
        }

    def _active_traits(self, player: PlayerState) -> list[dict]:
        active = []
        for trait_id, count in trait_counts(player.board_units).items():
            trait = self._env.data.traits.get(trait_id)
            if (
                trait is not None
                and (breakpoint := trait.active_breakpoint(count)) is not None
            ):
                active.append(
                    {
                        "name": trait.display_name,
                        "count": count,
                        "breakpoint": breakpoint.count,
                    }
                )
        return sorted(active, key=lambda trait: (-trait["count"], trait["name"]))

    def offers(self) -> Offer | None:
        env = self._env
        if env.match is None or self.done:
            return None
        player = env.player
        if not (player.has_pending_augment or player.has_pending_offering):
            return None

        space = env.action_space_helper
        mask = env.action_mask()
        if player.has_pending_augment:
            choices = [
                OfferChoice(
                    index, augment.display_name, _augment_description(augment, env.data)
                )
                for slot, augment in enumerate(
                    player.augment_offer[: space.augment_choices]
                )
                if mask[index := space.augment_offset + slot]
            ]
            if choices:
                return Offer("augment", choices)

        choices = []
        for slot, pick in enumerate(player.realm_offer[: space.realm_offerings]):
            index = space.offering_offset + slot
            if not mask[index]:
                continue
            champion = env.data.champions[pick.champion_id]
            description = f"{champion.cost}-cost champion"
            if pick.component_id is not None:
                item = env.data.items[pick.component_id].display_name
                description += f" holding {item}"
            choices.append(OfferChoice(index, champion.display_name, description + "."))
        return Offer("carousel", choices) if choices else None

    def legal_actions(self) -> list[LegalAction]:
        env = self._env
        if env.match is None or self.done:
            return []
        with self._simulator_time():
            actions = [
                (index, self._mechanic_label(index, label))
                for index, label in env.legal_actions()
            ]
        if (choice := self._auto_place_choice()) is not None:
            actions.append((self._auto_place_index, self._auto_place_label(choice)))
        return actions

    def action_label(self, index: int) -> str:
        """The label ``legal_actions`` gives ``index`` now, without listing every action."""
        if index == self._auto_place_index:
            if self._env.match is not None and not self.done:
                if (choice := self._auto_place_choice()) is not None:
                    return self._auto_place_label(choice)
            return "AUTO_PLACE"
        label = self._env.describe_action(index)
        try:
            return self._mechanic_label(index, label)
        except (IndexError, KeyError, AttributeError):
            # Only an index that isn't legal now lacks the state these read.
            return label

    def _mechanic_label(self, index: int, label: str) -> str:
        env = self._env
        space = env.action_space_helper
        action = space.decode(index)
        player = env.player

        def unit_label(slot: int) -> str:
            unit = env.executor.unit_at(player, slot)
            if unit is None:
                return "no unit"
            cell = space.hex_for_slot(slot)
            location = (
                f"hex ({cell.q},{cell.r})"
                if cell
                else f"bench {space.bench_index_for_slot(slot)}"
            )
            return f"{unit.name} at {location}"

        match action.kind:
            case ActionKind.SET_ALPHA:
                return f"Set Alpha slot {action.a + 1} to {unit_label(action.b)}"
            case ActionKind.SET_EMERALD:
                return f"Set Emerald partner to {unit_label(action.a)}"
            case ActionKind.CHOOSE_COMPONENT_ANVIL:
                anvil = player.wisp_ownership_state.earned_anvils[0]
                return f"Take {env.data.items[anvil.options[action.a]].display_name} from the component anvil"
            case ActionKind.SET_SPRYKIN_RIDER:
                return f"Set {SPRYKIN_RIDER_MODES[action.a]} Sprykin rider to {unit_label(action.b)}"
            case ActionKind.CHOOSE_NATIVE_ARTIFACT:
                offer = player.native_armory_state.active_offer
                return f"Take {env.data.items[offer.choices[action.a]].display_name} from the artifact armory"
            case ActionKind.CHOOSE_LUCKY_CHEST:
                offer = player.lucky_chest_offer
                name = env.data.items[offer.options[action.a]].display_name
                return f"Take {name} from the Lucky Item Chest"
            case ActionKind.MOVE_ELDERWOOD_PLANT:
                program = placement_program(env.data)
                plant_id = program["Summons"][action.a]["Plant"]
                plant = env.data.summons.get(plant_id)
                name = (
                    plant.display_name if plant else _words(plant_id.rsplit("_", 1)[-1])
                )
                origin = project_placements(player).active[action.a]
                target = space.hex_for_slot(action.b)
                return f"Move Elderwood {name} from ({origin.q},{origin.r}) to ({target.q},{target.r})"
            case ActionKind.SELL:
                slot = space.bench_index_for_slot(action.a)
                if slot is not None and env.executor.unit_at(player, action.a) is None:
                    if key_at_bench_slot(player, slot) is not None:
                        return f"Open artifact armory key on bench {slot}"
        return label

    def _auto_place_choice(self) -> tuple[int, Hex] | None:
        env = self._env
        player = env.player
        if (
            env.executor.selected is not None
            or env.actions_left < 2
            or player.has_pending_augment
            or player.has_pending_offering
            or player.has_native_artifact_offer
        ):
            return None
        # _fill_board uses this same choice and strength order. Submit actual
        # SELECT/PLACE actions here so the clock and action cap both apply.
        return _field_choice(player, key=_strength)

    def _auto_place_label(self, choice: tuple[int, Hex]) -> str:
        player = self._env.player
        bench, cell = choice
        incoming, outgoing = player.bench[bench], player.board.get(cell)
        assert incoming is not None
        label = f"AUTO_PLACE — first move fields {incoming.name} at ({cell.q},{cell.r})"
        if outgoing is not None:
            label += f" and benches {outgoing.name}"
        if self._last_manual_placement is not None:
            unit, fielded = self._last_manual_placement
            if (fielded and outgoing is unit) or (not fielded and incoming is unit):
                label += " — would undo the last manual placement"
        return label

    def _place_manually(self, index: int) -> tuple[bool, bool, bool, int | None]:
        env = self._env
        space = env.action_space_helper
        source = env.executor.selected
        target = index - space.place_offset
        mover = None if source is None else env.executor.unit_at(env.player, source)
        _, illegal, late, ended, placement = self._step_batch([index])
        if not (illegal or late or ended) and mover is not None and source != target:
            self._last_manual_placement = (mover, space.hex_for_slot(target) is not None)
        return illegal, late, ended, placement

    def _auto_place(self) -> tuple[bool, bool, bool, int | None]:
        env = self._env
        space = env.action_space_helper
        choice = self._auto_place_choice()
        if choice is None:
            if env.seconds_left == 0:
                return self._step_batch([space.end_index])[1:]
            return True, False, False, None
        while choice is not None:
            bench, cell = choice
            select = space.encode(
                Action(ActionKind.SELECT, space.slot_for_bench(bench))
            )
            place = space.encode(Action(ActionKind.PLACE, space.slot_for_hex(cell)))
            _, illegal, late, ended, placement = self._step_batch([select, place])
            if illegal or late or ended:
                return illegal, late, ended, placement
            choice = self._auto_place_choice()
        return False, False, False, None

    def act(self, indices: list[int]) -> ActResult:
        if not indices:
            raise ValueError("a batch needs at least one action")
        if self.done:
            raise RuntimeError("the TFT game is over")
        space = self._env.action_space_helper

        def batch_kind(index: int) -> str:
            if space.place_offset <= index < space.equip_offset:
                return "place"
            return "raw" if 0 <= index < self._auto_place_index else "adapter"

        with self._clock_lock, self._simulator_time():
            applied = 0
            for kind, group in groupby(indices, key=batch_kind):
                if kind == "raw":
                    count, illegal, late, ended, placement = self._step_batch(
                        list(group)
                    )
                    applied += count
                else:
                    for index in group:
                        applied += 1
                        if kind == "place":
                            illegal, late, ended, placement = self._place_manually(index)
                        elif index == self._auto_place_index:
                            illegal, late, ended, placement = self._auto_place()
                        else:
                            illegal, late, ended, placement = True, False, False, None
                        if illegal or late or ended:
                            break
                if illegal or late or ended:
                    break
            return ActResult(
                applied, indices[applied:], illegal, late, ended, self.done, placement
            )

    def _step_batch(
        self, indices: list[int]
    ) -> tuple[int, bool, bool, bool, int | None]:
        env = self._env
        phase = env._planning_phases
        _, _, terminated, truncated, info = env.step_batch(indices)
        ended = terminated or truncated or env._planning_phases != phase
        if ended:
            self._last_manual_placement = None
            self._restore_pause()
        return (
            info["applied"],
            info["illegal_action"],
            info["late_action"],
            ended,
            info.get("placement"),
        )

    def _restore_pause(self) -> None:
        # TFTEnv starts a new planning clock when a phase ends.
        if (
            self._clock_holds
            and isinstance(self.clock, WallClock)
            and not self.clock.paused
        ):
            self.clock.pause()

    def close_round(self) -> ActResult:
        env = self._env
        index = env.action_space_helper.end_index
        if env.player.has_native_artifact_offer:
            # The simulator still requires this choice after the deadline.
            index = next(
                i
                for i, _ in env.legal_actions()
                if env.action_space_helper.decode(i).kind
                == ActionKind.CHOOSE_NATIVE_ARTIFACT
            )
        elif env.seconds_left > 0 and env.player.lucky_chest_offer is not None:
            # A forced close at the executor step cap still has to clear a chest.
            space = env.action_space_helper
            index = next(
                (
                    space.lucky_chest_offset + choice
                    for choice in range(space.lucky_chest_choices)
                    if env.player.can_choose_lucky_chest(choice)
                ),
                index,
            )
        return self.act([index])


def _unit_state(unit: UnitInstance, cell: Hex | None = None) -> dict:
    return {
        "name": unit.champion.display_name,
        "star_level": unit.star_level,
        "items": [item.display_name for item in unit.items],
        "hex": [cell.q, cell.r] if cell else None,
    }


def _words(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ")


def _augment_description(augment: AugmentDef, data: GameData) -> str:
    # The pinned augment data stores effects and parameters without tooltip text.
    tier = f"{augment.tier.title()} augment"
    if program := compile_program(augment):
        effects = []
        for step in program:
            grants = [
                f"{amount} {name}"
                for amount, name in (
                    (step.grants.gold, "gold"),
                    (step.grants.xp, "XP"),
                    (step.grants.rerolls, "rerolls"),
                )
                if amount
            ]
            grants.extend(data.items[item].display_name for item in step.grants.items)
            event = (
                f"at level {step.level}"
                if step.level
                else f"on {step.event.replace('_', ' ')}"
            )
            effect = f"{', '.join(grants)} {event}"
            if step.condition:
                effect += f" ({step.condition.replace('_', ' ')})"
            if step.limit and step.event != "level_reached":
                effect += f" (up to {step.limit} times)"
            if step.exclude_round_kinds:
                effect += (
                    f" (except {', '.join(step.exclude_round_kinds).replace('_', ' ')})"
                )
            effects.append(effect)
        return f"{tier} ({' · '.join(effects)})."

    params = ", ".join(
        f"{_words(name)} {format(value, 'g') if isinstance(value, float) else value}"
        for name, value in augment.params.items()
        if not name.startswith("{") and isinstance(value, (int, float, str))
    )
    effect = (augment.effect_id or "").removeprefix("augment_")
    if effect.startswith(("DA_", "TFT")):
        effect = ""
    detail = " · ".join(filter(None, (_words(effect), params)))
    return tier + (f" ({detail})." if detail else ".")
