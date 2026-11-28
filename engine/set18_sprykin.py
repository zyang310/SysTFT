"""Fight-owned Sprykin BFF controllers (native principal, batch161.68).

A BFF follows its Rider without becoming a board/pool/army unit. Its offense,
resources and clocks come from its own reviewed profile. Independent incoming
secondary-ASC combat and native GAS HP reactions remain model boundaries.
"""
from __future__ import annotations

from dataclasses import dataclass
from math import hypot, isfinite

from engine.hexgrid import distance
from engine.offgrid_companions import hex_point, manager
from engine.stats import BASE_ABILITY_POWER, StatBonuses
from engine.traits import unit_traits
from engine.unit import StatusEffect


def _elapsed(value):
    try:
        valid = type(value) in (int, float) and isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('Sprykin elapsed time must be finite and nonnegative')
    return float(value)


def _remove_status(unit, status):
    for index, current in enumerate(unit.status_effects):
        if current is status:
            del unit.status_effects[index]
            unit._invalidate()
            return


@dataclass(eq=False)
class SprykinController:
    plan: object
    record: object
    form: str
    profile: object
    rider_status: StatusEffect
    emblem_status: StatusEffect
    mana: float
    attack_timer: float = 0.0
    pending_mana_reave: float = 0.0
    casting: bool = False
    revision: int = 0
    cast_serial: int = 0
    active: bool = True

    @property
    def owner(self):
        return self.plan.rider

    @property
    def level(self):
        return self.plan.level


