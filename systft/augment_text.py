"""What each augment does, in plain words (D-75).

The pinned augment data has effects and parameters but no tooltip text, so
this writes a description from the parameters the engine actually reads:
stat params apply to every unit on the board (engine/augments.py
board_bonuses), "GrantProgram" steps are owned rewards
(engine/augment_programs.py), "OwnedAugment" rules are planning-phase effects
(engine/augment_lifecycle.py), and "CombatAugment" rules act during combat
(engine/combat_augments.py). Parameters the engine ignores are left out, and
an effect the engine doesn't implement is said to be unmodelled, so the text
describes the simulator, not the live game.

Sol reads these when picking an augment (the adapter's offers()), and the
replay page shows them on hover (scripts/view_game.py).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping

from engine.augment_programs import ChampionGrant, compile_program
from engine.augments import is_implemented
from engine.schema import ITEM_STAT_KEYS, AugmentDef, GameData

# Stat key -> (label, shown as a percentage).
STATS = {
    "health": ("HP", False),
    "health_multiplier": ("max HP", True),
    "armor": ("armor", False),
    "magic_resist": ("MR", False),
    "attack_damage": ("AD", False),
    "attack_damage_pct": ("AD", True),
    "attack_speed_pct": ("attack speed", True),
    "ability_power": ("AP", False),
    "crit_chance": ("crit chance", True),
    "crit_damage": ("crit damage", True),
    "mana": ("starting mana", False),
    "mana_regen": ("mana regen", False),
    "attack_range": ("range", False),
    "damage_amp": ("damage amp", True),
    "durability": ("durability", True),
    "omnivamp": ("omnivamp", True),
}

RANDOM_ITEMS = {
    "component": "a random component",
    "advanced": "a random completed item",
    "emblem": "a random emblem",
    "radiant": "a random radiant item",
    "artifact": "a random artifact",
}

EVENTS = {
    "pick": "Now",
    "round_start": "At the start of each round",
    "stage_start": "At the start of each stage",
    "player_combat_end": "After each player combat",
    "wisp_purchase": "Each time you buy a wisp",
}

# A one-use step that waits for its Nth event (n = "6th", or "next").
ONCE = {
    "round_start": "At the {n} round start after picking",
    "stage_start": "At the {n} stage start after picking",
    "player_combat_end": "After your {n} player combat",
    "wisp_purchase": "On your {n} wisp purchase",
}

CONDITIONS = {
    "won": "you win",
    "lost": "you lose",
    "not_won": "you don't win",
    "bench_empty": "your bench is empty",
    "bench_full": "your bench is full",
    "item_bag_empty": "your item bag is empty",
}

ROUND_KINDS = {"pve": "PvE", "carousel": "carousel", "player_combat": "player combat"}

# Set 18 trait augments whose rules live in their trait's module, written by
# hand from the bindings those modules validate.
NATIVE = {
    "DA_18_CovenTraitAugment": "Gives Camille, Elise and Caitlyn on your bench. "
    "When a Coven ritual passes without a cash-out, heal 2 player HP.",
    "DA_18_CovenTraitAugment_LootToAP": "Gives Camille, Elise and Caitlyn on your bench. "
    "Coven cash-outs give your Coven units AP instead of loot: "
    "7/15/50/75/125/200/300/400/1666 AP by cash-out level.",
    "DA_18_FaeTraitAugment": "Gives Xayah and Rakan on your bench. Fae units gain "
    "+10% AD and AP, and the AD and AP they earn from pixies is 50% higher.",
    "DA_18_PrimalAugment_Nidalee": "Offered at stage 3. Gives Vi now and Nidalee "
    "3 rounds later.",
    "DA_18_PrimalAugment_Sivir": "Offered at stage 3. Gives Vi now and Sivir "
    "3 rounds later.",
    "DA_18_PrimalAugmentPlus_Nidalee": "Offered at stage 4. Gives Nidalee and Vi now.",
    "DA_18_PrimalAugmentPlus_Sivir": "Offered at stage 4. Gives Vi and Sivir now.",
    "DA_18_RivalsAugment": "Offered at stages 2 and 3 only while exactly one Rival "
    "unit is fielded. Gives Rengar and Kha'Zix on your bench.",
    "DA_18_SprykinAugment": "Gives Teemo, Veigar and Kobuko on your bench. While "
    "Sprykin is active, a Sprykin rider companion fights at 35% effectiveness.",
}


def describe(augment: AugmentDef, data: GameData) -> str:
    """One paragraph: the tier, then each modelled effect as a sentence."""
    params = augment.params
    parts: list[str] = []
    if augment.id in NATIVE:
        parts.append(NATIVE[augment.id])
    effect = augment.effect_id
    if effect == "augment_instant_gold" and params.get("gold"):
        parts.append(f"Gain {_n(params['gold'])} gold now.")
    if effect == "augment_instant_xp" and params.get("xp"):
        parts.append(f"Gain {_n(params['xp'])} XP now.")
    if effect == "augment_DA_18_RiftbeastTraitAugment":
        names = _names(data, params.get("ChampionRewards", ()))
        parts.append(f"Gives {names} now, and Riftbeast holds 1 more Alpha.")
    if effect == "augment_grant_program":
        parts += _program(augment, data)
        if trait := params.get("WispChampionTrait"):
            name = data.traits[trait].display_name if trait in data.traits else trait
            parts.append(
                f"Each wisp you buy also gives a {name} champion, the one closest "
                "in cost to the wisp's price."
            )
    if rule := params.get("OwnedAugment"):
        parts += _owned(rule, data)
    if rule := params.get("CombatAugment"):
        parts += _combat(rule, params.get("OwnedAugment") or {})
    parts += _player(params)
    if "CovenAugmentNative" not in params and (stats := _stats(params)):
        parts.append(f"Every unit on your board gains {stats}.")
    if bonuses := params.get("AugmentUnitBonuses"):
        parts += _unit_bonuses(bonuses)
    if scaling := params.get("OwnedStatScaling"):
        parts += _scaling(scaling)
    if cost := params.get("DoubleGrowthAtCost"):
        parts.append(f"{cost}-cost units get this augment's bonuses twice.")
    if not is_implemented(effect, augment=augment, data=data) and effect is not None:
        parts.append("Its special effect isn't modelled in the simulator.")
    if not parts:
        parts.append("No modelled effect.")
    return f"{augment.tier.title()} augment. " + " ".join(parts)


def _n(value) -> str:
    return format(float(value), "g")


def _pct(value) -> str:
    return format(round(float(value) * 100, 3), "g") + "%"


def _stat(key: str, value) -> str:
    label, percent = STATS[key]
    amount = _pct(value) if percent else _n(value)
    sign = "" if amount.startswith("-") else "+"
    return f"{sign}{amount} {label}"


def _stats(params: Mapping) -> str:
    """The params that name a modelled stat, as "+100 HP, +8% damage amp"."""
    return ", ".join(
        _stat(key, value)
        for key, value in params.items()
        if key in ITEM_STAT_KEYS
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
        and value
    )


def _list(words: list[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


def _counted(words: list[str]) -> list[str]:
    """["B.F. Sword", "B.F. Sword"] -> ["2× B.F. Sword"]."""
    return [w if n == 1 else f"{n}× {w}" for w, n in Counter(words).items()]


def _names(data: GameData, ids) -> str:
    return _list(
        [data.champions[i].display_name if i in data.champions else i for i in ids]
    )


def _item(data: GameData, item_id: str) -> str:
    return data.items[item_id].display_name if item_id in data.items else item_id


def _random_item(data: GameData, kind: str) -> str:
    if kind.startswith("crafted_from:"):
        return f"a random item built from {_item(data, kind.removeprefix('crafted_from:'))}"
    return RANDOM_ITEMS.get(kind, f"a random {kind}")


def _champion(data: GameData, grant) -> str:
    if isinstance(grant, str):
        return data.champions[grant].display_name if grant in data.champions else grant
    if isinstance(grant, int):
        return f"a random {grant}-cost champion"
    if isinstance(grant, Mapping):  # lifecycle gifts keep the raw mapping
        grant = ChampionGrant(
            grant["cost"],
            grant.get("star", 1),
            grant.get("repeat") or grant.get("repeat_group"),
            exclude_role=grant.get("exclude_role"),
        )
    star = f"{grant.star}-star " if grant.star > 1 else ""
    role = (
        f" {grant.role}"
        if grant.role
        else f" non-{grant.exclude_role}"
        if grant.exclude_role
        else ""
    )
    same = " (the same one every time)" if grant.repeat_group else ""
    return f"a random {star}{grant.cost}-cost{role} champion{same}"


def _grants(data: GameData, g) -> list[str]:
    """What one reward gives, from a GrantSpec or a lifecycle gift mapping."""
    get = (
        (lambda k: g.get(k, 0)) if isinstance(g, Mapping) else (lambda k: getattr(g, k))
    )
    out = []
    if gold := get("gold"):
        out.append(f"{gold} gold")
    if xp := get("xp"):
        out.append(f"{xp} XP")
    if rerolls := get("rerolls"):
        out.append(f"{rerolls} free reroll{'s' if rerolls > 1 else ''}")
    items = [_item(data, i) for i in (get("items") or ())]
    items += [_random_item(data, k) for k in (get("random_items") or ())]
    out += _counted(items)
    out += _counted([_champion(data, c) for c in (get("champions") or ())])
    if isinstance(g, Mapping):
        return out
    if g.artifact_anvils:
        out.append(
            f"{g.artifact_anvils} artifact anvil{'s' if g.artifact_anvils > 1 else ''}"
        )
    if g.health_cost:
        out.insert(0, f"lose {g.health_cost} player HP")
    if g.health:
        out.append(f"{g.health} player HP healed")
    if g.max_health:
        out.append(f"+{g.max_health} max player HP")
    if g.reset_health:
        out.append(f"player HP set to {g.reset_health}")
    if g.growth:
        stats = ", ".join(_stat(k, v) for k, v in g.growth)
        out.append(f"{stats} for every unit on your board (stacking)")
    return out


def _program(augment: AugmentDef, data: GameData) -> list[str]:
    out = []
    for step in compile_program(augment, data):
        once = step.limit == 1 and step.event in ONCE
        if step.event == "level_reached":
            when = f"On reaching level {step.level}"
        elif once:
            when = ONCE[step.event].format(
                n=_ordinal(step.delay + 1) if step.delay else "next"
            )
        else:
            when = EVENTS[step.event]
        if step.condition:
            if once or step.delay:
                when += f" in which {CONDITIONS[step.condition]}"
            else:
                when += f" if {CONDITIONS[step.condition]}"
        if step.health_below:
            when += f" while you have under {step.health_below} HP"
        if step.exclude_round_kinds:
            kinds = _list([ROUND_KINDS[k] for k in step.exclude_round_kinds])
            when += f" (except {kinds} rounds)"
        text = f"{when}: {_list(_grants(data, step.grants))}"
        notes = []
        if step.delay and not once:
            notes.append(f"from the {_ordinal(step.delay + 1)} on")
        if step.bonus_on_win:
            notes.append("each win also counts as a round")
        if step.limit and not once and step.event not in ("pick", "level_reached"):
            notes.append(f"up to {step.limit} time{'s' if step.limit > 1 else ''}")
        if notes:
            text += f" ({'; '.join(notes)})"
        out.append(text + ".")
    return out


def _owned(rule: Mapping, data: GameData) -> list[str]:
    """OwnedAugment rules (engine/augment_lifecycle.py)."""
    out = []
    if rule.get("escrow"):
        e = rule["escrow"]
        out.append(
            f"Takes all your gold now and returns it with {e['bonus']} bonus gold "
            f"after {e['rounds']} player combats."
        )
    if clear := rule.get("clear"):
        out.append(
            "Sells every unit you own now."
            if clear == "sell"
            else "Removes every unit you own now, without paying for them."
        )
    if turns := rule.get("lock_shop"):
        out.append(f"Your shop is empty and locked for the next {turns} rounds.")
    if gift := rule.get("pick"):
        out.append(f"Gives {_list(_grants(data, gift))} now.")
    if rewards := rule.get("roll"):
        options = "; ".join(_list(_grants(data, r)) for r in rewards)
        when = "Now"
        if rule.get("repeat_stages"):
            when += (
                f", and at the start of each of the next {rule['repeat_stages']} stages"
            )
        how = f"rolls {rule['dice']}d6" if rule.get("dice") else "picks at random"
        low = (
            " (low rolls give the first, high rolls the last)"
            if rule.get("dice")
            else ""
        )
        out.append(f"{when}, {how} for one reward{low}: {options}.")
    if count := rule.get("gray_orbs"):
        out.append(f"Gives {count} gray loot orb{'s' if count > 1 else ''} now.")
    if chance := rule.get("bonus_gray"):
        out.append(
            f"Each loot orb you collect has a {_pct(chance)} chance to add a gray orb."
        )
    if stats := rule.get("prepare"):
        out.append(
            f"Each unit gains {_stats(stats)} when you get it, and again at each "
            "round start it spends on your bench, up to 4 times."
        )
    if rule.get("slice"):
        out.append(
            "In rounds 1 and 2 of each stage, gives a random champion costing "
            "(stage - 1), until a 5-cost has been given."
        )
    if cost := rule.get("protagonist"):
        out.append(
            f"From the 4th round after picking, gives another copy of the same "
            f"{cost}-cost champion at the start of every round."
        )
    if target := rule.get("pilfer"):
        out.append(
            "After each player combat, the next round starts with a copy of the first "
            "enemy champion your units killed. Once the copies' total cost "
            f"reaches {target}, also gives Thief's Gloves."
        )
    if rule.get("scoreboard"):
        out.append(
            "Each round you start outside the top 4 by HP, your units gain +1.5% AD "
            "and +1.5 AP for good; while you're in the top 4 they have +10% max HP."
        )
    if price := rule.get("treasure"):
        out.append(
            "At the start of stages 2 to 6 you bank a chest; every "
            f"{price} gold spent on rerolls opens one into a Lucky Item Chest."
        )
    if target := rule.get("golden_quest"):
        out.append(
            f"The first time you hold {target} gold, gives a random 2-star 5-cost "
            "champion and 2 random completed items."
        )
    if amount := rule.get("interest_health"):
        out.append(
            f"Each gold of interest you earn gives every unit on your board +{amount} "
            "HP for good."
        )
    if combats := rule.get("solo"):
        out.append(
            f"For your first {combats} player combats, gain 1 XP for each enemy "
            f"your units kill, and 2 random components after the {_ordinal(combats)}."
        )
    if count := rule.get("death_reward"):
        out.append(
            f"Every {count} of your units that die in player combats (creep rounds "
            "don't count) gives a random component, up to 3."
        )
    if times := rule.get("tomb"):
        out.append(
            "When another player is eliminated, take one of their completed items "
            f"(up to {times} times)."
        )
    return out


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _every(timer: Mapping) -> str:
    if "At" in timer:
        return f"{_n(timer['At'])} s into combat"
    text = f"every {_n(timer['Interval'])} s in combat"
    if timer.get("Limit"):
        text += f" (up to {timer['Limit']} times)"
    return text


def _by_stage(values) -> str:
    return f"{values[0]} to {values[-1]} (rising by stage)"


FORMATIONS = {
    "line_count": "for each unit in your front {rows}",
    "center": "if it stands in the middle hex of your front row",
    "back": "if it stands in your back row",
    "adjacent": "for each adjacent ally",
    "isolated": "if no ally is adjacent",
    "shared_traits": "for each other unit sharing a trait with it",
    "twins": "if exactly 2 copies of its champion are fielded",
    "active_traits": "for each active trait (not counting one-unit traits)",
    "bronze_traits": "for each trait at its first breakpoint",
}


def _combat(rule: Mapping, owned: Mapping) -> list[str]:
    """CombatAugment rules (engine/combat_augments.py)."""
    out = []
    if stats := rule.get("Stats"):
        out.append(f"In combat, your units gain {_stats(stats)}.")
    if "PrecisionExtra" in rule:
        out.append(
            "Your units' abilities can crit; units that could already crit with "
            f"abilities gain +{_pct(rule['PrecisionExtra'])} crit damage."
        )
    if f := rule.get("Formation"):
        rows = f"{f['FrontRows']} rows" if f.get("FrontRows", 1) > 1 else "row"
        where = FORMATIONS[f["Kind"]].format(rows=rows)
        who = "Each unit"
        if f.get("RecipientFirstRow"):
            who = f"Each unit behind your first {f['RecipientFirstRow']} rows"
        if stats := f.get("Stats"):
            out.append(f"{who} gains {_stats(stats)} {where}.")
        if shield := f.get("Shield"):
            out.append(
                f"{who} gets a {shield} HP shield for {f['Duration']} s {where}."
            )
        if share := f.get("ShieldMaxHealth"):
            out.append(
                f"{who} gets a shield of {_pct(share)} of its max HP for "
                f"{f['Duration']} s {where}."
            )
        if (start := f.get("StartingHealth")) is not None:
            out.append(f"Back-row units start combat at {_pct(start)} HP.")
    if burn := rule.get("Burn"):
        out.append(
            f"Enemies burn for {_pct(burn['Total'])} of their max HP over "
            f"{burn['Duration']} s and have {_pct(burn['Wound'])} healing reduction."
        )
    for timer in rule.get("Timers", ()):
        effects = []
        if "Stun" in timer:
            effects.append(f"stuns every enemy for {_n(timer['Stun'])} s")
        if "HealMissing" in timer:
            heal = f"heals your units {_pct(timer['HealMissing'])} of their missing HP"
            if "HealCap" in timer:
                heal += f" (at most {timer['HealCap']})"
            effects.append(heal)
        if "HealMax" in timer:
            effects.append(f"heals your units {_pct(timer['HealMax'])} of their max HP")
        if stats := timer.get("Stats"):
            effects.append(f"gives your units {_stats(stats)} (stacking)")
        if stats := timer.get("EnemyFrontStats"):
            effects.append(
                f"gives enemies in their front {timer['EnemyRows']} rows {_stats(stats)} (stacking)"
            )
        if arcs := timer.get("ItemArcs"):
            effects.append(
                f"each of your units holding {arcs['Items']}+ items zaps the "
                f"{arcs['Targets']} nearest enemies for {_by_stage(arcs['DamageByStage'])} "
                "magic damage"
            )
        when = _every(timer)
        if timer.get("Outnumbered"):
            when += " while you're outnumbered"
        out.append(f"{when[0].upper()}{when[1:]}, {_list(effects)}.")
    if rage := rule.get("BloodRage"):
        out.append(
            f"Your units gain {_pct(rage['Low'])} damage amp, rising to "
            f"{_pct(rage['High'])} as they fall to {_pct(rage['MinimumHealth'])} HP."
        )
    if moon := rule.get("Moonlight"):
        out.append(
            "A random 1-cost unit fights with 3-star HP and AD and gains "
            f"{_stats(moon)}."
        )
    if crown := rule.get("Crown"):
        out.append(
            f"Your strongest unit (most stars, then cost) gains {_stats(crown)}, but "
            "if it dies you lose the fight."
        )
    if solo := rule.get("Solo"):
        out.append(
            f"Until you've played {solo['Combats']} player combats, your strongest unit gains "
            f"{_stats(solo['Stats'])}."
        )
    if dancers := rule.get("Dancers"):
        out.append(
            f"Every {dancers['Interval']} s in combat, your units gain "
            f"+{_pct(dancers['AttackSpeed'])} attack speed for each unit in your "
            "last 3 bench slots (stacking)."
        )
    if dummy := rule.get("Dummy"):
        out.append(_dummy(dummy, owned.get("dummy_from_army")))
    if clone := rule.get("Clone"):
        out.append(
            f"The unit in the middle of your row {clone['Row'] + 1} (counting from "
            f"the front) is cloned at the start of combat; the clone has "
            f"{_pct(clone['Health'])} HP."
        )
    if gale := rule.get("Gale"):
        out.append(
            f"Every {gale['Mana']} mana your team spends stuns every enemy for "
            f"{_n(gale['Duration'])} s."
        )
    if per := rule.get("TrueDamagePerStar"):
        out.append(
            f"Your units deal {_pct(per)} of their damage again as true damage per star level."
        )
    if cap := rule.get("Crossfire"):
        out.append(
            "Each hit on the same enemy adds 1% of the damage again as true damage, "
            f"up to {_pct(cap)}."
        )
    if nth := rule.get("NthAttack"):
        hits = []
        if ratio := nth.get("TrueDamageAD"):
            hits.append(f"deals {_pct(ratio)} of its AD as bonus true damage")
        if extra := nth.get("ExtraAttackDamage"):
            hits.append(f"deals {_pct(extra)} more damage")
        if heal := nth.get("HealDamage"):
            hits.append(
                f"heals for {_pct(heal)} of the damage, with overhealing kept as a "
                f"shield of up to {nth['ShieldCap']}"
            )
        out.append(f"Every {_ordinal(nth['Every'])} attack {_list(hits)}.")
    if charge := rule.get("AttackRetaliation"):
        out.append(
            f"Every {_ordinal(charge['Every'])} time one of your units is attacked "
            f"(at most once per {charge['Cooldown']} s), it deals "
            f"{_by_stage(charge['DamageByStage'])} magic damage to enemies within "
            f"{charge['Radius']} hex."
        )
    if chance := rule.get("UnitemizedDeathGoldChance"):
        out.append(
            f"Each of your itemless units that dies has a {_pct(chance)} chance to give 1 gold."
        )
    if chance := rule.get("EnemyDeathGoldChance"):
        out.append(
            f"Each enemy your units kill has a {_pct(chance)} chance to give 1 gold."
        )
    if heal := rule.get("EnemyDeathHeal"):
        out.append(f"When an enemy dies, your unit nearest to it heals {heal} HP.")
    if stats := rule.get("SharedTraitDeathStats"):
        out.append(
            f"When one of your units dies, allies sharing a trait with it gain {_stats(stats)}."
        )
    if noble := rule.get("FirstDeathResists"):
        out.append(
            f"When your first unit dies, your other units gain {noble['Base']} armor "
            f"and MR plus {_pct(noble['Share'])} of its own."
        )
    if below := rule.get("Below"):
        effects = []
        if stats := below.get("Stats"):
            effects.append(f"gains {_stats(stats)}")
        if heal := below.get("HealMax"):
            effects.append(f"heals {_pct(heal)} of its max HP")
        out.append(
            f"The first time each unit falls below {_pct(below['Fraction'])} HP, it "
            f"{_list(effects)}."
        )
    return out


def _dummy(dummy: Mapping, army: Mapping | None) -> str:
    count = dummy.get("Count", 1)
    parts = [f"{dummy['Health']} HP"] if dummy["Health"] > 1 else []
    if per := dummy.get("HealthPerStage"):
        parts.append(f"{per} HP per stage")
    if army:
        parts.append(f"{_pct(army['health'])} of your army's total HP at pick time")
    text = (
        f"Each combat starts with {count} Training Dumm{'ies' if count > 1 else 'y'} "
        f"near your front centre, with {' plus '.join(parts)}"
    )
    if army and army.get("attack"):
        text += f", and {_pct(army['attack'])} of your army's total AD"
    text += "."
    if stun := dummy.get("Stun"):
        text += f" {'Each' if count > 1 else 'It'} stuns enemies within 2 hexes for {_n(stun)} s when placed."
    if gold := dummy.get("Gold"):
        text += f" Every {dummy['Interval']} s it lives, it gives {gold} gold."
    if zap := dummy.get("Zap"):
        text += (
            f" Every {dummy['Interval']} s it deals {_pct(zap)} of their max HP as "
            "true damage to the 3 nearest enemies."
        )
    return text


def _player(params: Mapping) -> list[str]:
    """Player-level keys read by engine/player.py and engine/augments.py."""
    out = []
    if slots := params.get("board_slots"):
        out.append(f"+{slots} team size.")
    if delta := params.get("next_augment_tier_delta"):
        tier = "higher" if delta > 0 else "lower"
        out.append(f"Your next augment offer is {abs(int(delta))} tier {tier}.")
    if (cap := params.get("interest_cap_override")) is not None:
        out.append(
            "You earn no interest." if not cap else f"Max interest becomes {cap} gold."
        )
    if bonus := params.get("interest_cap_bonus"):
        out.append(f"+{bonus} max interest.")
    if discount := params.get("xp_purchase_discount"):
        out.append(f"Buying XP costs {discount} gold less.")
    if bonus := params.get("xp_purchase_bonus"):
        out.append(f"Buying XP gives {bonus} more XP.")
    if cap := params.get("PlayerLevelCap"):
        out.append(f"Raises the max level to {cap}.")
    if params.get("PreventPlayerHealing"):
        out.append("You can't heal player HP.")
    if chance := params.get("RerollRefundChance"):
        out.append(f"Each reroll has a {_pct(chance)} chance to give a free reroll.")
    if count := params.get("CraftedRerolls"):
        out.append(f"Completing an item gives {count} free rerolls.")
    if mult := params.get("PvpLossDamageMultiplier"):
        out.append(f"You take {mult}× damage when you lose a fight.")
    if limit := params.get("PvpLossDamageLimit"):
        out.append(f"You take at most {limit} damage per lost fight.")
    return out


def _unit_bonuses(bonuses: Mapping) -> list[str]:
    who = {
        "unequipped": "Units without items",
        "equipped": "Units holding items",
        "cost_3_or_emblem": "3-cost units and units holding an emblem",
    }
    out = []
    for selector, stats in bonuses.items():
        name = who.get(selector) or f"{selector.removeprefix('cost_')}-cost units"
        out.append(f"{name} gain {_stats(stats)} in combat.")
    return out


def _scaling(scaling: Mapping) -> list[str]:
    per = {
        "per_level": "per player level",
        "per_missing_health": "per player HP you've lost",
        "per_equipped_item": "per item equipped across your units",
    }
    return [
        f"Every unit on your board gains {_stats(stats)} {per[kind]}."
        for kind, stats in scaling.items()
    ]
