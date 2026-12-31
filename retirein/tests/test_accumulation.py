from datetime import date

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from retirein.engine.accumulation import accumulate, advance_loan, future_value
from retirein.engine.rules_loader import load_rules
from retirein.engine.schemas import (
    EPF,
    EPS,
    PPF,
    Asset,
    Emergency,
    Employment,
    Expense,
    Loan,
    Plan,
    Profile,
)


def _plan(*assets, **changes):
    defaults = {
        "start_date": date(2026, 4, 1),
        "profile": Profile(current_age=35, retirement_age=36, planning_horizon_age=36),
        "assets": list(assets),
    }
    return Plan(**(defaults | changes))


@pytest.mark.parametrize("timing", ["start", "end"])
@pytest.mark.parametrize("annual_return", [0, 0.08])
def test_fv_and_cash_conservation(timing, annual_return):
    monthly_growth = (1 + annual_return) ** (1 / 12) - 1
    asset = Asset(id="savings", current_balance=100_000, contribution=5000,
                  expected_return=annual_return, contribution_growth=annual_return)
    result = accumulate(_plan(asset, contribution_timing=timing, contribution_growth_mode="monthly"),
                        load_rules())
    expected = future_value(100_000, 5000, monthly_growth, 12,
                            timing=timing, monthly_contribution_growth=monthly_growth)
    assert result.projected_corpus == pytest.approx(expected, rel=1e-10)
    for key, stock in result.balances.items():
        np.testing.assert_allclose(
            np.diff(stock), result.contributions[key] + result.growth[key] - result.distributions[key],
            rtol=0, atol=1e-8,
        )


@settings(max_examples=30, deadline=None)
@given(
    base=st.floats(min_value=0, max_value=1e6),
    added=st.floats(min_value=0, max_value=50_000),
    annual_return=st.floats(min_value=-0.35, max_value=0.3),
)
def test_higher_contributions_and_returns_never_reduce_simple_corpus(base, added, annual_return):
    rules = load_rules()
    asset = Asset(id="simple", current_balance=base, contribution=2000, expected_return=annual_return)
    initial = accumulate(_plan(asset), rules).projected_corpus
    more = asset.model_copy(update={"contribution": 2000 + added, "expected_return": annual_return + 0.02})
    assert accumulate(_plan(more), rules).projected_corpus >= initial - 1e-8


@pytest.mark.parametrize(("prior_service", "eligible"), [(8.49, False), (8.5, True), (12.0, True)])
def test_epf_only_credits_interest_at_fy_end_and_predicts_eps(prior_service, eligible):
    # Catches: EPF credits interest before the financial year closes or calculates EPS from uncapped salary.
    # Catches: Ordinary EPS eligibility excludes half-year service before the ten-year pension gate.
    plan = _plan(
        Asset(id="epf", kind="epf", current_balance=120_000,
              epf=EPF(interest_rate=0.12, existing_taxable_balance=12_000)),
        Asset(id="eps", kind="eps", eps=EPS(service_years=prior_service, pensionable_salary=15_000)),
        employment=Employment(basic_pay=40_000, gross_annual_salary=600_000),
    )
    result = accumulate(plan, load_rules())
    deposit = 2 * 1800 - 15000 * 0.0833
    accrued_march = sum((120_000 + n * deposit) * 0.01 for n in range(12))
    assert result.balances["epf"][11] == pytest.approx(120_000 + 11 * deposit)
    assert result.balances["epf"][12] == pytest.approx(120_000 + 12 * deposit + accrued_march)
    assert result.epf_taxable_interest_by_fy["primary", 2026] == pytest.approx(1440)
    if eligible:
        assert result.eps_pensions[0].monthly_amount == pytest.approx(15_000 * (prior_service + 1) / 70)
    else:
        assert result.eps_pensions == ()


@pytest.mark.parametrize(("day", "months"), [(5, 12), (6, 11)])
def test_ppf_deposit_cap_and_monthly_minimum_balance(day, months):
    # Catches: PPF ignores the annual cap or credits a deposit made after the monthly cutoff.
    asset = Asset(id="ppf", kind="ppf", ppf=PPF(opening_year=2025, contribution_day=day,
                 annual_deposit=200_000, interest_rate=0.12))
    result = accumulate(_plan(asset), load_rules())
    assert result.contributions["ppf"].sum() == 150_000
    assert result.balances["ppf"][-1] == pytest.approx(150_000 + months * 1500)
    assert result.accounts[0].ppf_balance_history[2026] == result.balances["ppf"][-1]


def test_job_loss_stops_sip_and_records_shortfall():
    # Catches: A job-loss interval leaves payroll or SIPs active and hides the resulting shortfall.
    emergency = Emergency(name="Job loss", month=1, kind="job_loss", duration_months=2)
    plan = _plan(
        Asset(id="cash", kind="cash", current_balance=15_000, expected_return=0),
        Asset(id="sip", kind="mutual_fund", liquidity="locked", contribution=5_000, expected_return=0),
        employment=Employment(gross_annual_salary=1_200_000),
        expenses=[Expense(amount_today=10_000, inflation_rate=0)],
        emergencies=[emergency],
    )
    result = accumulate(plan, load_rules())
    np.testing.assert_allclose(result.salary[:4], [100_000, 0, 0, 100_000])
    np.testing.assert_allclose(result.contributions["sip"][:4], [5_000, 0, 0, 5_000])
    assert result.pre_retirement_shortfalls[2] == pytest.approx(5_000)
    assert len(result.events) == 2


def test_loan_maturity_accounts_for_final_balance_and_prepayment():
    # Catches: A prepayment or the remaining principal is dropped from the final loan payment.
    loan = Loan(outstanding=1000, rate=0, emi=100, remaining_tenure=2)
    first = advance_loan(loan, 1000, 2, 200)
    last = advance_loan(loan, first.balance, 1)
    assert first.payment == 300
    assert last.payment == 700
    assert last.balance == 0
