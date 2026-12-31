"""Independent arithmetic checks against monthly engine outputs."""

from datetime import date

import numpy as np
import pytest

from retirein.engine.accumulation import accumulate
from retirein.engine.emergency import AccountState, WithdrawalContext, withdraw
from retirein.engine.expenses import expense_schedule, required_corpus
from retirein.engine.montecarlo import simulate
from retirein.engine.rules_loader import load_rules
from retirein.engine.scenarios import run_plan
from retirein.engine.schemas import (
    Asset,
    Expense,
    Plan,
    Profile,
    SimulationSettings,
    Spouse,
)
from retirein.engine.solvers import swr_grid


@pytest.mark.parametrize("annual_return,deposit,months", [(0.0, 5000.0, 12), (0.12, 3000.0, 24)])
def test_accumulation_matches_independent_month_loop(annual_return: float, deposit: float, months: int) -> None:
    start_balance = 100_000.0
    asset = Asset(id="fund", kind="mutual_fund", current_balance=start_balance, contribution=deposit, expected_return=annual_return, tax_category="exempt", asset_class="equity")
    plan = Plan(start_date=date(2026, 12, 1), profile=Profile(current_age=40, retirement_age=40 + months / 12), assets=[asset])
    output = accumulate(plan, load_rules())
    monthly = (1 + annual_return) ** (1 / 12) - 1
    expected = start_balance
    for _ in range(months):
        expected = expected * (1 + monthly) + deposit
    assert output.balances["fund"][-1] == pytest.approx(expected, rel=1e-9)
    assert sum(output.contributions["fund"]) == pytest.approx(deposit * months)
    for opening, close, growth, contribution in zip(output.balances["fund"][:-1], output.balances["fund"][1:], output.growth["fund"], output.contributions["fund"]):
        assert close == pytest.approx(opening + growth + contribution, abs=1e-6)


def test_growing_annuity_equal_rates_and_present_value_exponent() -> None:
    monthly = 0.005
    annual = (1 + monthly) ** 12 - 1
    base = 27_000.0
    count = 240
    needs = np.array([base * (1 + monthly) ** t for t in range(count)], dtype=np.float64)
    assert required_corpus(needs, annual) == pytest.approx(base * count, rel=1e-10)
    one_time = np.array([0.0, 0.0, 1_000_000.0], dtype=np.float64)
    assert required_corpus(one_time, annual) == pytest.approx(1_000_000 / (1 + monthly) ** 2)


def test_survivor_expense_ratio_applied_once() -> None:
    # Catches: Retirement decumulation applies a survivor reduction already included in the expense schedule a second time.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=62, death_age=61,
                        marital_status="married", spouse=Spouse(age=60, retirement_age=60,
                        survivor_expense_ratio=0.7, horizon_age=62)),
        expenses=[Expense(category="living", amount_today=10_000, inflation_rate=0)],
    )
    schedule = expense_schedule(plan)
    assert schedule.total[0] == pytest.approx(10_000)
    assert schedule.total[12] == pytest.approx(7_000)
    outcome = run_plan(plan, load_rules())
    assert outcome.retirement.expenses[12] == pytest.approx(7_000)


def test_liquid_emergency_reconciles_to_source_balance() -> None:
    asset = Asset(id="reserve", kind="cash", current_balance=100_000, tax_category="exempt")
    state = AccountState(asset, 100_000, 100_000)
    plan = Plan(start_date=date(2026, 12, 1), assets=[asset])
    result = withdraw([state], 60_000, WithdrawalContext(plan, load_rules(), month=0))
    assert result.net + result.shortfall == pytest.approx(result.target)
    assert sum(line.net for line in result.audit) == pytest.approx(result.net)
    assert sum(line.gross for line in result.audit) + state.balance == pytest.approx(100_000)
    assert state.balance >= 0


def test_more_spending_cannot_improve_seeded_mc_success() -> None:
    # Catches: With identical draws, higher living costs incorrectly improve modeled success.
    asset = Asset(id="portfolio", kind="mutual_fund", current_balance=4_000_000, asset_class="equity", tax_category="exempt")
    settings = SimulationSettings(paths=100, seed=17)
    base = Plan(start_date=date(2026, 12, 1), profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=65), assets=[asset], expenses=[Expense(category="living", amount_today=20_000)], simulation=settings)
    high = base.model_copy(update={"expenses": [Expense(category="living", amount_today=80_000)]})
    rules = load_rules()
    low_result = simulate(base, rules, settings, np.random.default_rng(17))
    high_result = simulate(high, rules, settings, np.random.default_rng(17))
    assert high_result.success_probability <= low_result.success_probability


def test_higher_swr_cannot_improve_success_with_common_seed() -> None:
    # Catches: The withdrawal-rate grid reports greater success for a more aggressive withdrawal rate.
    asset = Asset(id="portfolio", kind="mutual_fund", current_balance=4_000_000,
                  asset_class="equity", tax_category="exempt")
    plan = Plan(start_date=date(2026, 12, 1), profile=Profile(current_age=60, retirement_age=60,
                planning_horizon_age=65), assets=[asset], simulation=SimulationSettings(paths=30, seed=17))
    grid = swr_grid(plan, load_rules(), rates=(0.03, 0.04, 0.05), horizons=(5,),
                    equity_shares=(0.5,), seed=17, paths_per_cell=30)
    scores = grid.success[0, 0, 0]
    assert scores[0] >= scores[1] >= scores[2]
