from datetime import date

import numpy as np
import pytest

from retirein.engine.accumulation import accumulate, annual_return, payroll_schedule
from retirein.engine.expenses import expense_schedule
from retirein.engine.montecarlo import simulate
from retirein.engine.rules_loader import load_rules
from retirein.engine.scenarios import run_plan
from retirein.engine.schemas import (
    NPS,
    AgePoint,
    Asset,
    Employment,
    Expense,
    Goal,
    Gratuity,
    Insurance,
    JobChange,
    Plan,
    Profile,
    Property,
    RateChange,
    SimulationSettings,
    Strategy,
)
from retirein.engine.solvers import sensitivity, solve_return, solve_spending
from retirein.tests.personas import evaluation_personas


@pytest.mark.parametrize("persona", list(evaluation_personas()))
def test_persona_integrated_end_to_end(persona):
    # Catches: A representative plan loses the retirement opening balance or its stochastic and deterministic horizons diverge.
    plan = evaluation_personas()[persona]
    rules = load_rules()
    result = run_plan(plan, rules)
    assert result.retirement.balances.size == plan.horizon_month - plan.retirement_month + 2
    assert result.retirement.balances.min() >= 0
    assert result.required_corpus > 0 and result.projected_corpus > 0
    assert result.snapshot.inputs["schema_version"] == "1"
    simulation = simulate(plan, rules, SimulationSettings(paths=12, seed=33), np.random.default_rng(33))
    assert 0 <= simulation.success_probability <= 1
    assert simulation.percentile_paths[50].shape == result.retirement.balances.shape


def test_employment_schedule_job_change_contract_end_and_goal_cost():
    # Catches: A job change fails to replace payroll, salary continues after the contract ends, or a dated goal is skipped.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=50, retirement_age=51, planning_horizon_age=51),
        employment=Employment(
            gross_annual_salary=1_200_000, basic_pay=40_000, da=10_000, contract_status="contract",
            salary_growth_schedule=[RateChange(date=date(2027, 1, 1), rate=0.06)],
            job_changes=[JobChange(
                date=date(2027, 3, 1), gross_annual_salary=2_400_000, basic_pay=80_000,
                da=20_000, employment_type="government", employment_end_date=date(2027, 5, 12),
            )],
        ),
        expenses=[Expense(amount_today=5_000, inflation_rate=0)],
        goals=[Goal(name="Education", amount_today=10_000, target_year=2027, inflation_rate=0, flexible=True)],
        assets=[Asset(id="reserve", kind="cash", current_balance=90_000, expected_return=0)],
    )
    payroll = payroll_schedule(plan, plan.retirement_month)
    assert payroll.salary[3] == 200_000
    assert payroll.basic_da[3] == 100_000
    assert payroll.salary[6] == 0
    assert payroll.employment_type[3] == "government"
    result = accumulate(plan, load_rules())
    assert result.events[0].requested == 10_000
    assert not np.any(result.pre_retirement_shortfalls)


def test_spending_smile_insurance_and_nonflexible_goal():
    # Catches: The spending curve drops essential insurance or a nonflexible goal from the expense schedule.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        spending_shape="retirement_smile",
        spending_curve=[AgePoint(age=60, value=1.1), AgePoint(age=61, value=0.9)],
        expenses=[Expense(category="education", amount_today=1_000, inflation_rate=0)],
        goals=[Goal(name="Care", amount_today=200, target_age=60, inflation_rate=0)],
        insurance=Insurance(health_monthly_premium=100, health_premium_inflation=0,
                            term_monthly_premium=50, term_end_age=60.5),
    )
    flows = expense_schedule(plan)
    assert flows.essential[0] == pytest.approx(1450)
    assert flows.total[-1] == pytest.approx(1000)


@pytest.mark.parametrize(("last_wage", "gratuity"), [(100_000, 11 * 100_000 * 15 / 26),
                                                     (500_000, 2_000_000)])
def test_gratuity_formula_rental_sale_and_schemes_without_ruling(last_wage, gratuity):
    # Catches: Rent continues after sale, or ordinary gratuity ignores service rounding or the Code §53(3) cap.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        assets=[
            Asset(id="gratuity", kind="gratuity", gratuity=Gratuity(
                service_years=10.6, last_basic_da=last_wage, tax_exempt_amount=1_000_000,
            )),
            Asset(id="rental", kind="real_estate", current_balance=2_000_000,
                  expected_return=0, acquisition_date=date(2019, 1, 1),
                  property=Property(monthly_rent=10_000, monthly_maintenance=1000, sale_age=60.5,
                                    sale_cost_rate=0.02), cost_basis=1_200_000),
            Asset(id="nps", kind="nps", nps=NPS(auto_choice="unavailable")),
        ],
    )
    rules = load_rules()
    result = run_plan(plan, rules).retirement
    assert result.income_components["rent"][0] == 9000
    assert result.income_components["rent"][6] == 0
    transfers = {item.name: item.gross for item in result.audit if item.kind == "transfer"}
    assert transfers["gratuity"] == pytest.approx(gratuity)
    assert transfers["rental"] == 1_960_000
    notice: set[str] = set()
    annual_return(plan, plan.assets[-1], 0, rules, warnings=notice)
    assert any("lifecycle allocation" in row for row in notice)


def test_solver_boundaries_and_tornado():
    # Catches: A feasible spending or return solve fails, or sensitivity reverses the direction of a cost or horizon change.
    plan = Plan(
        start_date=date(2026, 12, 1),
        profile=Profile(current_age=60, retirement_age=60, planning_horizon_age=61),
        expenses=[Expense(amount_today=2000, step_changes=[AgePoint(age=60.5, value=4000)])],
        assets=[Asset(current_balance=50_000)],
        strategy=Strategy(kind="guardrails"),
    )
    rules = load_rules()
    assert solve_spending(plan, rules, bounds=(0, 20)).solved
    assert solve_return(plan, rules, bounds=(-0.5, 0.5)).solved
    result = sensitivity(plan, rules)
    assert result.changes["monthly_expenses"][0] > result.changes["monthly_expenses"][1]
    assert result.changes["planning_horizon_age"][0] > result.changes["planning_horizon_age"][1]
