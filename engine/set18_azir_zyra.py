"""Native1–3star off-grid companion principals (doc99 entry161.67).

World projection, callback/proc ownership and overlap are explicit simulator
conventions. Companion presence never creates an ordinary board/pool body.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import cos, hypot, isfinite, radians, sin

from engine.effects import (
    EffectTrigger,
    register,
    register_cast_admission,
    register_validator,
)
from engine.native_fourth import COMBAT_LEVEL_MAX, level_value
from engine.schema import STAR_LEVELS
from engine.stats import StatBonuses
from engine.unit import StatusEffect

AZIR = 'ability_DA_18_Azir'
ZYRA = 'ability_DA_18_Zyra'
SUMMONER = 'DA_18_Summoner'
ATTACK_TAG = 'Damage.Specifiers.AppliesOnAttack'
SPELL_TAG = 'Damage.Specifiers.AppliesOnSpell'
SOURCE_TAG = 'Damage.Source.Unit.Summon'
CRIT_TAG = 'Damage.CritCondition.RollIfCanSpellCrit'


def _scalar(value, *, positive=False):
    try:
        valid = (type(value) in (int, float) and isfinite(value)
                 and (value > 0 if positive else value >= 0))
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('Companion native contract requires finite valid magnitude')
    return float(value)


def _count(value, *, positive=True):
    result = _scalar(value, positive=positive)
    if not result.is_integer():
        raise ValueError('Companion native contract requires integral count')
    return int(result)


def _table(value, *, counts=False):
    if not isinstance(value, (list, tuple)) or len(value) != STAR_LEVELS:
        raise ValueError('Companion native contract requires complete star table')
    for number in value:
        (_count if counts else _scalar)(number)


def _tags(value, expected):
    return isinstance(value, (tuple, list)) and list(value) == expected


def _version(value):
    if not isinstance(value, Mapping) or type(value.get('Version')) is not int or value['Version'] != 1:
        raise ValueError('Companion native contract version missing or unsupported')


def _native(params, name, star):
    # Combat level 4 is reachable only for an approved fourth principal (161.80).
    if type(star) is not int or not 1 <= star <= COMBAT_LEVEL_MAX:
        raise ValueError('Companion native contract requires supported integer combat level')
    n = params.get(name)
    _version(n)
    _table(n.get('Damage'))
    if n.get('DamageSourceTag') != SOURCE_TAG or n.get('DamageCritCondition') != CRIT_TAG:
        raise ValueError('Companion native packet source/crit contract differs')
    _scalar(n.get('NativeDefaultBoardSlotSize'), positive=True)
    if name == 'AzirNative':
        if n.get('SoldierDataID') != 'DA_18_AzirSoldier' or type(n.get('InitialApplyOnHit')) is not bool:
            raise ValueError('Companion native soldier identity/alternation missing')
        for key in ('Soldiers', 'Commands', 'FinalCallbacks', 'CornerCount', 'CornerIndexStep'):
            _count(n.get(key))
        if n['FinalCallbacks'] != n['Soldiers'] or n['Soldiers'] > n['CornerCount']:
            raise ValueError('Companion native final callback or corner count differs')
        for key in ('CommandASFactor', 'CommandRangeBonus', 'CastPhaseDuration', 'RiseDelay',
                    'CastUnlockDelay', 'BaseAttackSpeed', 'SoldierAttackDelay', 'DashThreshold',
                    'DashEventDelay', 'DashMoveSpeed', 'SoldierDespawnDelay', 'CornerAngleDegrees',
                    'CornerRadiusSlotFactor', 'CompanionOutgoingMultiplier'):
            _scalar(n.get(key), positive=True)
        if n['CommandASFactor'] < 1 or not n['RiseDelay'] <= n['CastUnlockDelay'] <= n['CastPhaseDuration']:
            raise ValueError('Companion native cast phase/AS ordering differs')
        bounds = n.get('CastSpeedClamp')
        if not isinstance(bounds, (tuple, list)) or len(bounds) != 2:
            raise ValueError('Companion native cast speed bounds missing')
        for value in bounds:
            _scalar(value, positive=True)
        if bounds[0] > bounds[1] or n.get('CommandEnableEvent') != 'DefaultPhaseBegin':
            raise ValueError('Companion native cast enable contract differs')
        if not _tags(n.get('AttackApplyingDamageTags'), [SPELL_TAG, ATTACK_TAG]) or not _tags(n.get('SpellOnlyDamageTags'), [SPELL_TAG]):
            raise ValueError('Companion native soldier packet tags differ')
    else:
        if n.get('PlantDataID') != 'DA_18_Zyra_ThornSpitter' or not _tags(n.get('DamageTags'), [SPELL_TAG]):
            raise ValueError('Companion native plant identity/tags differ')
        _table(n.get('PlantCount'), counts=True)
        for key in ('BaseShotBudget', 'TargetsPerPlant', 'PointsPerSide'):
            _count(n.get(key))
        for key in ('CastSpawnDelay', 'CastUnlockDelay', 'PlantReadyDelay', 'ShotPeriod',
                    'ShotLaunchOffset', 'TargetRetryDelay', 'RetireDelay', 'ProjectileMoveSpeed',
                    'HorizontalOffset', 'VerticalOffset'):
            _scalar(n.get(key), positive=True)
        _scalar(n.get('PositionJitterXY'))
        if n['CastSpawnDelay'] > n['CastUnlockDelay'] or n['ShotLaunchOffset'] >= n['ShotPeriod']:
            raise ValueError('Companion native plant/cast clock ordering differs')
    return n


@register_validator(AZIR)
def validate_azir(params, star):
    _native(params, 'AzirNative', star)


@register_validator(ZYRA)
def validate_zyra(params, star):
    _native(params, 'ZyraNative', star)


def _present(sim, source, generation=None):
    return (sim.by_uid.get(source.uid) is source and source.alive and source.current_hp > 0
            and source.position in sim.board
            and (generation is None or source._combat_generation == generation))


def _enemy(sim, owner, target):
    return (target is not None and _present(sim, target)
            and target.team != owner.team and not target.is_untargetable)


def _summoner(sim, source):
    bp = sim.trait_states[source.team].active.get(SUMMONER)
    if bp is None:
        return 1.0, 0
    n = bp.params.get('NativeCompanions')
    _version(n)
    return _scalar(n.get('AzirDamageMult'), positive=True), _count(n.get('ZyraExtraAttacks'), positive=False)


def _azir_jobs(sim):
    return sim.__dict__.setdefault('_azir_companion_jobs', {})


def _zyra_jobs(sim):
    return sim.__dict__.setdefault('_zyra_companion_jobs', {})


@register_cast_admission(AZIR)
def admit_azir(sim, source):
    if not _present(sim, source) or source.is_stunned:
        return False
    _summoner(sim, source)
    jobs = sim.__dict__.get('_azir_companion_jobs', {}).get(source.uid, ())
    return not any(j.owner is source and not j.cancelled and not j.finished
                   and j.generation == source._combat_generation for j in jobs)


@register_cast_admission(ZYRA)
def admit_zyra(sim, source):
    if not _present(sim, source) or source.is_stunned:
        return False
    _summoner(sim, source)
    return True


def _manager(sim):
    from engine.offgrid_companions import manager
    return manager(sim)


def _point(sim, hex_, scale):
    from engine.offgrid_companions import hex_point
    return hex_point(sim.board, hex_, scale)


def _remove_status(source, status):
    source.status_effects = [s for s in source.status_effects if s is not status]
    source._invalidate()


def _nearest(sim, source, point, scale):
    def key(target):
        position = _point(sim, target.position, scale)
        return hypot(position[0] - point[0], position[1] - point[1]), target.uid
    return sorted((t for t in sim.enemies_of(source) if _enemy(sim, source, t)), key=key)


def _retarget(sim, source, target, scale):
    if _enemy(sim, source, target):
        return target
    candidate = sim._select_target(source)
    if _enemy(sim, source, candidate):
        return candidate
    return next(iter(_nearest(sim, source, _point(sim, source.position, scale), scale)), None)


def _damage(sim, n, owner, namespace):
    # Live combat level at packet time (doc 99 entry 161.80, projection P-L3).
    base = level_value(sim, owner, namespace, 'Damage', n['Damage'], owner.combat_level)
    return base * owner.derived_stats().ability_power_multiplier


@dataclass
class _AzirJob:
    owner: object
    generation: int
    params: Mapping
    multiplier: float
    cast_lock: StatusEffect
    command_status: StatusEffect
    records: list = field(default_factory=list)
    count: int = 0
    apply_on_hit: bool = True
    corner_start: int = 0
    cancelled: bool = False
    finished: bool = False
    retirement: set = field(default_factory=set)
    moves: dict = field(default_factory=dict)


def _azir_valid(sim, job):
    return not job.cancelled and not job.finished and _present(sim, job.owner, job.generation)


def _azir_retire(sim, job):
    manager = _manager(sim)
    for record in job.records:
        if record.serial in job.retirement or not record.present:
            continue
        job.retirement.add(record.serial)
        manager.retire(record)
        def remove(record=record):
            if job.owner._combat_generation == job.generation:
                manager.remove(record)
        sim.schedule_effect(job.params['SoldierDespawnDelay'], remove)


def _azir_finish(sim, job):
    if job.finished or job.cancelled:
        return
    job.finished = True
    _remove_status(job.owner, job.command_status)
    _azir_retire(sim, job)


def _corner(sim, job, target, ordinal):
    n = job.params
    origin = _point(sim, target.position, n['NativeDefaultBoardSlotSize'])
    angle = radians(((job.corner_start + ordinal * n['CornerIndexStep']) % n['CornerCount']) * n['CornerAngleDegrees'])
    radius = n['NativeDefaultBoardSlotSize'] * n['CornerRadiusSlotFactor']
    return origin[0] + radius * cos(angle), origin[1] + radius * sin(angle)


def _move_point(sim, job, record):
    move = job.moves.get(record.serial)
    if move is None:
        return record.position
    begin, end, start, duration = move
    fraction = min(1.0, max(0.0, (sim.t - start) / duration))
    record.position = tuple(begin[i] + (end[i] - begin[i]) * fraction for i in (0, 1))
    if fraction == 1:
        job.moves.pop(record.serial, None)
    return record.position


@register(AZIR)
def azir_cast(ctx):
    n = _native(ctx.params, 'AzirNative', ctx.star_level)
    sim, owner = ctx.sim, ctx.source
    if not _present(sim, owner):
        return
    mult, _ = _summoner(sim, owner)
    initial_as = owner.derived_stats().attack_speed
    low, high = n['CastSpeedClamp']
    speed = min(high, max(low, initial_as / n['BaseAttackSpeed']))
    cast_lock = StatusEffect('azir_cast_lock', stun=True, action_lock=True, mana_lock=True)
    command = StatusEffect('azir_command', mana_lock=True, bonuses=StatBonuses({
        'attack_speed_pct': n['CommandASFactor'] - 1, 'attack_range': n['CommandRangeBonus']}))
    job = _AzirJob(owner, owner._combat_generation, n, mult, cast_lock, command,
                   apply_on_hit=n['InitialApplyOnHit'])
    _azir_jobs(sim).setdefault(owner.uid, []).append(job)
    owner.add_status(cast_lock)
    owner.add_status(command)

    def rise():
        if not _azir_valid(sim, job):
            return
        target = _retarget(sim, owner, ctx.target, n['NativeDefaultBoardSlotSize'])
        if not _enemy(sim, owner, target):
            _azir_finish(sim, job)
            return
        job.corner_start = sim.rng.randrange(int(n['CornerCount']))
        for ordinal in range(int(n['Soldiers'])):
            job.records.append(_manager(sim).create(owner, n['SoldierDataID'], _corner(sim, job, target, ordinal)))

    def unlock():
        if owner._combat_generation == job.generation:
            _remove_status(owner, cast_lock)

    sim.schedule_effect(n['RiseDelay'] / speed, rise)
    sim.schedule_effect(n['CastUnlockDelay'] / speed, unlock)


@register(AZIR, EffectTrigger.ON_ATTACK_PREPARE, secondary=True)
def azir_command(ctx):
    from engine.combat import AttackCommand, DamageType

    n = _native(ctx.params, 'AzirNative', ctx.star_level)
    sim, owner = ctx.sim, ctx.source
    jobs = _azir_jobs(sim).get(owner.uid, ())
    job = next((j for j in reversed(jobs) if j.owner is owner and not j.finished and not j.cancelled
                and j.generation == owner._combat_generation), None)
    if job is None:
        return None
    ready = (_azir_valid(sim, job) and not owner.is_stunned
             and len(job.records) == n['Soldiers'] and job.count < n['Commands'])
    nominal = _damage(sim, n, owner, 'AzirNative') * job.multiplier * n['CompanionOutgoingMultiplier']

    def launch(witness):
        if not _azir_valid(sim, job) or job.count >= n['Commands']:
            return
        job.count += 1
        final = job.count == n['Commands']
        remaining = [int(n['FinalCallbacks'])]

        def settled():
            remaining[0] -= 1
            if final and remaining[0] == 0 and _azir_valid(sim, job):
                _azir_finish(sim, job)

        for ordinal, record in enumerate(job.records):
            target = _retarget(sim, owner, ctx.target, n['NativeDefaultBoardSlotSize'])
            if not _enemy(sim, owner, target):
                settled()
                continue
            goal = _corner(sim, job, target, ordinal)
            point = _move_point(sim, job, record)
            distance = hypot(point[0] - goal[0], point[1] - goal[1])
            dash = distance > n['DashThreshold']
            if dash:
                job.moves[record.serial] = (point, goal, sim.t, distance / n['DashMoveSpeed'])

            def start_attack(record=record, target=target):
                if not _azir_valid(sim, job) or not _manager(sim).valid(record):
                    settled()
                    return
                _move_point(sim, job, record)
                delay = n['SoldierAttackDelay'] / owner.derived_stats().attack_speed

                def hit():
                    if not _azir_valid(sim, job) or not _manager(sim).valid(record):
                        settled()
                        return
                    _move_point(sim, job, record)
                    attack_applying = job.apply_on_hit
                    job.apply_on_hit = not job.apply_on_hit
                    victim = _retarget(sim, owner, target, n['NativeDefaultBoardSlotSize'])
                    try:
                        if _enemy(sim, owner, victim):
                            sim.command_damage(witness, victim,
                                               _damage(sim, n, owner, 'AzirNative') * job.multiplier * n['CompanionOutgoingMultiplier'],
                                               DamageType.MAGIC, source_label='azir_soldier',
                                               attack_applying=attack_applying,
                                               damage_source_tag=n['DamageSourceTag'])
                    finally:
                        settled()

                sim.schedule_effect(delay, hit)

            if dash:
                sim.schedule_effect(n['DashEventDelay'], start_attack)
            else:
                start_attack()

    return AttackCommand(nominal, DamageType.MAGIC, 'azir_command', launch, ready=ready)


@register(AZIR, EffectTrigger.ON_DEATH, secondary=True)
def azir_death(ctx):
    _native(ctx.params, 'AzirNative', ctx.star_level)
    for job in _azir_jobs(ctx.sim).get(ctx.source.uid, ()):
        if job.owner is ctx.source and job.generation == ctx.source._combat_generation:
            job.cancelled = True
            _remove_status(job.owner, job.cast_lock)
            _remove_status(job.owner, job.command_status)
            _azir_retire(ctx.sim, job)


@dataclass
class _Plant:
    record: object
    slot: int | None
    budget: int
    shots: int = 0
    cycle: int = 0


@dataclass
class _ZyraJob:
    owner: object
    generation: int
    params: Mapping
    locations: list
    center: tuple
    plants: list = field(default_factory=list)
    used: set = field(default_factory=set)
    cast_locks: list = field(default_factory=list)
    cancelled: bool = False


def _zyra_valid(sim, job):
    return not job.cancelled and _present(sim, job.owner, job.generation)


def _locations(sim, n):
    points = [_point(sim, h, n['NativeDefaultBoardSlotSize']) for h in sim.board]
    center = tuple(sum(p[i] for p in points) / len(points) for i in (0, 1))
    positions = []
    count = int(n['PointsPerSide'])
    for ordinal in range(1, count + 1):
        across = -1 + 2 * ordinal / (count + 1)
        for x, y in ((-n['VerticalOffset'], across * n['HorizontalOffset']),
                     (n['VerticalOffset'], across * n['HorizontalOffset']),
                     (across * n['VerticalOffset'], -n['HorizontalOffset']),
                     (across * n['VerticalOffset'], n['HorizontalOffset'])):
            jitter = n['PositionJitterXY']
            positions.append((center[0] + x + sim.rng.uniform(-jitter, jitter),
                              center[1] + y + sim.rng.uniform(-jitter, jitter)))
    return positions, center


def _slot(sim, job, ordinal):
    unused = [i for i in range(len(job.locations)) if i not in job.used]
    if not unused:
        return None, (0.0, 0.0)
    if ordinal % 2:
        allied = [i for i in unused if (job.locations[i][0] < job.center[0]) == (job.owner.team == 0)]
        choices = allied or unused
        index = choices[sim.rng.randrange(len(choices))]
    else:
        origin = _point(sim, job.owner.position, job.params['NativeDefaultBoardSlotSize'])
        index = min(unused, key=lambda i: (hypot(job.locations[i][0] - origin[0], job.locations[i][1] - origin[1]), i))
    job.used.add(index)
    return index, job.locations[index]


def _remove_plant(sim, job, plant):
    if job.owner._combat_generation != job.generation:
        return
    _manager(sim).remove(plant.record)
    if plant.slot is not None:
        job.used.discard(plant.slot)


def _plant_cycle(sim, job, plant):
    record, n, owner = plant.record, job.params, job.owner
    if not _zyra_valid(sim, job) or not _manager(sim).valid(record):
        _remove_plant(sim, job, plant)
        return
    record.attacking = True
    targets = _nearest(sim, owner, record.position, n['NativeDefaultBoardSlotSize'])[:int(n['TargetsPerPlant'])]
    if not targets:
        sim.schedule_effect(n['TargetRetryDelay'], lambda: _plant_cycle(sim, job, plant))
        return
    plant.cycle += 1
    cycle = plant.cycle

    def fire():
        from engine.combat import DamageType
        if not _zyra_valid(sim, job) or not _manager(sim).valid(record) or plant.cycle != cycle:
            return
        victims = _nearest(sim, owner, record.position, n['NativeDefaultBoardSlotSize'])[:int(n['TargetsPerPlant'])]
        if not victims:
            plant.cycle += 1
            sim.schedule_effect(n['TargetRetryDelay'], lambda: _plant_cycle(sim, job, plant))
            return
        plant.shots += 1
        for target in victims:
            point = _point(sim, target.position, n['NativeDefaultBoardSlotSize'])
            delay = hypot(point[0] - record.position[0], point[1] - record.position[1]) / n['ProjectileMoveSpeed']

            def impact(target=target):
                if (_zyra_valid(sim, job) and _manager(sim).valid(record, include_retiring=True)
                        and _enemy(sim, owner, target)):
                    sim.deal_damage(owner, target, _damage(sim, n, owner, 'ZyraNative'), DamageType.MAGIC,
                                    source_label='zyra_plant', is_attack=False,
                                    damage_source_tag=n['DamageSourceTag'])
            sim.schedule_effect(delay, impact)

    def end():
        if not _zyra_valid(sim, job) or not _manager(sim).valid(record) or plant.cycle != cycle:
            return
        if plant.shots >= plant.budget:
            _manager(sim).retire(record)
            sim.schedule_effect(n['RetireDelay'], lambda: _remove_plant(sim, job, plant))
        else:
            _plant_cycle(sim, job, plant)

    sim.schedule_effect(n['ShotLaunchOffset'], fire)
    sim.schedule_effect(n['ShotPeriod'], end)


@register(ZYRA)
def zyra_cast(ctx):
    n = _native(ctx.params, 'ZyraNative', ctx.star_level)
    sim, owner = ctx.sim, ctx.source
    if not _present(sim, owner):
        return
    _, extra = _summoner(sim, owner)
    jobs = _zyra_jobs(sim)
    job = jobs.get(owner.uid)
    if job is None or job.owner is not owner or job.cancelled or job.generation != owner._combat_generation:
        locations, center = _locations(sim, n)
        job = _ZyraJob(owner, owner._combat_generation, n, locations, center)
        jobs[owner.uid] = job
    lock = StatusEffect('zyra_cast_lock', stun=True, action_lock=True, mana_lock=True)
    job.cast_locks.append(lock)
    owner.add_status(lock)

    def spawn():
        if not _zyra_valid(sim, job):
            return
        count = level_value(sim, owner, 'ZyraNative', 'PlantCount', n['PlantCount'], ctx.star_level)
        for ordinal in range(1, int(count) + 1):
            slot, point = _slot(sim, job, ordinal)
            record = _manager(sim).create(owner, n['PlantDataID'], point)
            record.attacking = False
            plant = _Plant(record, slot, int(n['BaseShotBudget']) + extra)
            job.plants.append(plant)
            sim.schedule_effect(n['PlantReadyDelay'], lambda plant=plant: _plant_cycle(sim, job, plant))

    def unlock():
        if owner._combat_generation == job.generation:
            _remove_status(owner, lock)

    sim.schedule_effect(n['CastSpawnDelay'], spawn)
    sim.schedule_effect(n['CastUnlockDelay'], unlock)


@register(ZYRA, EffectTrigger.ON_DEATH, secondary=True)
def zyra_death(ctx):
    _native(ctx.params, 'ZyraNative', ctx.star_level)
    job = _zyra_jobs(ctx.sim).get(ctx.source.uid)
    if job is None or job.owner is not ctx.source or job.generation != ctx.source._combat_generation:
        return
    job.cancelled = True
    for lock in job.cast_locks:
        _remove_status(job.owner, lock)
    for plant in job.plants:
        _remove_plant(ctx.sim, job, plant)
