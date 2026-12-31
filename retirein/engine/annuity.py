"""Annuity payment arithmetic; the entered rate is a user assumption."""

from __future__ import annotations


def annuity_income(
    purchase: float, annual_rate: float, elapsed_months: int = 0, escalation: float = 0,
) -> float:
    if purchase < 0 or annual_rate < 0 or elapsed_months < 0 or escalation <= -1:
        raise ValueError("Invalid annuity purchase, rate, elapsed time or escalation")
    return float(purchase * annual_rate / 12 * (1 + escalation) ** (elapsed_months / 12))
