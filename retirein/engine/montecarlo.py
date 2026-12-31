"""Fast, explicitly scoped monthly portfolio simulation."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from .accumulation import annual_return, asset_class
from .emergency import emergency_amount, event_months
from .expenses import expense_schedule, financial_year
from .rules_loader import FINANCIAL_YEAR_START_MONTH
from .schemas import (
    ASSET_CLASSES,
    AssumptionsSnapshot,
    Emergency,
    Plan,
    SimulationSettings,
)

if TYPE_CHECKING:
    from .rules_loader import RuleBook
    from .scenarios import PlanResult

Array = NDArray[np.float64]


@dataclass(frozen=True)
class SimulationResult:
    success_probability: float
    depletion_ages: Array
    final_balances: Array
    percentile_paths: dict[int, Array]
    success_paths: NDArray[np.bool_]
    scope: tuple[str, ...]
    warnings: tuple[str, ...]
    seed: int | None
    paths: int
    balance_paths: Array | None = None
    real_percentile_paths: dict[int, Array] | None = None
    expected_real_shortfall: float = 0.0
    snapshot: AssumptionsSnapshot | None = None
    probability_needing_borrowing: float | None = None


def _history(settings: SimulationSettings) -> Array:
    if not settings.historical_csv:
        raise ValueError("Historical CSV text is required")
    with io.StringIO(settings.historical_csv.lstrip("\ufeff")) as stream:
        reader = csv.DictReader(stream)
        columns = (*ASSET_CLASSES, "inflation")
        if not reader.fieldnames or not set(columns).issubset(reader.fieldnames):
            raise ValueError(f"Historical CSV requires monthly columns: {', '.join(columns)}")
        data = np.asarray([[float(row[key]) for key in columns] for row in reader], dtype=np.float64)
    if data.shape[0] < settings.bootstrap_block_months or not np.isfinite(data).all():
        raise ValueError("Historical CSV has too few rows or non-finite rates")
    if np.any(data <= -1):
        raise ValueError("Historical monthly rates must be greater than -100%")
    return data


def _mortality_end(plan: Plan, settings: SimulationSettings, rng: np.random.Generator) -> NDArray[np.int32]:
    end = np.full(settings.paths, plan.horizon_month, dtype=np.int32)
    if settings.longevity_mode == "fixed":
        return end
    table = settings.mortality_table or {}
    alive = np.ones(settings.paths, dtype=bool)
    for month in range(plan.retirement_month, plan.horizon_month + 1):
        age = int(plan.age_at_month(month))
        hazard = 1 - (1 - table.get(age, 0.0)) ** (1 / 12)
        died = alive & (rng.random(settings.paths) < hazard)
        end[died] = month
        alive[died] = False
    return end


def _stochastic_opening_delta(
    plan: Plan, rules: RuleBook, baseline: PlanResult, settings: SimulationSettings,
    rng: np.random.Generator, transform: Array, sigma: Array, history: Array | None,
) -> Array:
    """Market-only accumulation variation for ordinary investment accounts."""
    assets = [asset for asset in plan.household_assets if asset.kind in {
        "cash", "emergency_fund", "mutual_fund", "equity", "fd", "rd", "gold", "other",
    }]
    if not assets or plan.retirement_month == 0:
        return np.zeros(settings.paths, dtype=np.float64)
    # The paired deterministic shadow excludes discretionary pre-retirement
    # withdrawals in both paths, isolating the market effect of changed returns.
    opening = np.array([asset.current_balance for asset in assets], dtype=np.float64)
    stochastic = np.broadcast_to(opening, (settings.paths, len(assets))).copy()
    shadow = opening.copy()
    indices = np.array([ASSET_CLASSES.index(asset_class(asset)) for asset in assets], dtype=np.intp)
    contributions = np.stack([baseline.accumulation.contributions[asset.id] for asset in assets], axis=1)
    historical_indices = np.zeros(settings.paths, dtype=np.int32)
    block = settings.bootstrap_block_months
    step = 12 if settings.return_step == "annual" else 1
    shock = np.zeros((settings.paths, len(ASSET_CLASSES) + 1), dtype=np.float64)
    volatility = np.array([
        asset.volatility if asset.volatility is not None else sigma[index]
        for asset, index in zip(assets, indices, strict=True)
    ])
    for month in range(plan.retirement_month):
        annual = np.array([annual_return(plan, asset, month, rules) for asset in assets])
        base_growth = np.exp(np.log1p(annual) / 12)
        if history is None:
            if month % step == 0:
                shock = rng.standard_normal((settings.paths, 6)) @ transform.T
            growth = np.exp(np.log1p(annual) / 12 - volatility ** 2 / 24 +
                            volatility * shock[:, indices] * np.sqrt(step / 12) / step)
        else:
            if month % block == 0:
                historical_indices = rng.integers(
                    0, history.shape[0] - block + 1, size=settings.paths, dtype=np.int32,
                )
            growth = 1 + history[historical_indices + month % block][:, indices]
        deposit = contributions[month]
        if plan.contribution_timing == "start":
            stochastic = (stochastic + deposit) * growth
            shadow = (shadow + deposit) * base_growth
        else:
            stochastic = stochastic * growth + deposit
            shadow = shadow * base_growth + deposit
    return np.sum(stochastic - shadow, axis=1)


def simulate(
    plan: Plan, rules: RuleBook, settings: SimulationSettings,
    rng: np.random.Generator,
) -> SimulationResult:
    """Simulate liquid account returns and cash deficits on the plan's monthly grid.

    The fast path is an aggregate cash-flow model. Regulatory redemption,
    contribution and tax events remain deterministic inputs and are not re-run.
    """
    from .scenarios import run_plan

    if settings.return_step == "annual" and settings.mode == "historical":
        raise ValueError("Use monthly steps for monthly historical block bootstrap")
    if plan.strategy.kind not in {"expense_driven", "fixed_real", "fixed_percentage"}:
        raise ValueError(f"Fast simulation does not implement {plan.strategy.kind} withdrawal controls")
    baseline = run_plan(plan, rules)
    flow = expense_schedule(plan)
    n = settings.paths
    months = plan.horizon_month + 1
    retirement = plan.retirement_month
    macro = plan.macro
    mean = np.array([
        macro.equity_return, macro.debt_return, macro.gold_return,
        macro.real_estate_return, macro.cash_return,
    ], dtype=np.float64)
    sigma = np.array([macro.volatilities.get(key, 0.0) for key in ASSET_CLASSES], dtype=np.float64)
    inflation_sigma = macro.inflation_volatility
    deterministic = (
        np.all(sigma == 0) and inflation_sigma == 0
        and settings.mode == "parametric" and settings.longevity_mode == "fixed"
        and all(event.probability in {0, 1} and not event.age_hazard for event in plan.emergencies)
        and not any(asset.volatility for asset in plan.household_assets)
    )
    warnings: list[str] = []
    scope = [
        ("Annual correlated lognormal shocks are spread over 12 monthly cash-flow periods."
         if settings.return_step == "annual" else
         "Monthly correlated lognormal asset returns and stochastic general inflation."),
        "Ordinary investment accounts accumulate with stochastic monthly returns before retirement. Pre-retirement cash shortfalls, tax, statutory scheme credits, and liquidity restrictions remain deterministic or outside this fast path.",
        "Expense-driven, fixed-real and fixed-percentage spending targets are modeled at aggregate portfolio level; account-level rebalancing and withdrawal order are outside this fast path.",
        "Retirement emergencies use Bernoulli draws and an annual insurance limit per path. Estimated borrowing need indicates an aggregate cash shortage during an emergency. Loan terms and source restrictions are outside the fast path.",
        ("The cash target is the deterministic retirement engine's modeled spending and emergency costs."
         if deterministic else
         "The cash target is essential spending and sampled emergencies, using pooled capital and modeled income."),
    ]
    if settings.mode == "historical":
        history = _history(settings)
        if not settings.historical_source or not settings.historical_license:
            warnings.append("Historical input source or license is missing; provenance is incomplete.")
        scope.append("Historical rows are monthly simple returns and monthly inflation; contiguous blocks are sampled with replacement.")
    else:
        history = None
    if settings.longevity_mode == "mortality_table":
        warnings.append("NEEDS VERIFICATION: mortality table is user-supplied.")
    if deterministic:
        age = baseline.retirement.depletion_age
        depletion = np.full(n, np.nan if age is None else age, dtype=np.float64)
        final = np.full(n, baseline.retirement.balances[-1], dtype=np.float64)
        success = np.full(n, baseline.retirement.success, dtype=bool)
        path = np.asarray(baseline.retirement.balances, dtype=np.float64)
        percentiles = {p: path.copy() for p in (5, 10, 25, 50, 75, 90, 95)}
        deflator = flow.deflator[retirement:]
        real_path = path / np.pad(deflator, (0, max(0, path.size - deflator.size)), mode="edge")
        return SimulationResult(float(np.mean(success)), depletion, final,
                                percentiles,
                                success, tuple(scope + ["Zero-volatility parametric mode uses the deterministic engine exactly."]),
                                tuple(warnings), settings.seed, n, real_percentile_paths={p: real_path.copy() for p in percentiles},
                                expected_real_shortfall=float(np.sum(baseline.retirement.shortfalls /
                                                                      flow.deflator[retirement:])),
                                snapshot=AssumptionsSnapshot.from_plan(plan, rules.version, seed=settings.seed),
                                probability_needing_borrowing=float(any(
                                    event.kind == "emergency" and (event.shortfall > 0 or any(
                                        line.source in {loan.name for loan in plan.loans if loan.available_limit > 0}
                                        for line in event.lines
                                    )) for event in baseline.retirement.audit
                                )))
    correlation = np.asarray(macro.correlation, dtype=np.float64)
    if correlation.shape == (5, 5):
        expanded = np.eye(6)
        expanded[:5, :5] = correlation
        correlation = expanded
    try:
        transform = np.linalg.cholesky(correlation)
    except np.linalg.LinAlgError:
        values, vectors = np.linalg.eigh(correlation)
        transform = vectors @ np.diag(np.sqrt(np.maximum(values, 0)))
    opening_delta = _stochastic_opening_delta(
        plan, rules, baseline, settings, rng, transform, sigma, history,
    )
    # Keep path matrices; shocks are generated one month at a time.
    path = np.empty((n, months - retirement + 1), dtype=np.float64)
    real_path = np.empty_like(path)
    annuitized = sum(
        item.gross for item in baseline.retirement.audit
        if item.month == retirement and item.kind in {"nps_annuity_purchase", "annuity_purchase"}
    )
    balances = np.maximum(0.0, baseline.projected_corpus - annuitized + opening_delta)
    path[:, 0] = balances
    real_path[:, 0] = balances / flow.deflator[retirement]
    end_month = _mortality_end(plan, settings, rng)
    depletion = np.full(n, np.nan, dtype=np.float64)
    success = np.ones(n, dtype=bool)
    price = np.ones(n, dtype=np.float64)
    real_shortfall = np.zeros(n, dtype=np.float64)
    source_price = flow.deflator[retirement:]
    accounts = baseline.accumulation.accounts
    weights = np.array([max(0.0, account.balance) for account in accounts], dtype=np.float64)
    mix = np.zeros(5, dtype=np.float64)
    if weights.sum() > 0:
        for weight, account in zip(weights, accounts, strict=True):
            mix[ASSET_CLASSES.index(asset_class(account.asset))] += weight / weights.sum()
    else:
        mix[ASSET_CLASSES.index("debt")] = 1
    block = max(1, settings.bootstrap_block_months)
    historical_indices = np.zeros(n, dtype=np.int32)
    net_income = baseline.retirement.income_net
    emergencies: dict[int, list[tuple[Emergency, float]]] = {}
    for event in plan.emergencies:
        schedule = event.model_copy(update={"probability": 1}) if event.age_hazard else event
        for month in event_months(plan, schedule):
            if retirement <= month <= plan.horizon_month:
                emergencies.setdefault(month, []).append((event, emergency_amount(plan, event, month)))
    deterministic_emergencies: dict[int, float] = {}
    for transaction in baseline.retirement.audit:
        if transaction.kind == "emergency":
            before = deterministic_emergencies.get(transaction.month, 0.0)
            deterministic_emergencies[transaction.month] = before + transaction.gross - transaction.insurance_offset
    inflation_state = np.full(n, np.log1p(macro.general_inflation), dtype=np.float64)
    percentage_budget = np.zeros(n, dtype=np.float64)
    insurance_used = np.zeros(n, dtype=np.float64)
    needs_borrowing = np.zeros(n, dtype=bool)
    step = 12 if settings.return_step == "annual" else 1
    monthly_inflation_floor = np.expm1(np.log1p(macro.inflation_floor) / 12)
    returns = np.zeros((n, len(ASSET_CLASSES)), dtype=np.float64)
    inflation = np.zeros(n, dtype=np.float64)
    for rel in range(months - retirement):
        month = retirement + rel
        if history is None:
            if rel % step == 0:
                shock = rng.standard_normal((n, 6)) @ transform.T
                size = np.sqrt(step / 12)
                monthly_log = np.log1p(mean) / 12 - sigma * sigma / 24 + sigma * shock[:, :5] * size / step
                returns = np.expm1(monthly_log)
                persistence = (1 - macro.inflation_mean_reversion) ** step
                inflation_state = (
                    np.log1p(macro.general_inflation) * (1 - persistence)
                    + inflation_state * persistence + inflation_sigma * shock[:, 5] * size
                )
                inflation = np.maximum(monthly_inflation_floor, np.expm1(inflation_state / 12))
        else:
            if rel % block == 0:
                historical_indices = rng.integers(0, history.shape[0] - block + 1, size=n, dtype=np.int32)
            sample = history[historical_indices + rel % block]
            returns, inflation = sample[:, :5], sample[:, 5]
        if rel:
            price *= 1 + inflation
        multiplier = price * source_price[0] / source_price[rel]
        sampled_emergency = np.zeros(n, dtype=np.float64)
        if plan.date_at_month(month).month == FINANCIAL_YEAR_START_MONTH:
            insurance_used.fill(0)
        elif rel == 0:
            start_fy = financial_year(plan.date_at_month(month))
            insurance_used.fill(sum(
                row.insurance_offset for row in baseline.accumulation.events
                if financial_year(plan.date_at_month(row.month)) == start_fy
            ))
        for event, amount in emergencies.get(month, ()):
            probability = event.age_hazard.get(int(plan.age_at_month(month)), event.probability)
            shock_expense = amount * (rng.random(n) < probability)
            if event.amount_basis == "today" and event.inflate_to_event_date:
                shock_expense *= multiplier
            if event.insurance_eligible and event.kind in {"medical", "long_term_care"}:
                cover = np.maximum(0.0, shock_expense - plan.insurance.health_deductible) * (
                    1 - plan.insurance.health_copay
                )
                if plan.insurance.health_sub_limit is not None:
                    cover = np.minimum(cover, plan.insurance.health_sub_limit)
                cover = np.minimum(cover, np.maximum(0.0, plan.insurance.health_sum_insured - insurance_used))
                insurance_used += cover
                shock_expense -= cover
            sampled_emergency += shock_expense
        ordinary = max(0.0, baseline.retirement.expenses[rel] - deterministic_emergencies.get(month, 0.0))
        mandatory = max(0.0, ordinary - flow.total[month]) + flow.essential[month]
        ordinary_essential = np.maximum(0.0, mandatory * multiplier - net_income[rel])
        need = np.maximum(0.0, ordinary * multiplier - net_income[rel])
        if plan.strategy.kind == "fixed_real":
            target: float | Array = (
                plan.strategy.target_monthly_spend if plan.strategy.target_monthly_spend is not None
                else path[:, 0] * plan.strategy.initial_withdrawal_rate / 12
            )
            need = np.maximum(ordinary_essential, target * price)
        elif plan.strategy.kind == "fixed_percentage":
            if rel % 12 == 0:
                percentage_budget = balances * plan.strategy.initial_withdrawal_rate / 12
            need = np.maximum(ordinary_essential, percentage_budget)
        need += sampled_emergency
        essential = ordinary_essential + sampled_emergency
        active = month <= end_month
        growth = 1 + returns @ mix
        available = balances if plan.withdrawal_timing == "start" else balances * growth
        needs_borrowing |= active & (sampled_emergency > 0) & (available + 1e-9 < essential)
        fail = active & (available + 1e-9 < essential)
        success[fail] = False
        newly = fail & np.isnan(depletion)
        depletion[newly] = plan.age_at_month(month)
        real_shortfall += np.where(active, np.maximum(0.0, need - available) /
                                   (price * source_price[0]), 0.0)
        if plan.withdrawal_timing == "start":
            balances = np.maximum(0.0, balances - np.where(active, need, 0.0)) * growth
        else:
            balances = np.maximum(0.0, balances * growth - np.where(active, need, 0.0))
        path[:, rel + 1] = balances
        real_path[:, rel + 1] = balances / (price * source_price[0])
    percentile_paths = {p: np.percentile(path, p, axis=0) for p in (5, 10, 25, 50, 75, 90, 95)}
    real_percentiles = {p: np.percentile(real_path, p, axis=0) for p in percentile_paths}
    return SimulationResult(float(success.mean()), depletion, balances, percentile_paths,
                            success, tuple(scope), tuple(warnings), settings.seed, n,
                            real_percentile_paths=real_percentiles,
                            expected_real_shortfall=float(real_shortfall[~success].mean()) if (~success).any() else 0.0,
                            snapshot=AssumptionsSnapshot.from_plan(plan, rules.version, seed=settings.seed),
                            probability_needing_borrowing=float(needs_borrowing.mean()))
