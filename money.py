"""Exact decimal helpers. Every rounding in the pipeline goes through here (half up)."""
from decimal import Decimal, ROUND_HALF_UP, getcontext
getcontext().prec = 28
CENT = Decimal("0.01")

def D(x):
    if x is None or (isinstance(x, float) and x != x):
        return Decimal(0)
    return Decimal(str(x))

def cents(x):
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)

def whole(x):
    return int(D(x).quantize(Decimal(1), rounding=ROUND_HALF_UP))

def day_share(amount, days, year_days=365):
    """amount x days / year_days, rounded once to cents half up."""
    return cents(D(amount) * D(days) / D(year_days))
