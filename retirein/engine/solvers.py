"""Bounded planning questions with explicit unsolved outcomes."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import numpy as np

from .accumulation import asset_class
from .expenses import expense_schedule, monthly_rate
from .rules_loader import _model_defaults
from .scenarios import run_plan
from .schemas import Asset, Plan

if TYPE_CHECKING:
    from .rules_loader import RuleBook

_SOLVER_DEFAULTS = _model_defaults("model_defaults.yaml", "model.solver_defaults")
_RETURN_SEARCH_BOUNDS = cast(tuple[float, float], tuple(cast(list[float], _SOLVER_DEFAULTS["return_search_bounds"])))
_SENSITIVITY_STEP = cast(float, _SOLVER_DEFAULTS["sensitivity_step"])
_SWR_RATES = tuple(cast(list[float], _SOLVER_DEFAULTS["swr_rates"]))
_SWR_HORIZONS = tuple(cast(list[int], _SOLVER_DEFAULTS["swr_horizons"]))
_SWR_EQUITY_SHARES = tuple(cast(list[float], _SOLVER_DEFAULTS["swr_equity_shares"]))


@dataclass(frozen=True)
class SolverResult:
    value: float | None
    solved: bool
    target: float
    achieved: float | None
    bounds: tuple[float, float]
    reason: str | None = None
    monthly_spending: float | None = None


@dataclass(frozen=True)
class SensitivityResult:
    base_surplus: float
    changes: dict[str, tuple[float, float]]


@dataclass(frozen=True)
class SWRGrid:
    rates: tuple[float, ...]
    retirement_ages: tuple[float, ...]
    success: np.ndarray
    horizons: tuple[int, ...]
    equity_shares: tuple[float, ...]
    rows: tuple[dict[str, float], ...]
    paths_per_cell: int | None
    scope: str = (
        "Rates are initial annual withdrawal targets; success means essential spending is covered. "
        "Equity share is a hypothetical equity/debt blend applied to ordinary investment "
        "accounts. Statutory accounts retain their rules. Monte Carlo cells use the same "
        "seed and a reduced configurable path count. Account-level withdrawal restrictions "
        "are outside the grid model."
    )


def _solve(
    evaluate: Callable[[float], float], target: float, bounds: tuple[float, float],
    *, increasing: bool = True, iterations: int = 24,
) -> SolverResult:
    low, high = bounds
    if low > high:
        raise ValueError("Solver lower bound exceeds upper bound")
    left, right = evaluate(low), evaluate(high)
    if np.isnan(left) or np.isnan(right) or left == float("-inf") or right == float("-inf"):
        return SolverResult(None, False, target, None, bounds, "Non-finite model result")
    sign = 1 if increasing else -1
    if sign * (left - target) >= 0:
        return SolverResult(low, True, target, left, bounds)
    if sign * (right - target) < 0:
        return SolverResult(None, False, target, right, bounds, "Target is outside the search bounds")
    for _ in range(iterations):
        mid = (low + high) / 2
        score = evaluate(mid)
        if sign * (score - target) >= 0:
            high, right = mid, score
        else:
            low, left = mid, score
    return SolverResult(high, True, target, right, bounds)


def _success(plan: Plan, rules: RuleBook, seed: int | None) -> float:
    if seed is None:
        result = run_plan(plan, rules)
        paid = result.retirement.success and not np.any(result.accumulation.pre_retirement_shortfalls > 1e-6)
        return max(1.0, result.funded_ratio) if paid else 0.0
    from .montecarlo import simulate

    return simulate(plan, rules, plan.simulation, np.random.default_rng(seed)).success_probability


def solve_sip(
    plan: Plan, rules: RuleBook, *, asset_id: str | None = None,
    target: float = 1.0, bounds: tuple[float, float] = (0.0, 1_000_000.0),
    seed: int | None = None,
) -> SolverResult:
    """Minimum additional monthly SIP to a selected investment asset."""
    candidates = [asset for asset in plan.assets if asset.id == asset_id] if asset_id else [
        asset for asset in plan.assets if asset.kind in {"mutual_fund", "equity", "fd", "rd", "cash"}
    ]
    if asset_id is not None and not candidates:
        return SolverResult(None, False, target, None, bounds, "Selected asset was not found")
    chosen = candidates[0] if candidates else None
    if chosen is not None and chosen.contribution_frequency != "monthly":
        return SolverResult(None, False, target, None, bounds,
                            "Selected asset uses annual deposits; choose a monthly SIP asset")
    synthetic_id = "_solver_sip"
    while any(asset.id == synthetic_id for asset in plan.household_assets):
        synthetic_id += "_"

    def evaluate(amount: float) -> float:
        assets = [
            asset.model_copy(update={"contribution": asset.contribution + amount})
            if chosen is not None and asset.id == chosen.id else asset
            for asset in plan.assets
        ]
        if chosen is None:
            assets.append(Asset(id=synthetic_id, kind="mutual_fund", asset_class="equity",
                                contribution=amount))
        return _success(plan.model_copy(update={"assets": assets}), rules, seed)

    return _solve(evaluate, target, bounds)


def earliest_retirement(
    plan: Plan, rules: RuleBook, *, target: float = 1.0,
    bounds: tuple[float, float] | None = None, seed: int | None = None,
) -> SolverResult:
    ages = bounds or (plan.current_age, plan.profile.planning_horizon_age)

    def evaluate(age: float) -> float:
        profile = plan.profile.model_copy(update={"retirement_age": age})
        return _success(plan.model_copy(update={"profile": profile}), rules, seed)

    start, end = ages
    if start > end:
        raise ValueError("Retirement age bounds are reversed")
    if start < plan.current_age or end > plan.profile.planning_horizon_age:
        raise ValueError("Retirement age bounds must lie within current age and planning horizon")
    months = range(max(0, round((start - plan.current_age) * 12)),
                   round((end - plan.current_age) * 12) + 1)
    # Scan whole years and the current month first. Retirement outcomes need
    # not improve monotonically when liquidity and dated income change.
    coarse = sorted({months.start, *range(months.start, months.stop, 12), months.stop - 1})
    for offset in coarse:
        age = plan.current_age + offset / 12
        score = evaluate(age)
        if score >= target:
            first = max(months.start, offset - 11)
            for exact in range(first, offset + 1):
                exact_age = plan.current_age + exact / 12
                exact_score = evaluate(exact_age)
                if exact_score >= target:
                    return SolverResult(exact_age, True, target, exact_score, ages)
    return SolverResult(None, False, target, evaluate(end), ages,
                        "No feasible retirement month in search bounds")


def solve_spending(
    plan: Plan, rules: RuleBook, *, target: float = 1.0,
    bounds: tuple[float, float] = (0.0, 5.0), seed: int | None = None,
) -> SolverResult:
    """Largest common multiplier on plan expense amounts that meets target."""
    def evaluate(multiplier: float) -> float:
        expenses = [item.model_copy(update={"amount_today": item.amount_today * multiplier})
                    for item in plan.expenses]
        return _success(plan.model_copy(update={"expenses": expenses}), rules, seed)

    # A decreasing score means the upper acceptable multiplier is found by bisecting
    # the inverse score, then interpreting an unmet upper bound as the maximum.
    lo, hi = bounds
    left, right = evaluate(lo), evaluate(hi)
    if left < target:
        return SolverResult(None, False, target, left, bounds, "Target is infeasible at lower spending bound")
    if right >= target:
        return SolverResult(hi, True, target, right, bounds,
                            monthly_spending=hi * sum(item.amount_today for item in plan.expenses))
    for _ in range(24):
        mid = (lo + hi) / 2
        score = evaluate(mid)
        if score >= target:
            lo, left = mid, score
        else:
            hi = mid
    return SolverResult(lo, True, target, left, bounds,
                        monthly_spending=lo * sum(item.amount_today for item in plan.expenses))


def solve_return(
    plan: Plan, rules: RuleBook, *, target: float = 1.0,
    bounds: tuple[float, float] = _RETURN_SEARCH_BOUNDS, seed: int | None = None,
) -> SolverResult:
    """Minimum common nominal annual return assumption."""
    keys = ("equity_return", "debt_return", "gold_return", "real_estate_return", "cash_return")

    def evaluate(rate: float) -> float:
        macro = plan.macro.model_copy(update={key: rate for key in keys})
        return _success(plan.model_copy(update={"macro": macro}), rules, seed)

    return _solve(evaluate, target, bounds)


def runway(plan: Plan, rules: RuleBook) -> SolverResult:
    """Return years from retirement to depletion, or to the planning horizon."""
    result = run_plan(plan, rules)
    age = result.retirement.depletion_age
    horizon = plan.age_at_month(plan.horizon_month)
    endpoint = age if age is not None else horizon
    return SolverResult(endpoint - plan.profile.retirement_age,
                        True, horizon, age, (0, horizon - plan.profile.retirement_age),
                        "Value is years after retirement; achieved is depletion age when depleted")


def sensitivity(
    plan: Plan, rules: RuleBook, *, change: float = _SENSITIVITY_STEP,
) -> SensitivityResult:
    """One-at-a-time surplus tornado using percentage-point macro changes."""
    base = run_plan(plan, rules).surplus
    keys = (
        "general_inflation", "healthcare_inflation", "education_inflation",
        "equity_return", "debt_return", "gold_return", "real_estate_return", "cash_return",
    )
    changes: dict[str, tuple[float, float]] = {}
    for key in keys:
        value = float(getattr(plan.macro, key))
        scores = []
        for direction in (-1, 1):
            macro = plan.macro.model_copy(update={key: max(-0.99, value + direction * change)})
            scores.append(run_plan(plan.model_copy(update={"macro": macro}), rules).surplus - base)
        changes[key] = scores[0], scores[1]
    for label, delta, low, high in (
        ("retirement_age", 3, plan.current_age, plan.profile.planning_horizon_age),
        ("planning_horizon_age", 5, plan.profile.retirement_age, 130.0),
    ):
        value = float(getattr(plan.profile, label))
        results = [
            run_plan(plan.model_copy(update={"profile": plan.profile.model_copy(update={
                label: min(high, max(low, value + direction * delta)),
            })}), rules).surplus - base
            for direction in (-1, 1)
        ]
        changes[label] = results[0], results[1]
    spending = []
    for multiple in (0.8, 1.2):
        varied = [
            item.model_copy(update={
                "amount_today": item.amount_today * multiple,
                "step_changes": [point.model_copy(update={"value": point.value * multiple}) for point in item.step_changes],
            })
            for item in plan.expenses
        ]
        spending.append(run_plan(plan.model_copy(update={"expenses": varied}), rules).surplus - base)
    changes["monthly_expenses"] = spending[0], spending[1]
    return SensitivityResult(base, changes)


def swr_grid(
    plan: Plan, rules: RuleBook, *,
    rates: tuple[float, ...] = _SWR_RATES,
    retirement_ages: tuple[float, ...] | None = None,
    horizons: tuple[int, ...] = _SWR_HORIZONS,
    equity_shares: tuple[float, ...] = _SWR_EQUITY_SHARES,
    seed: int | None = None, paths_per_cell: int = 500,
) -> SWRGrid:
    ages = retirement_ages or (plan.profile.retirement_age,)
    if any(rate < 0 or rate > 1 for rate in rates) or any(share < 0 or share > 1 for share in equity_shares):
        raise ValueError("SWR rates and equity shares must be between zero and one")
    if any(years <= 0 for years in horizons):
        raise ValueError("SWR horizons must be positive years")
    if seed is not None and not 1 <= paths_per_cell <= 50_000:
        raise ValueError("paths_per_cell must be between 1 and 50,000")
    grid = np.full((len(ages), len(horizons), len(equity_shares), len(rates)), np.nan)
    rows: list[dict[str, float]] = []
    for i, age in enumerate(ages):
        for h, years in enumerate(horizons):
            if age + years > 130:
                continue
            profile = plan.profile.model_copy(update={
                "retirement_age": age, "planning_horizon_age": age + years,
            })
            for e, share in enumerate(equity_shares):
                # A synthetic balanced return applies only to ordinary assets.
                macro = plan.macro
                blended_return = share * macro.equity_return + (1 - share) * macro.debt_return
                equity_vol = macro.volatilities.get("equity", 0.0)
                debt_vol = macro.volatilities.get("debt", 0.0)
                correlation = macro.correlation[0][1]
                blended_vol = float(np.sqrt(
                    (share * equity_vol) ** 2 + ((1 - share) * debt_vol) ** 2
                    + 2 * share * (1 - share) * equity_vol * debt_vol * correlation
                ))
                assets = [
                    asset.model_copy(update={"asset_class": "equity", "expected_return": blended_return})
                    if asset_class(asset) in {"equity", "debt"} and asset.kind in {
                        "cash", "emergency_fund", "mutual_fund", "equity", "fd", "rd", "other",
                    } else asset
                    for asset in plan.assets
                ]
                volatilities = dict(macro.volatilities)
                volatilities["equity"] = blended_vol
                scenario_macro = macro.model_copy(update={
                    "equity_return": blended_return, "volatilities": volatilities,
                })
                for j, rate in enumerate(rates):
                    strategy = plan.strategy.model_copy(update={
                        "kind": "fixed_real", "initial_withdrawal_rate": rate,
                    })
                    scenario = plan.model_copy(update={
                        "profile": profile, "strategy": strategy,
                        "assets": assets, "macro": scenario_macro,
                    })
                    if seed is None:
                        score = _deterministic_swr_score(scenario, rules, blended_return, rate)
                    else:
                        simulation = scenario.simulation.model_copy(update={"paths": paths_per_cell})
                        scenario = scenario.model_copy(update={"simulation": simulation})
                        score = _success(scenario, rules, seed)
                    grid[i, h, e, j] = score
                    rows.append({
                        "retirement_age": age, "horizon_years": float(years),
                        "equity_share": share, "withdrawal_rate": rate, "success": score,
                    })
    return SWRGrid(rates, ages, grid, horizons, equity_shares, tuple(rows),
                   paths_per_cell if seed is not None else None)


def _deterministic_swr_score(plan: Plan, rules: RuleBook, annual_return: float, rate: float) -> float:
    baseline = run_plan(plan, rules)
    expenses = expense_schedule(plan)
    retirement = plan.retirement_month
    balance = baseline.projected_corpus
    opening = balance
    growth = 1 + monthly_rate(annual_return)
    for rel, month in enumerate(range(retirement, plan.horizon_month + 1)):
        income = baseline.retirement.income_net[rel]
        essential = max(0.0, expenses.essential[month] - income)
        if balance + 1e-9 < essential:
            return 0.0
        target = opening * rate / 12 * expenses.deflator[month] / expenses.deflator[retirement]
        balance = max(0.0, balance - max(essential, target)) * growth
    return 1.0
