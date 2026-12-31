"""Expense schedules and present value on the shared monthly grid."""

from dataclasses import dataclass
from datetime import date

import numpy as np
from numpy.typing import NDArray

from .rules_loader import FINANCIAL_YEAR_END_MONTH, FINANCIAL_YEAR_START_MONTH
from .schemas import Plan


@dataclass(frozen=True)
class ExpenseSchedule:
    total: NDArray[np.float64]
    essential: NDArray[np.float64]
    deflator: NDArray[np.float64]
    goals: NDArray[np.float64]


def monthly_rate(rate: float) -> float:
    if rate <= -1.0:
        raise ValueError("An annual rate must be greater than -100%.")
    return float(np.expm1(np.log1p(rate) / 12.0))


def financial_year(month: date) -> int:
    return month.year - int(month.month < FINANCIAL_YEAR_START_MONTH)


def _financial_year_end_month(year: int) -> date:
    end_year = year + int(FINANCIAL_YEAR_END_MONTH < FINANCIAL_YEAR_START_MONTH)
    return date(end_year, FINANCIAL_YEAR_END_MONTH, 1)


def inflation_factors(plan: Plan, annual_rate: float) -> NDArray[np.float64]:
    months = np.arange(plan.horizon_month + 1)
    if plan.inflation_mode == "annual":
        first_step = (plan.annual_inflation_step_month - plan.start_date.month) % 12 or 12
        periods = np.asarray(np.maximum(0, (months - first_step + 12) // 12), dtype=np.float64)
    else:
        periods = months / 12.0
    return np.asarray(np.exp(np.log1p(annual_rate) * periods), dtype=np.float64)


def expense_schedule(plan: Plan) -> ExpenseSchedule:
    periods = np.arange(plan.horizon_month + 1)
    ages = plan.current_age + periods / 12.0
    total = np.zeros(periods.size, dtype=np.float64)
    essential = np.zeros_like(total)
    goals = np.zeros_like(total)
    deflator = inflation_factors(plan, plan.macro.general_inflation)
    shape = np.ones_like(total)
    if plan.spending_shape != "constant_real" and plan.spending_curve:
        shape = np.where(
            periods >= plan.retirement_month,
            np.interp(ages, [point.age for point in plan.spending_curve],
                      [point.value for point in plan.spending_curve]),
            1.0,
        )
    for expense in plan.expenses:
        annual_rate = expense.inflation_rate
        if annual_rate is None:
            annual_rate = {
                "healthcare": plan.macro.healthcare_inflation,
                "education": plan.macro.education_inflation,
            }.get(expense.category, plan.macro.general_inflation)
        amounts = np.full(periods.size, expense.amount_today, dtype=np.float64)
        for step in sorted(expense.step_changes, key=lambda change: change.age):
            amounts[periods >= plan.month_at_age(step.age)] = step.value
        start = 0 if expense.start_age is None else plan.month_at_age(expense.start_age)
        end = periods.size if expense.end_age is None else plan.month_at_age(expense.end_age)
        values = np.where((periods >= start) & (periods < end), amounts, 0.0)
        values *= inflation_factors(plan, annual_rate) * shape
        total += values
        if expense.essential:
            essential += values
    insurance = plan.insurance
    health_rate = insurance.health_premium_inflation
    if health_rate is None:
        health_rate = plan.macro.healthcare_inflation
    premiums = insurance.health_monthly_premium * inflation_factors(plan, health_rate)
    if insurance.term_end_age is None:
        premiums += insurance.term_monthly_premium
    else:
        premiums += np.where(ages < insurance.term_end_age, insurance.term_monthly_premium, 0.0)
    total += premiums
    essential += premiums
    spouse = plan.profile.spouse
    if spouse is not None:
        primary_death = plan.profile.death_age
        spouse_death = spouse.death_age
        primary_alive = np.ones(periods.size, dtype=bool) if primary_death is None else ages < primary_death
        spouse_alive = np.ones(periods.size, dtype=bool)
        if spouse_death is not None:
            spouse_alive = spouse.age + periods / 12.0 < spouse_death
        survivor_factor = np.where(primary_alive ^ spouse_alive, spouse.survivor_expense_ratio,
                                   np.where(primary_alive & spouse_alive, 1.0, 0.0))
        total *= survivor_factor
        essential *= survivor_factor
    elif plan.profile.death_age is not None:
        alive = ages < plan.profile.death_age
        total *= alive
        essential *= alive
    for goal in plan.goals:
        if goal.target_age is not None:
            month = plan.month_at_age(goal.target_age)
        elif goal.target_year is not None:
            january = date(goal.target_year, 1, 1)
            month = plan.month_at_date(january)
            if goal.target_year == plan.start_date.year:
                month = max(0, month)
        else:
            continue
        if 0 <= month < periods.size:
            rate = plan.macro.general_inflation if goal.inflation_rate is None else goal.inflation_rate
            value = goal.amount_today * inflation_factors(plan, rate)[month]
            goals[month] += value
            if not goal.flexible:
                essential[month] += value
    total += goals
    return ExpenseSchedule(total, essential, deflator, goals)


def required_corpus(need: NDArray[np.float64], annual_return: float) -> float:
    """Present value of beginning-of-month nominal cash needs."""
    growth = 1 + monthly_rate(annual_return)
    discount = np.power(growth, -np.arange(need.size, dtype=np.float64))
    return float(np.dot(need, discount))


def annuity_due(monthly_need: float, monthly_discount: float, months: int) -> float:
    if monthly_discount == 0:
        return monthly_need * months
    factor = -np.expm1(-months * np.log1p(monthly_discount)) / monthly_discount
    return float(monthly_need * factor * (1 + monthly_discount))
