"""Source-bound native modifier-channel arithmetic (doc 99 entry 161.70).

Only already qualified contributions enter this reducer. It preserves each
operation's stored order and the native float32 arithmetic sequence. Conversion
of historical engine providers into native attributes is a separate projection.
"""
from __future__ import annotations

import math
import re
import struct
from dataclasses import dataclass

_OPERATIONS = {
    'AddBase': 0, 'Additive': 0, 'MultiplyAdditive': 1, 'Multiplicitive': 1,
    'DivideAdditive': 2, 'Division': 2, 'Override': 3, 'Minimum': 4,
    'Maximum': 5, 'MultiplyCompound': 6, 'AddFinal': 7,
}
_FLOAT_MAX = struct.unpack('<f', bytes.fromhex('ffff7f7f'))[0]
_DIVISION_EPSILON = struct.unpack('<f', bytes.fromhex('77cc2b32'))[0]
# Actual current-attribute setter bound, separately from channel reduction.
NATIVE_ATTACK_SPEED_FLOOR = struct.unpack('<f', bytes.fromhex('0ad7233c'))[0]


def _float(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('native modifier requires a finite number')
    try:
        return struct.unpack('<f', struct.pack('<f', value))[0]
    except (OverflowError, struct.error) as error:
        raise ValueError('native modifier exceeds finite float32 range') from error


def _channel(value):
    if type(value) is int and 0 <= value <= 255:
        return value
    if type(value) is str:
        match = re.fullmatch(r'(?:EGameplayModEvaluationChannel::)?Channel([0-9]+)', value)
        if match and 0 <= int(match[1]) <= 255:
            return int(match[1])
    raise ValueError('native modifier requires a typed numeric channel')


def _operation(value):
    if type(value) is not str:
        raise ValueError('native modifier operation is unknown')
    name = value.removeprefix('EGameplayModOp::')
    if name not in _OPERATIONS:
        raise ValueError('native modifier operation is unknown')
    return _OPERATIONS[name]


@dataclass(frozen=True)
class NativeStatModifier:
    attribute: str
    operation: str
    channel: str | int
    value: float
    qualified: bool = True
    attribute_owner: str | None = None

    def __post_init__(self):
        if type(self.attribute) is not str or not self.attribute or type(self.qualified) is not bool:
            raise ValueError('native modifier attribute/qualification is invalid')
        if self.attribute_owner is not None and (type(self.attribute_owner) is not str or not self.attribute_owner):
            raise ValueError('native modifier attribute owner is invalid')
        _operation(self.operation)
        _channel(self.channel)
        _float(self.value)


def reduce_modifiers(base, modifiers):
    """Reduce one native attribute, never flattening its operators/channels."""
    value = _float(base)
    channels = {}
    for modifier in modifiers:
        operation = _operation(modifier.operation)
        channel = _channel(modifier.channel)
        magnitude = _float(modifier.value)
        qualified = getattr(modifier, 'qualified', True)
        if type(qualified) is not bool:
            raise ValueError('native modifier qualification must be boolean')
        if qualified:
            channels.setdefault(channel, []).append((operation, magnitude))
    for channel in sorted(channels):
        entries = channels[channel]
        override = next((magnitude for operation, magnitude in entries if operation == 3), None)
        if override is not None:
            value = override
            continue
        adds = final = 0.0
        multiply = divide = compound = 1.0
        floor, ceiling = -_FLOAT_MAX, _FLOAT_MAX
        for operation, magnitude in entries:
            if operation == 0:
                adds = _float(adds + magnitude)
            elif operation == 1:
                multiply = _float(_float(multiply + magnitude) - 1.0)
            elif operation == 2:
                divide = _float(_float(divide + magnitude) - 1.0)
            elif operation == 4:
                ceiling = min(ceiling, magnitude)
            elif operation == 5:
                floor = max(floor, magnitude)
            elif operation == 6:
                compound = _float(compound * magnitude)
            elif operation == 7:
                final = _float(final + magnitude)
        if abs(divide) <= _DIVISION_EPSILON:
            divide = 1.0
        value = _float(value + adds)
        value = _float(value * multiply)
        value = _float(value / divide)
        value = _float(value * compound)
        value = _float(value + final)
        value = min(max(value, floor), ceiling)
    return value
