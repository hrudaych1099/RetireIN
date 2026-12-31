"""Retirement phase accounting and rule gates."""

from datetime import date
from typing import Literal

import numpy as np
import pytest

from retirein.engine.accumulation import accumulate
from retirein.engine.annuity import annuity_income
from retirein.engine.decumulation import decumulate
from retirein.engine.emergency import AccountState, WithdrawalContext, withdraw
from retirein.engine.expenses import expense_schedule
from retirein.engine.rules_loader import load_rules
from retirein.engine.schemas import (
    NPS,
    PPF,
    Asset,
    Emergency,
    Expense,
    Macro,
    Plan,
    Profile,
    Strategy,
    StrategyKind,
    TaxInputs,
)
from retirein.engine.strategies import StrategyState, make_strategy


def _plan(**updates: object) -> Plan:
    base = Plan(
        start_date=date(2026, 4, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        assets=[Asset(id="savings", kind="cash", current_balance=600_000, expected_return=0, tax_category="exempt")],
        expenses=[Expense(amount_today=10_000, inflation_rate=0)],
    )
    return base.model_copy(update=updates)


@pytest.mark.parametrize(
    "kind", ["expense_driven", "fixed_real", "fixed_percentage", "guardrails", "bucket", "floor_upside"],
)
def test_cash_ledger_and_no_mutation(kind: StrategyKind) -> None:
    # Catches: A strategy double-counts withdrawals, surplus cash, or taxes in the monthly ledger.
    plan = _plan(
        expenses=[Expense(amount_today=120_000, inflation_rate=0)],
        tax=TaxInputs(other_income=1_400_000),
        macro=Macro(cash_return=0, debt_return=0),
        strategy=Strategy(kind=kind, target_monthly_spend=15_000),
    )
    rules = load_rules()
    accumulation = accumulate(plan, rules)
    original = accumulation.accounts[0].balance
    result = decumulate(plan, rules, accumulation, expense_schedule(plan))
    assert result.success
    assert np.all(result.taxes > 0)
    assert np.all(result.net_withdrawals > 0)
    np.testing.assert_allclose(
        result.income, result.expenses + np.diff(result.balances) + result.taxes,
    )
    assert accumulation.accounts[0].balance == original


def test_shortfall_and_emergency_audit() -> None:
    event = Emergency(name="repair", month=0, amount=20_000, amount_basis="nominal")
    plan = _plan(
        assets=[Asset(id="savings", kind="cash", current_balance=15_000, expected_return=0, tax_category="exempt")],
        emergencies=[event],
    )
    rules = load_rules()
    result = decumulate(plan, rules, accumulate(plan, rules), expense_schedule(plan))
    assert not result.success
    assert result.shortfalls[0] > 0
    assert any(entry.kind == "emergency" and entry.name == "repair" for entry in result.audit)


def test_withdrawing_previously_recognized_deposit_interest() -> None:
    # Catches: Redeeming accrued deposit interest incurs slab tax again after monthly recognition.
    plan = _plan(
        assets=[Asset(id="deposit", kind="fd", current_balance=100_000, cost_basis=100_000,
                      expected_return=1.01**12 - 1, tax_category="interest")],
        expenses=[],
        emergencies=[Emergency(month=1, amount=101_000, amount_basis="nominal",
                               allowed_sources=["deposit"])],
        macro=Macro(cash_return=0),
        tax=TaxInputs(other_income=1_400_000),
    )
    rules = load_rules()
    result = decumulate(plan, rules, accumulate(plan, rules), expense_schedule(plan))
    assert result.net_withdrawals[1] == pytest.approx(101_000)
    assert result.tax_by_fy["primary", 2026].taxable_income == pytest.approx(1_401_000)


def test_nps_rule_based_exit_and_annuity() -> None:
    # Catches: An immediate NPS annuity purchase produces no retirement income.
    plan = _plan(
        assets=[Asset(id="nps", kind="nps", current_balance=1_000_000, nps=NPS(tier=1), tax_category="nps")],
        expenses=[],
    )
    rules = load_rules()
    result = decumulate(plan, rules, accumulate(plan, rules), expense_schedule(plan))
    assert any(entry.kind == "nps_annuity_purchase" for entry in result.audit)
    assert result.income[0] > 0
    assert np.isclose(annuity_income(200_000, 0.06), 1000)


def test_ppf_without_opening_history_stays_locked() -> None:
    plan = _plan()
    account = AccountState(Asset(id="ppf", kind="ppf", current_balance=100_000), 100_000, 100_000)
    result = withdraw([account], 1000, WithdrawalContext(plan, load_rules(), 0))
    assert result.shortfall == 1000


def test_strategy_budget_can_cut_discretionary_spend() -> None:
    # Catches: A strategy with a low budget draws for discretionary spending or marks the gap essential.
    plan = _plan(
        strategy=Strategy(kind="fixed_percentage", initial_withdrawal_rate=0.01),
        expenses=[Expense(amount_today=10_000, inflation_rate=0, essential=False)],
    )
    rules = load_rules()
    result = decumulate(plan, rules, accumulate(plan, rules), expense_schedule(plan))
    assert np.isclose(result.net_withdrawals[0], 500)
    assert np.isclose(result.shortfalls[0], 9500)
    assert result.essential_shortfalls[0] == 0


@pytest.mark.parametrize("timing", ["start", "end"])
@pytest.mark.parametrize("opening_balance", [100_000, 9_000], ids=["funded", "depleted"])
def test_withdrawal_timing_and_partial_depletion(
    timing: Literal["start", "end"], opening_balance: float,
) -> None:
    # Catches: A withdrawal grows the wrong balance or skips the partial payment when the account empties.
    base = _plan(
        assets=[Asset(id="savings", kind="cash", current_balance=opening_balance,
                      expected_return=0.12, tax_category="exempt")],
    )
    plan = base.model_copy(update={"withdrawal_timing": timing})
    rules = load_rules()
    result = decumulate(plan, rules, accumulate(plan, rules), expense_schedule(plan))
    growth = 1.12 ** (1 / 12)
    available = opening_balance * growth if timing == "end" else opening_balance
    paid = min(available, 10_000)
    closing = (available - paid) * growth if timing == "start" else available - paid
    assert result.net_withdrawals[0] == pytest.approx(paid)
    assert result.balances[1] == pytest.approx(closing)
    assert result.essential_shortfalls[0] == pytest.approx(10_000 - paid)
    if opening_balance < 10_000:
        assert result.depletion_age == plan.profile.retirement_age
        assert np.all(result.net_withdrawals[1:] == 0)


def test_fixed_percentage_recomputes_only_annually() -> None:
    # Catches: A fixed-percentage budget resets before the annual review or ignores the reviewed balance.
    strategy = make_strategy(Strategy(kind="fixed_percentage", initial_withdrawal_rate=0.06))
    first = StrategyState(1_000_000, 600_000, 10_000, 0, 1, 1)
    reduced = StrategyState(1_000_000, 300_000, 10_000, 0, 1, 1)
    assert strategy.step(first, 0) == strategy.step(reduced, 1) == pytest.approx(3000)
    assert np.isclose(strategy.step(reduced, 12), 1500)


@pytest.mark.parametrize(
    ("balance", "previous_return", "deflator", "expected"),
    [
        pytest.param(1_000_000, -0.05, 1.1, 1000, id="skip-inflation"),
        pytest.param(500_000, -0.05, 1.0, 900, id="cut-above-upper-band"),
        pytest.param(2_000_000, 0.05, 1.0, 1100, id="raise-below-lower-band"),
    ],
)
def test_guardrail_annual_adjustments(
    balance: float, previous_return: float, deflator: float, expected: float,
) -> None:
    # Catches: An annual guardrail omits or reverses a spending adjustment, or indexes after a loss.
    strategy = make_strategy(Strategy(
        kind="guardrails", target_monthly_spend=1000, initial_withdrawal_rate=0.012,
        guardrail_band=0.2, guardrail_adjustment=0.1,
        guardrail_skip_inflation_after_loss=True,
    ))
    first = StrategyState(1_000_000, 1_000_000, 1000, 0, 1, 1)
    second = StrategyState(1_000_000, balance, 1000, 0, deflator, 1, previous_year_return=previous_return)
    assert strategy.step(first, 0) == 1000
    assert strategy.step(second, 12) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("rule", "equity_return", "refills_at_review"),
    [
        pytest.param("none", 0.08, False, id="no-refill"),
        pytest.param("annual", 0, True, id="annual-even-after-decline"),
        pytest.param("high_water_mark", 0.08, True, id="above-high-water-mark"),
        pytest.param("high_water_mark", 0, False, id="below-high-water-mark"),
        pytest.param("threshold", 0.08, True, id="above-threshold"),
        pytest.param("threshold", 0.03, False, id="below-threshold-despite-growth"),
    ],
)
def test_bucket_refill_transfers_without_creating_value(
    rule: Literal["none", "annual", "high_water_mark", "threshold"],
    equity_return: float,
    refills_at_review: bool,
) -> None:
    # Catches: A refill rule transfers cash outside its trigger or fails to refill after its trigger.
    plan = _plan(
        assets=[Asset(id="equity", kind="mutual_fund", asset_class="equity", current_balance=1_000_000,
                      expected_return=equity_return, tax_category="exempt")],
        expenses=[Expense(amount_today=1000, inflation_rate=0)],
        macro=Macro(debt_return=0, cash_return=0),
        strategy=Strategy(kind="bucket", bucket_cash_years=1, bucket_debt_years=1,
                          bucket_refill_rule=rule, bucket_refill_threshold=0.05),
    )
    rules = load_rules()
    result = decumulate(plan, rules, accumulate(plan, rules), expense_schedule(plan))
    first_month_equity = 976_000 * (1 + equity_return) ** (1 / 12)
    assert result.balances[1] == pytest.approx(first_month_equity + 23_000)
    refill_kinds = {"bucket_cash_refill", "bucket_debt_refill"}
    refills = {entry.month for entry in result.audit if entry.kind in refill_kinds}
    assert {entry.kind for entry in result.audit if entry.month == 0} >= refill_kinds
    assert refills == ({0, 12} if refills_at_review else {0})
    assert np.isclose(result.taxes.sum(), 0)


def test_ppf_interest_accrues_then_credits_in_march() -> None:
    # Catches: PPF interest is credited or compounded before the year-end settlement.
    plan = Plan(
        start_date=date(2026, 2, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=60 + 2 / 12),
        assets=[Asset(id="ppf", kind="ppf", current_balance=120_000,
                      ppf=PPF(opening_year=2015), expected_return=0.12)],
    )
    rules = load_rules()
    result = decumulate(plan, rules, accumulate(plan, rules), expense_schedule(plan))
    assert np.isclose(result.balances[1], 121_200)
    assert np.isclose(result.balances[2], 122_400)
    assert np.isclose(result.balances[3], 123_624)
