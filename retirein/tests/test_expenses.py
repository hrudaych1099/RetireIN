from datetime import date

import numpy as np
import pytest

from retirein.engine.expenses import (
    annuity_due,
    expense_schedule,
    financial_year,
    monthly_rate,
    required_corpus,
)
from retirein.engine.schemas import AgePoint, Expense, Plan, Profile, Spouse


def test_expense_golden_and_real():
    plan = Plan(
        start_date=date(2026, 12, 1),
        expenses=[Expense(amount_today=50_000, inflation_rate=0.06)],
    )
    result = expense_schedule(plan)
    assert result.total[300] == pytest.approx(214_594, abs=1)
    np.testing.assert_allclose(result.total / result.deflator, 50_000, rtol=1e-12)


def test_annual_inflation_steps_and_active_window():
    # Catches: Annual inflation or a scheduled expense change starts in the wrong month.
    plan = Plan(
        start_date=date(2026, 12, 1),
        inflation_mode="annual",
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=62),
        expenses=[Expense(
            amount_today=1_000,
            inflation_rate=0.12,
            end_age=61,
            step_changes=[AgePoint(age=60.5, value=500)],
        )],
    )
    result = expense_schedule(plan)
    assert result.total[3] == 1_000
    assert result.total[4] == pytest.approx(1_120)
    assert result.total[6] == pytest.approx(560)
    assert result.total[12] == 0


def test_survivor_expenses():
    # Catches: An expense schedule ignores the survivor reduction or continues after both deaths.
    plan = Plan(
        profile=Profile(
            current_age=60,
            death_age=61,
            spouse=Spouse(age=60, retirement_age=60, death_age=62),
        ),
        expenses=[Expense(amount_today=50_000, inflation_rate=0)],
    )
    result = expense_schedule(plan)
    assert result.total[11] == 50_000
    assert result.total[12] == 35_000
    assert result.total[24] == 0


@pytest.mark.parametrize("real_rate", [-0.05, 0, 0.038])
def test_annuity_due_matches_cash_flow_discounting(real_rate):
    inflation = 0.06
    annual_return = (1 + real_rate) * (1 + inflation) - 1
    months = np.arange(481)
    payment = 41_000
    nominal = payment * (1 + inflation) ** (months / 12)
    assert required_corpus(nominal, annual_return) == pytest.approx(
        annuity_due(payment, monthly_rate(real_rate), len(months)), rel=1e-12,
    )


def test_financial_year_and_rate_bound():
    # Catches: Tax brackets switch in March instead of April, or invalid annual returns reach the growth formula.
    assert financial_year(date(2028, 3, 31)) == 2027
    assert financial_year(date(2028, 4, 1)) == 2028
    assert (1 + monthly_rate(0.18)) ** 12 == pytest.approx(1.18)
    with pytest.raises(ValueError, match="greater than"):
        monthly_rate(-1)
