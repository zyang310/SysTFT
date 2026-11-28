"""Army maximum/current-health projection from the native attribute callback.

The caller owns collection and living-player authority.  This pure attribute
operation does not award healing, pick up loot, or decide elimination.
"""

from dataclasses import dataclass


def _integer(value, name, *, minimum=None):
    if (type(value) is not int or not -(2**31) <= value <= 2**31 - 1
            or (minimum is not None and value < minimum)):
        raise ValueError(f"army health requires valid integer {name}")
    return value


def validate_max_health(max_hp, hp, *, allow_unknown=True):
    """None denotes an unobserved maximum, never a freshly inferred total."""
    _integer(hp, "current health", minimum=0)
    if max_hp is None:
        if not allow_unknown:
            raise ValueError("army maximum health is unobserved")
        return
    _integer(max_hp, "maximum health", minimum=0)
    if hp > max_hp:
        raise ValueError("army current health exceeds its known maximum")


@dataclass(frozen=True)
class MaxHealthChange:
    before_max: int
    before_hp: int
    delta: int
    after_max: int
    after_hp: int


def project_max_health_delta(max_hp, hp, delta):
    """Positive maximum deltas allocate current health; decreases only clamp.

    This is the Army callback, whose positive-delta branch also applies at
    zero current health.  Actual owned collection must separately reject an
    eliminated recipient before invoking it.
    """
    validate_max_health(max_hp, hp, allow_unknown=False)
    _integer(delta, "maximum-health delta")
    after_max = _integer(max_hp + delta, "resulting maximum", minimum=0)
    allocated = hp + delta if delta >= 0 else hp
    after_hp = max(0, min(allocated, after_max))
    return MaxHealthChange(max_hp, hp, delta, after_max, after_hp)
