"""Unit conversion and one rounding per 24-hour bill for both plans and reviews."""
from decimal import Decimal

from domain.energy.load_profile import KWH_SCALE

PRICE_SCALE = 10_000


def scaled(value: float, scale: int, maximum: int) -> int:
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError("Value out of range")
    units = Decimal(str(value)) * scale
    if units != int(units):
        raise ValueError("Excess decimal places")
    return int(units)


def cost_cents(load: list[int], rates: list[int], *, days: int = 1) -> int:
    """Mean daily charge in cents. Round only after summing all intervals."""
    units = sum(k * p for k, p in zip(load, rates, strict=True))
    divisor = KWH_SCALE * PRICE_SCALE * days // 100
    return (units + divisor // 2) // divisor
