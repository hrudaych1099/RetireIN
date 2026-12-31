"""Deterministic plan runs and dated macro scenario assumptions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from .accumulation import AccumulationResult, accumulate
from .expenses import expense_schedule, monthly_rate
from .schemas import ASSET_CLASSES, AssumptionsSnapshot, Plan

if TYPE_CHECKING:
    from .decumulation import DecumulationResult
    from .rules_loader import RuleBook

Array = NDArray[np.float64]


@dataclass(frozen=True)
class PlanResult:
    accumulation: AccumulationResult
    retirement: DecumulationResult
    required_corpus: float
    projected_corpus: float
    funded_ratio: float
    surplus: float
    snapshot: AssumptionsSnapshot
    warnings: tuple[str, ...]
    pretax_required_corpus: float
    pretax_retirement: DecumulationResult | None = None

    @property
    def shortfall(self) -> float:
        return max(0.0, -self.surplus)


def scenario_plan(plan: Plan, rules: RuleBook, scenario: str) -> tuple[Plan, Array | None]:
    """Apply a named macro assumption and return optional time-varying rates."""
    if scenario in {"base", "custom"}:
        return plan, None
    if scenario in {"conservative", "optimistic"}:
        values = rules.get(f"macro.{scenario}", plan.start_date)
        if not isinstance(values, dict):
            raise ValueError(f"Unavailable macro scenario: {scenario}")
        return plan.model_copy(update={"macro": plan.macro.model_copy(update={**values, "preset": scenario})}), None
    values = rules.get(f"scenario.{scenario}", plan.start_date)
    if values is None:
        raise ValueError(f"Unknown scenario: {scenario}")
    if not isinstance(values, dict):
        raise TypeError(f"Invalid scenario assumption: {scenario}")
    if scenario == "stagflation":
        delta_i = float(values["inflation_delta"])
        delta_r = float(values["return_delta"])
        macro = plan.macro
        update = {
            key: max(-0.999, float(getattr(macro, key)) + delta_i)
            for key in ("general_inflation", "healthcare_inflation", "education_inflation")
        }
        update.update({
            key: max(-0.999, float(getattr(macro, key)) + delta_r)
            for key in ("equity_return", "debt_return", "gold_return", "real_estate_return", "cash_return")
        })
        return plan.model_copy(update={"macro": macro.model_copy(update=update)}), None
    if scenario in {"lost_decade", "sequence_risk"}:
        rates = np.tile(np.array([
            plan.macro.equity_return, plan.macro.debt_return, plan.macro.gold_return,
            plan.macro.real_estate_return, plan.macro.cash_return,
        ], dtype=np.float64), (plan.horizon_month + 1, 1))
        start = plan.retirement_month
        stop = min(rates.shape[0], start + int(values["duration_months"]))
        rates[start:stop, ASSET_CLASSES.index("equity")] = float(values["equity_return"])
        return plan, rates
    raise ValueError(f"Unknown scenario: {scenario}")


def run_plan(plan: Plan, rules: RuleBook, scenario: str = "base") -> PlanResult:
    from .decumulation import decumulate

    scenario_input, override = scenario_plan(plan, rules, scenario)
    expenses = expense_schedule(scenario_input)
    accumulation = accumulate(scenario_input, rules, annual_returns=override)
    retirement = decumulate(scenario_input, rules, accumulation, expenses, annual_returns=override)
    pretax_retirement = decumulate(
        scenario_input, rules, accumulation, expenses, annual_returns=override, apply_tax=False,
    )
    # Use the month-specific after-tax guaranteed income, before portfolio draws.
    net = retirement.income_net
    needs = np.maximum(0.0, retirement.expenses - net)
    pretax_needs = np.maximum(0.0, pretax_retirement.expenses - pretax_retirement.income)
    # Quote observed withdrawal friction as a monthly gross-up. This reflects
    # actual tax, penalties and exit loads without charging them twice.
    with np.errstate(divide="ignore", invalid="ignore"):
        friction = np.divide(
            retirement.withdrawals, retirement.net_withdrawals,
            out=np.ones_like(needs), where=retirement.net_withdrawals > 1e-9,
        )
    observed = retirement.net_withdrawals > 1e-9
    if np.any(observed):
        fallback = float(np.sum(retirement.withdrawals[observed]) /
                         np.sum(retirement.net_withdrawals[observed]))
        friction[~observed] = fallback
    friction = np.maximum(1.0, friction)
    discount = _discount_factors(scenario_input, rules, accumulation, override, needs.size)
    needed = float(np.dot(needs * friction, discount))
    pretax_needed = float(np.dot(pretax_needs, discount))
    corpus = accumulation.projected_corpus
    ratio = float("inf") if needed == 0 and corpus > 0 else (1.0 if needed == 0 else corpus / needed)
    warnings = list(dict.fromkeys((*accumulation.warnings, *retirement.warnings)))
    warnings.append(
        "Required corpus discounts the modeled monthly net cash need at retirement-opening "
        "asset weights. Withdrawal tax and transaction costs use observed gross/net quotes; "
        "unfilled months use the observed average. Liquidity and changing asset mix can alter "
        "the capital actually needed."
    )
    if not np.any(observed) and np.any(needs):
        warnings.append("No withdrawal quote was available to estimate tax or cost gross-up.")
    warning_tuple = tuple(warnings)
    return PlanResult(
        accumulation, retirement, needed, corpus, ratio, corpus - needed,
        AssumptionsSnapshot.from_plan(scenario_input, rules.version, scenario=scenario, warnings=warning_tuple),
        warning_tuple, pretax_needed, pretax_retirement,
    )


def _discount_factors(
    plan: Plan, rules: RuleBook, accumulation: AccumulationResult,
    override: Array | None, periods: int,
) -> Array:
    from .accumulation import annual_return

    weights = np.array([max(0.0, account.balance) for account in accumulation.accounts])
    if not weights.size or weights.sum() <= 0:
        return np.power(1 + monthly_rate(plan.macro.debt_return),
                        -np.arange(periods, dtype=np.float64))
    weights /= weights.sum()
    rates = np.empty(periods - 1, dtype=np.float64)
    for rel in range(periods - 1):
        month = plan.retirement_month + rel
        annual = np.array([
            annual_return(plan, account.asset, month, rules, override)
            for account in accumulation.accounts
        ])
        rates[rel] = float(np.dot(weights, annual))
    factors = np.ones(periods, dtype=np.float64)
    factors[1:] = np.cumprod(1 / (1 + np.array([monthly_rate(rate) for rate in rates])))
    return factors