class SprykinRuntime:
    """One simulator's explicit ordinary/augment associations and paid work.

    Both teams are planned before the first mutation. Own attack clocks pause
    while their current Rider target is invalid; there is no catch-up burst.
    A form replacement discards elapsed clock/unpaid work, preserving mana.
    """

    def __init__(self, sim, contexts=None):
        self.sim = sim
        self.contexts = contexts
        self.controllers: dict[tuple[int, str], SprykinController] = {}
        self._plans = None
        self._started = set()
        self._finalized = False
        self._closed = False
        self._buffs = []
        self._mana_listener = self.mana_reave_applied
        self._listening = False

    def start_team(self, side):
        if type(side) is not int or side not in (0, 1):
            raise ValueError('Sprykin side must be zero or one')
        if self._closed:
            raise ValueError('Sprykin runtime is closed')
        if side in self._started:
            return
        from engine.sprykin_capabilities import prepare_sprykin_plans
        if self._plans is None:
            # Pure validation includes both teams, every profile and explicit UID.
            self._plans = prepare_sprykin_plans(self.sim, self.contexts)
        if not self._listening and any(self._plans):
            self.sim._mana_reave_observers.append(self._mana_listener)
            self._listening = True
        for plan in self._plans[side]:
            self._attach(plan)
        self._started.add(side)

    def _form(self, plan):
        return ('Ranged' if plan.rider.derived_stats().attack_range
                > plan.native['MeleeRangeThreshold'] else 'Melee')

    def _attach(self, plan):
        from engine.sprykin_capabilities import plan_is_active
        if not plan_is_active(self.sim, plan, self.contexts):
            return
        form = self._form(plan)
        profile = plan.native['Forms'][form]
        rider = StatusEffect(plan.native['RiderTag'])
        emblem = StatusEffect(f"{plan.native['RiderTag']}:emblem")
        # Initial allocation follows Brawler: preserve existing HP deficit and
        # do not turn a maximum-health allocation into a heal/Fae event.
        old_max = plan.rider.derived_stats().max_health
        plan.rider.add_status(rider)
        plan.rider.add_status(emblem)
        point = hex_point(self.sim.board, plan.rider.position,
                          profile['NativeDefaultBoardSlotSize'])
        record = manager(self.sim).create(plan.rider, profile['DataID'], point)
        controller = SprykinController(plan, record, form, profile, rider, emblem,
                                       profile['InitialMana'])
        self.controllers[(plan.side, plan.mode)] = controller
        self._refresh_bonuses(controller, clamp=False)
        new_max = plan.rider.derived_stats().max_health
        plan.rider.current_hp = min(new_max, plan.rider.current_hp + max(0.0, new_max - old_max))

    def _refresh_bonuses(self, controller, *, clamp=True):
        owner, plan = controller.owner, controller.plan
        previous = controller.rider_status.bonuses.get('health')
        other_health = owner.derived_stats().max_health - previous
        health = other_health * (plan.health_factor - 1)
        rider_values = {'health': health,
                        'attack_speed_pct': plan.attack_speed_factor - 1}
        emblem_values = {'armor': plan.emblem_armor, 'magic_resist': plan.emblem_mr,
                         'attack_speed_pct': plan.emblem_attack_speed}
        if (controller.rider_status.bonuses.values != rider_values
                or controller.emblem_status.bonuses.values != emblem_values):
            controller.rider_status.bonuses = StatBonuses(rider_values)
            controller.emblem_status.bonuses = StatBonuses(emblem_values)
            owner._invalidate()
        if clamp:
            owner.current_hp = min(owner.current_hp, owner.derived_stats().max_health)

    def finalize_precombat(self):
        if self.sim.t != 0:
            raise ValueError('Sprykin precombat allocation must precede combat time')
        if self._finalized or self._closed:
            return
        for controller in self.controllers.values():
            if not self._valid(controller):
                self._stop(controller)
                continue
            owner = controller.owner
            old_max = owner.derived_stats().max_health
            self._refresh_bonuses(controller, clamp=False)
            new_max = owner.derived_stats().max_health
            owner.current_hp = min(new_max, owner.current_hp + max(0.0, new_max - old_max))
        self._finalized = True

    def _valid(self, controller, revision=None):
        from engine.sprykin_capabilities import plan_is_active
        return (not self._closed and controller.active
                and (revision is None or revision == controller.revision)
                and manager(self.sim).valid(controller.record)
                and plan_is_active(self.sim, controller.plan, self.contexts)
                and (revision is None or self._form(controller.plan) == controller.form))

    def _stop(self, controller):
        if not controller.active:
            return
        controller.active = False
        controller.revision += 1
        controller.cast_serial += 1
        controller.casting = False
        manager(self.sim).remove(controller.record)
        _remove_status(controller.owner, controller.rider_status)
        _remove_status(controller.owner, controller.emblem_status)
        controller.owner.current_hp = min(controller.owner.current_hp,
                                          controller.owner.derived_stats().max_health)

    def unit_died(self, source):
        for controller in self.controllers.values():
            if controller.owner is source:
                self._stop(controller)

    def cleanup(self):
        for controller in self.controllers.values():
            self._stop(controller)
        for target, status in self._buffs:
            _remove_status(target, status)
        self._buffs.clear()
        if self._listening:
            self.sim._mana_reave_observers[:] = [
                listener for listener in self.sim._mana_reave_observers
                if listener is not self._mana_listener]
            self._listening = False
        self._closed = True

    def mana_reave_applied(self, source, target, amount):
        # Invoked by the actual admitted application, not by scalar polling.
        amount = _elapsed(amount)
        for controller in self.controllers.values():
            if controller.owner is target and self._valid(controller):
                controller.pending_mana_reave = max(controller.pending_mana_reave, amount)

    def _target(self, controller):
        owner = controller.owner
        target = self.sim.by_uid.get(owner.target_uid)
        if (target is None or target is owner or target.team != 1 - owner.team
                or not target.alive or target.current_hp <= 0
                or target.position not in self.sim.board or target.is_untargetable
                or target not in self.sim.teams[target.team]
                or distance(owner.position, target.position) > owner.derived_stats().attack_range):
            return None
        return target

    def _change_form(self, controller, form):
        controller.form = form
        controller.profile = controller.plan.native['Forms'][form]
        controller.record.data_id = controller.profile['DataID']
        controller.revision += 1
        controller.cast_serial += 1
        controller.casting = False
        controller.attack_timer = 0.0

    def advance(self, dt):
        dt = _elapsed(dt)
        if self._closed:
            return
        for controller in tuple(self.controllers.values()):
            if not self._valid(controller):
                self._stop(controller)
                continue
            self._refresh_bonuses(controller)
            form = self._form(controller.plan)
            if form != controller.form:
                self._change_form(controller, form)
            owner = controller.owner
            controller.record.position = hex_point(
                self.sim.board, owner.position,
                controller.profile['NativeDefaultBoardSlotSize'])
            if controller.casting or any(s.stun and not s.action_lock
                                         for s in owner.status_effects):
                continue
            target = self._target(controller)
            if target is None:
                continue
            stats = controller.profile
            cost = stats['ManaMax'] + controller.pending_mana_reave
            if controller.mana >= cost:
                self._cast(controller)
                continue
            chill = min(1.0, max((s.attack_speed_slow for s in owner.status_effects),
                                default=0.0))
            speed = stats['AttackSpeed'] * (1 - max(0.0, chill))
            if speed <= 0:
                continue
            controller.attack_timer += dt
            if controller.attack_timer >= 1 / speed:
                controller.attack_timer = 0.0
                self._attack(controller, target)

    def _attack(self, controller, target):
        from engine.combat import CompanionOffenseProfile, DamageType
        profile = controller.profile
        stats = profile
        offense = CompanionOffenseProfile(profile['ModelDamageAmp'],
                                          profile['ModelOutgoingMultiplier'],
                                          stats['CritDamage'])
        crit = self.sim.rng.random() < stats['CritChance']
        raw = profile['AutoAttackDamageByLevel'][controller.level - 1]
        controller.mana = min(stats['ManaMax'] + controller.pending_mana_reave,
                              controller.mana + stats['ManaPerAttack'])
        revision = controller.revision
        target_generation = target._combat_generation
        target_death = self.sim._death_serials.get(target.uid, 0)

        def impact():
            if (not self._valid(controller, revision)
                    or self.sim.by_uid.get(target.uid) is not target
                    or target._combat_generation != target_generation
                    or self.sim._death_serials.get(target.uid, 0) != target_death
                    or not target.alive or target.current_hp <= 0
                    or target.position not in self.sim.board
                    or target.team != 1 - controller.owner.team
                    or not any(u is target for u in self.sim.teams[target.team])
                    or target.is_untargetable):
                return
            self.sim.deal_companion_damage(
                controller.record, target, raw, DamageType.PHYSICAL,
                offense_profile=offense,
                damage_source_tag=profile['DamageSourceTag'],
                is_attack=True, is_crit=crit,
                source_label=f'sprykin_{controller.plan.mode}_attack')

        if controller.form == 'Ranged':
            origin = controller.record.position
            point = hex_point(self.sim.board, target.position,
                              profile['NativeDefaultBoardSlotSize'])
            self.sim.schedule_effect(hypot(point[0] - origin[0], point[1] - origin[1])
                                     / profile['ProjectileMoveSpeed'], impact)
        else:
            impact()

    def _cast(self, controller):
        profile = controller.profile
        spell = profile['Spell']
        controller.mana = 0.0
        controller.pending_mana_reave = 0.0
        controller.casting = True
        controller.cast_serial += 1
        serial, revision = controller.cast_serial, controller.revision
        form = controller.form

        def valid():
            return (self._valid(controller, revision)
                    and controller.cast_serial == serial)

        def effect():
            if valid():
                self._spell_effect(controller, form, spell)

        def finish():
            if valid():
                controller.casting = False
                controller.attack_timer = 0.0

        self.sim.schedule_effect(spell['EffectDelay'], effect)
        self.sim.schedule_effect(spell['CastDuration'], finish)

    def _recipients(self, controller, form, spell):
        owner, plan = controller.owner, controller.plan
        yield owner, 1.0
        if plan.level < spell['TeamMinTraitLevel']:
            return
        ratio = plan.native['TeamwideRatioByLevel'][plan.level - 1]
        for unit in sorted(self.sim.teams[plan.side], key=lambda u: u.uid):
            if (unit is owner or self.sim.by_uid.get(unit.uid) is not unit
                    or not unit.alive or unit.current_hp <= 0
                    or unit.position not in self.sim.board):
                continue
            if (spell['TeamScope'] == 'SprykinAllies'
                    and 'DA_18_Sprykin' not in unit_traits(unit)):
                continue
            yield unit, ratio

    def _spell_effect(self, controller, form, spell):
        for target, ratio in self._recipients(controller, form, spell):
            if not self._valid(controller):
                return
            if spell['Kind'] == 'Heal':
                fraction = spell['MagnitudeByLevel'][controller.level - 1] * ratio
                self.sim.heal(target, target.derived_stats().max_health * fraction,
                              f'sprykin_{controller.plan.mode}_heal')
            else:
                addition = spell['MagnitudeByLevel'][controller.level - 1] * ratio
                status = StatusEffect(
                    f'sprykin_{controller.plan.mode}_ranged_spell', spell['BuffDuration'],
                    StatBonuses({'attack_damage_pct': addition,
                                 'ability_power': addition * BASE_ABILITY_POWER}))
                target.add_status(status)
                self._buffs.append((target, status))

                def expire(target=target, status=status):
                    _remove_status(target, status)
                    self._buffs = [(u, s) for u, s in self._buffs if s is not status]

                self.sim.schedule_effect(spell['BuffDuration'], expire)
