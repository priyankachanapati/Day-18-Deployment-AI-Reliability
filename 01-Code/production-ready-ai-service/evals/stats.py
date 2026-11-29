"""Percentiles with linear interpolation between closest ranks (numpy's default; same definition as Day 17)."""

from __future__ import annotations

import math


def percentile(values, p: float) -> float | None:
    xs = sorted(float(v) for v in values)
    if not xs:
        return None
    rank = (p / 100) * (len(xs) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (rank - lo), 1)
