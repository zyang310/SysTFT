"""Set 18 augment effects anchored to the deployed army and fight lifetime."""
from collections import defaultdict
from dataclasses import replace

from engine.combat import DamageType
from engine.hexgrid import axial_to_offset, distance
from engine.stats import StatBonuses, bonuses_from_params
from engine.traits import unit_traits
from engine.unit import StatusEffect


class CombatAugments:
    def __init__(self, sim, armies):
        self.sim = sim
        self.rules = ((), ())
        self.gold = [0, 0]
        self.first_death = set()
        self.attack_counts = defaultdict(int)
        self.last_proc = {}
        self.owner_states = tuple(getattr(army, "owned_augment_state", {}) for army in armies)
        self.crowns = {}
        self.damage_counts = defaultdict(int)
        self.mana_spent = defaultdict(float)

    def setup(self):
        sim = self.sim
        self.rules = tuple(
            tuple((identity, augment.params["CombatAugment"])
                  for identity in sorted(set(self.owner_states[side]) |
                                          {identity for unit in team if not unit.is_summon
                                           for identity in getattr(unit, "_combat_owner_augment_ids", ())})
                  if (augment := sim.data.augments.get(identity)) is not None
                  and "CombatAugment" in augment.params)
            for side, team in enumerate(sim.teams)
        )
        for side, rules in enumerate(self.rules):
            if not rules:
                continue
            allies = tuple(unit for unit in sim.living(side) if not unit.is_summon)
            enemies = tuple(unit for unit in sim.living(1 - side) if not unit.is_summon)
            slots = {unit.uid: self._slot(unit) for unit in (*allies, *enemies)}
            for identity, rule in rules:
                self._formation(identity, rule, side, allies, slots)
                self._start(identity, rule, side, allies, enemies, slots)

    def _slot(self, unit):
        row, col = axial_to_offset(unit.position)
        board = self.sim.board
        if unit.team == 0:
            return row - board.half_rows, col
        return board.half_rows - 1 - row, board.cols - 1 - col

    def _stats(self, unit, label, params, scale=1):
        if not params or not scale:
            return
        bonuses = bonuses_from_params(params)
        before = unit.derived_stats().max_health
        unit.add_status(StatusEffect(label, bonuses=StatBonuses(
            {key: value * scale for key, value in bonuses.values.items()}
        )))
        if unit.derived_stats().max_health != before:
            self.sim.allocate_max_health_delta(unit, before)

    def _formation(self, identity, rule, side, allies, slots):
        formation = rule.get("Formation")
        if formation is None:
            return
        kind = formation["Kind"]
        stats = formation.get("Stats", {})
        active = self.sim.trait_states[side].active
        board = self.sim.board
        traits_by_uid = {unit.uid: unit_traits(unit) for unit in allies}
        for unit in allies:
            row, col = slots[unit.uid]
            adjacent = sum(other is not unit and distance(unit.position, other.position) == 1
                           for other in allies) if kind in {"adjacent", "isolated"} else 0
            if kind == "line_count":
                scale = sum(slots[other.uid][0] < formation["FrontRows"] for other in allies)
                if row < formation.get("RecipientFirstRow", 0):
                    continue
            elif kind == "center":
                scale = int((row, col) == (0, board.cols // 2))
            elif kind == "back":
                scale = int(row == board.half_rows - 1)
            elif kind == "adjacent":
                scale = adjacent
            elif kind == "isolated":
                scale = int(adjacent == 0)
            elif kind == "shared_traits":
                scale = sum(other is not unit and bool(traits_by_uid[unit.uid] & traits_by_uid[other.uid])
                            for other in allies)
            elif kind == "twins":
                scale = int(sum(other.champion.pool_id == unit.champion.pool_id for other in allies) == 2)
            elif kind in {"active_traits", "bronze_traits"}:
                scale = sum(self.sim.data.traits[trait].breakpoints[0].count > 1 and
                            (kind == "active_traits" or bp == self.sim.data.traits[trait].breakpoints[0])
                            for trait, bp in active.items())
            else:
                raise ValueError(f"unknown augment formation {kind!r}")
            self._stats(unit, identity, stats, scale)
            if not scale:
                continue
            shield = formation.get("Shield", 0) + formation.get("ShieldMaxHealth", 0) * unit.derived_stats().max_health
            if shield:
                self.sim.apply_shield(unit, shield * scale, formation["Duration"], source_label=identity)
            if (fraction := formation.get("StartingHealth")) is not None:
                unit.current_hp = min(unit.current_hp, fraction * unit.derived_stats().max_health)
                self.sim._notify_unit_health_changed(unit)

    def _start(self, identity, rule, side, allies, enemies, slots):
        sim = self.sim
        state = self.owner_states[side].get(identity) or next(
            (getattr(unit, "_combat_augment_state", {}).get(identity, {}) for unit in allies), {}
        )
        for unit in allies:
            self._stats(unit, identity, rule.get("Stats"))
            if (extra := rule.get("PrecisionExtra")) is not None:
                unit.add_status(StatusEffect(
                    identity, precision=True, precision_crit_damage=extra if unit.has_precision else 0,
                ))
        if (burn := rule.get("Burn")) is not None:
            for unit in enemies:
                sim.apply_burn(None, unit, burn["Total"] / burn["Duration"], burn["Duration"],
                               source_label=identity, allow_omnivamp=False)
                sim.apply_status(unit, StatusEffect(identity, burn["Duration"], healing_reduction=burn["Wound"]))
        for timer in rule.get("Timers", ()):
            self._schedule(identity, side, timer, enemies, slots, timer.get("Limit"))
        if rule.get("BloodRage"):
            for unit in allies:
                self._blood_rage(unit, identity, rule["BloodRage"])
        if (moonlight := rule.get("Moonlight")) and (eligible := [u for u in allies if u.champion.cost == 1]):
            unit = sim.rng.choice(eligible)
            base = unit.champion.stats
            self._stats(unit, identity, {"health": max(0, base.health_at(3) - base.health_at(unit.star_level)),
                                        "attack_damage": max(0, base.attack_damage_at(3) - base.attack_damage_at(unit.star_level)),
                                        **moonlight})
        if (crown := rule.get("Crown")) and allies:
            holder = max(allies, key=lambda u: (u.star_level, u.champion.cost, -u.uid))
            self.crowns[side] = holder
            self._stats(holder, identity, crown)
        if (solo := rule.get("Solo")) and allies and state.get("combats", 0) < solo["Combats"]:
            fighter = max(allies, key=lambda u: (u.star_level, u.champion.cost, -u.uid))
            self._stats(fighter, identity, solo["Stats"])
        if (dancers := rule.get("Dancers")) and state.get("bench"):
            timer = {"Interval": dancers["Interval"], "Stats": {
                "attack_speed_pct": dancers["AttackSpeed"] * state["bench"],
            }}
            self._schedule(identity, side, timer, enemies, slots, None)
        if dummy := rule.get("Dummy"):
            self._dummies(identity, side, dummy, state)
        if (clone := rule.get("Clone")) is not None:
            target = next((unit for unit in allies
                           if slots[unit.uid] == (clone["Row"], sim.board.cols // 2)), None)
            if target is not None:
                child = sim.summon(target.champion, side, target.position, star_level=target.star_level,
                                   clone_level_source=target, source_label=identity,
                                   candidate_cells=sim.board.half_board_hexes(side))
                if child is not None:
                    self._stats(child, identity, {"health_multiplier": clone["Health"] - 1})

    def _dummies(self, identity, side, rule, state):
        sim = self.sim
        template = next(iter(sim.data.champions.values()))
        contexts = sim._sprykin_contexts
        stage = getattr(contexts[side], "stage", 2) if contexts is not None else 2
        health = rule["Health"] + rule.get("HealthPerStage", 0) * stage + state.get("dummy_health", 0)
        attack = rule.get("Attack", 0) + state.get("dummy_attack", 0)
        champion = replace(template, id=f"{identity}:dummy", display_name="Training Dummy",
                           traits=(), role="Tank", ability=None, native_level_profile=None,
                           team_slots=1, trait_contributions={}, pool_parent=None,
                           stats=replace(template.stats, health=(health,) * 3, attack_damage=(attack,) * 3,
                                         attack_range=1, crit_chance=0, starting_mana=0))
        near = sim.board.to_combat(side, 0, sim.board.cols // 2)
        for _ in range(rule.get("Count", 1)):
            child = sim.summon(champion, side, near, source_label=identity,
                               candidate_cells=sim.board.half_board_hexes(side))
            if child is None:
                break
            child._augment_stationary = not attack
            if duration := rule.get("Stun"):
                for target in sim.units_within(child.position, 2, 1 - side):
                    sim.apply_stun(target, duration, source_label=identity)
            if gap := rule.get("Interval"):
                self._dummy_tick(identity, child, rule, gap)

    def _dummy_tick(self, identity, child, rule, interval):
        def trigger():
            if not child.alive:
                return
            self.gold[child.team] += rule.get("Gold", 0)
            if fraction := rule.get("Zap"):
                targets = sorted(self.sim.living(1 - child.team),
                                 key=lambda u: (distance(child.position, u.position), u.uid))
                for target in targets[:3]:
                    self._damage(child, target, target.derived_stats().max_health * fraction, DamageType.TRUE, identity)
            self._dummy_tick(identity, child, rule, interval)
        self.sim.schedule_effect(interval, trigger)

    def winner(self, result):
        if result in self.crowns and not self.crowns[result].alive:
            other = 1 - result
            return None if other in self.crowns and not self.crowns[other].alive else other
        return result

    def on_mana(self, unit, spent):
        if not spent:
            return
        for identity, rule in self.rules[unit.team]:
            if gale := rule.get("Gale"):
                self.mana_spent[identity, unit.team] += spent
                while self.mana_spent[identity, unit.team] >= gale["Mana"]:
                    self.mana_spent[identity, unit.team] -= gale["Mana"]
                    for enemy in self.sim.living(1 - unit.team):
                        self.sim.apply_stun(enemy, gale["Duration"], source_label=identity)

    def bonus_damage(self, source, target, hp_lost):
        for identity, rule in self.rules[source.team]:
            if not target.alive:
                break
            fraction = rule.get("TrueDamagePerStar", 0) * source.star_level
            if (cap := rule.get("Crossfire")) and not source.is_summon:
                key = (identity, target.uid)
                self.damage_counts[key] += 1
                fraction += min(cap, .01 * self.damage_counts[key])
            if fraction:
                self._damage(source, target, hp_lost * fraction, DamageType.TRUE, identity)

    def _blood_rage(self, unit, identity, rule):
        unit.status_effects[:] = [status for status in unit.status_effects if status.source != identity]
        fraction = max(0, min(1, (1 - unit.health_fraction) / (1 - rule["MinimumHealth"])))
        self._stats(unit, identity, {"damage_amp": rule["Low"] + fraction * (rule["High"] - rule["Low"])})

    def _schedule(self, identity, side, timer, enemies, slots, remaining, *, first=True):
        if remaining == 0:
            return

        def trigger():
            sim = self.sim
            allies = sim.living(side)
            if not allies or not sim.living(1 - side):
                return
            if (duration := timer.get("Stun")) is not None:
                for unit in sim.living(1 - side):
                    sim.apply_stun(unit, duration, source_label=identity)
            if ("HealMissing" in timer or "HealMax" in timer) and (
                not timer.get("Outnumbered") or len(allies) < len(sim.living(1 - side))
            ):
                for unit in allies:
                    maximum = unit.derived_stats().max_health
                    amount = (maximum - unit.current_hp) * timer.get("HealMissing", 0)
                    amount += maximum * timer.get("HealMax", 0)
                    sim.heal(unit, min(amount, timer.get("HealCap", amount)), source_label=identity)
            for unit in allies:
                self._stats(unit, identity, timer.get("Stats"))
            if (stats := timer.get("EnemyFrontStats")) is not None:
                for unit in enemies:
                    if unit.alive and slots[unit.uid][0] < timer["EnemyRows"]:
                        self._stats(unit, identity, stats)
            if (arcs := timer.get("ItemArcs")) is not None:
                for unit in allies:
                    if len(unit.items) >= arcs["Items"]:
                        targets = sorted(sim.living(1 - side),
                                         key=lambda enemy: (distance(unit.position, enemy.position), enemy.uid))
                        for enemy in targets[:arcs["Targets"]]:
                            self._damage(unit, enemy, self._stage_amount(side, arcs), DamageType.MAGIC, identity)
            if "Interval" in timer:
                self._schedule(identity, side, timer, enemies, slots,
                               None if remaining is None else remaining - 1, first=False)

        delay = timer.get("At", timer.get("Interval")) if first else timer["Interval"]
        if delay <= 0 or ("Interval" in timer and timer["Interval"] <= 0):
            raise ValueError("augment timer intervals must be positive")
        self.sim.schedule_effect(delay, trigger)

    def after_damage(self, unit):
        if not unit.alive or unit.current_hp <= 0:
            return
        for identity, rule in self.rules[unit.team]:
            if rage := rule.get("BloodRage"):
                self._blood_rage(unit, identity, rage)
            injury = rule.get("Below")
            if (injury is None or unit.health_fraction >= injury["Fraction"]
                    or identity in unit._effect_once):
                continue
            unit._effect_once.add(identity)
            self._stats(unit, identity, injury.get("Stats"))
            if (heal := injury.get("HealMax")) is not None:
                self.sim.heal(unit, heal * unit.derived_stats().max_health, source_label=identity)

    def _stage_amount(self, side, rule):
        contexts = self.sim._sprykin_contexts
        stage = getattr(contexts[side], "stage", 2) if contexts is not None else 2
        values = rule["DamageByStage"]
        return values[max(0, min(len(values) - 1, stage - rule.get("FirstStage", 2)))]

    def _damage(self, source, target, amount, kind, identity):
        self.sim.deal_damage(source, target, amount, kind, source_label=identity,
                             can_crit=False, trigger_effects=False, allow_omnivamp=False)

    def on_attack(self, unit, target, raw, kind, damage):
        for identity, rule in self.rules[unit.team]:
            if (periodic := rule.get("NthAttack")) is None or unit.is_summon:
                continue
            key = (identity, unit.uid)
            self.attack_counts[key] += 1
            if self.attack_counts[key] % periodic["Every"] or not unit.alive:
                continue
            if (ratio := periodic.get("TrueDamageAD")) and target.alive:
                self._damage(unit, target, unit.derived_stats().attack_damage * ratio, DamageType.TRUE, identity)
            if (extra := periodic.get("ExtraAttackDamage")) and target.alive:
                self._damage(unit, target, raw * extra, kind, identity)
            if (heal := periodic.get("HealDamage")) is not None:
                amount = damage * heal
                restored = self.sim.heal(unit, amount, source_label=identity)
                existing = sum(shield.amount for shield in unit.shields if shield.source == identity)
                excess = amount * (1 - unit.healing_reduction) - restored
                self.sim.apply_shield(unit, min(excess, periodic["ShieldCap"] - existing), source_label=identity)
        if not target.alive:
            return
        for identity, rule in self.rules[target.team]:
            if (charge := rule.get("AttackRetaliation")) is None:
                continue
            key = (identity, target.uid)
            self.attack_counts[key] += 1
            if (self.attack_counts[key] < charge["Every"] or
                    self.sim.t - self.last_proc.get(key, float("-inf")) < charge["Cooldown"]):
                continue
            self.attack_counts[key] = 0
            self.last_proc[key] = self.sim.t
            for enemy in self.sim.units_within(target.position, charge["Radius"], 1 - target.team):
                self._damage(target, enemy, self._stage_amount(target.team, charge), DamageType.MAGIC, identity)

    def died(self, unit, killer):
        if unit.is_summon:
            return
        for identity, rule in self.rules[unit.team]:
            chance = rule.get("UnitemizedDeathGoldChance", 0)
            if chance and not unit.owned_items and self.sim.rng.random() < chance:
                self.gold[unit.team] += 1
            if (stats := rule.get("SharedTraitDeathStats")) is not None:
                traits = unit_traits(unit)
                for ally in self.sim.living(unit.team):
                    if traits & unit_traits(ally):
                        self._stats(ally, identity, stats)
            if (noble := rule.get("FirstDeathResists")) is not None and (unit.team, identity) not in self.first_death:
                self.first_death.add((unit.team, identity))
                stats = unit.derived_stats()
                for ally in self.sim.living(unit.team):
                    self._stats(ally, identity, {
                        "armor": noble["Base"] + noble["Share"] * stats.armor,
                        "magic_resist": noble["Base"] + noble["Share"] * stats.magic_resist,
                    })
        for identity, rule in self.rules[1 - unit.team]:
            chance = rule.get("EnemyDeathGoldChance", 0)
            if (chance and killer is not None and killer.team == 1 - unit.team
                    and self.sim.rng.random() < chance):
                self.gold[1 - unit.team] += 1
            heal = rule.get("EnemyDeathHeal")
            allies = self.sim.living(1 - unit.team)
            if heal is not None and allies:
                nearest = min(allies, key=lambda ally: (distance(ally.position, unit.position), ally.uid))
                self.sim.heal(nearest, heal, source_label=identity)
