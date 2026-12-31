"""Monthly accumulation, payroll, scheme accrual and pre-retirement cash needs."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from math import floor, isclose
from typing import TYPE_CHECKING, cast

import numpy as np
from numpy.typing import NDArray

from .emergency import (
    AccountState,
    BorrowingFacility,
    WithdrawalContext,
    WithdrawalResult,
    borrowing_facilities,
    emergency_amount,
    event_months,
    insurance_offset,
    withdraw,
)
from .expenses import (
    _financial_year_end_month,
    expense_schedule,
    financial_year,
    monthly_rate,
)
from .rules_loader import FINANCIAL_YEAR_END_MONTH, FINANCIAL_YEAR_START_MONTH
from .schemas import (
    ASSET_CLASSES,
    EPS,
    Asset,
    AssetClass,
    Emergency,
    Income,
    Loan,
    Owner,
    Plan,
)
from .tax import (
    TaxIncome,
    compute_tax,
    credits_taxable_interest,
    post_incremental_tax,
    property_sale,
    retirement_receipt,
    sale_tax_item,
    with_capital_loss_history,
)

if TYPE_CHECKING:
    from .rules_loader import RuleBook

Array = NDArray[np.float64]

_ASSET_CLASSES: dict[str, AssetClass] = {
    "cash": "cash",
    "emergency_fund": "cash",
    "equity": "equity",
    "mutual_fund": "equity",
    "nps": "equity",
    "gold": "gold",
    "real_estate": "real_estate",
    "other": "cash",
}
_NON_PORTFOLIO = {"eps", "gratuity", "annuity"}
_GAIN_CATEGORIES = {"equity", "debt", "other_gains"}


@dataclass(frozen=True)
class AccumulationEmergency:
    month: int
    name: str
    requested: float
    insurance_offset: float
    result: WithdrawalResult


@dataclass(frozen=True)
class AccumulationResult:
    accounts: list[AccountState]
    balances: dict[str, Array]
    contributions: dict[str, Array]
    deflator: Array
    warnings: tuple[str, ...]
    projected_corpus: float
    growth: dict[str, Array] = field(default_factory=dict)
    distributions: dict[str, Array] = field(default_factory=dict)
    salary: Array = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    spouse_salary: Array = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    pre_retirement_shortfalls: Array = field(default_factory=lambda: np.zeros(0, dtype=np.float64))
    events: tuple[AccumulationEmergency, ...] = ()
    loans: tuple[Loan, ...] = ()
    eps_pensions: tuple[Income, ...] = ()
    epf_taxable_interest_by_fy: dict[tuple[Owner, int], float] = field(default_factory=dict)
    rental_income_by_fy: dict[tuple[Owner, int], float] = field(default_factory=dict)
    tax_income_by_fy: dict[tuple[Owner, int], TaxIncome] = field(default_factory=dict)
    tax_paid_by_fy: dict[tuple[Owner, int], float] = field(default_factory=dict)
    borrowing_facilities: tuple[BorrowingFacility, ...] = ()

    @property
    def real_balances(self) -> dict[str, Array]:
        return {key: values / self.deflator for key, values in self.balances.items()}


@dataclass(frozen=True)
class PayrollSchedule:
    salary: Array
    basic_da: Array
    spouse_salary: Array
    primary_active: NDArray[np.bool_]
    spouse_active: NDArray[np.bool_]
    employment_type: tuple[str, ...]


@dataclass
class _Accrual:
    interest: float = 0
    taxable_balance: float = 0
    taxable_interest: float = 0
    deposited_fy: float = 0
    ppf_maturity_fy: int | None = None
    opening_fy: int | None = None


@dataclass
class _Ledger:
    balances: dict[str, Array]
    contributions: dict[str, Array]
    growth: dict[str, Array]
    distributions: dict[str, Array]

    @classmethod
    def make(cls, assets: list[Asset], months: int) -> _Ledger:
        def columns(size: int) -> dict[str, Array]:
            return {asset.id: np.zeros(size, dtype=np.float64) for asset in assets}

        return cls(columns(months + 1), columns(months), columns(months), columns(months))


def _number(
    rules: RuleBook, key: str, on: date, warnings: set[str] | None = None,
) -> float | None:
    value: object = rules.get(key, on)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if warnings is not None:
        warnings.add(f"NEEDS VERIFICATION: {key} has no applicable verified value for some plan months.")
    return None


def _owner_age(plan: Plan, asset: Asset, month: int) -> float:
    if asset.owner == "spouse" and plan.profile.spouse is not None:
        return plan.profile.spouse.age + month / 12
    return plan.age_at_month(month)


def _projected_scheme_rate(
    rules: RuleBook, key: str, on: date, warnings: set[str] | None,
) -> float:
    known = _number(rules, key, on)
    if known is not None:
        return known
    previous = max(
        (entry for entry in rules.entries if entry.key == key and entry.status == "VERIFIED"
         and entry.effective_from <= on and isinstance(entry.value, (int, float))),
        key=lambda entry: entry.effective_from, default=None,
    )
    if warnings is not None:
        if previous is None:
            warnings.add(f"NEEDS VERIFICATION: {key}. Projection uses 0% until an override is supplied.")
        else:
            warnings.add(
                f"NEEDS VERIFICATION: future {key}. Projection uses the last verified rate "
                f"from {previous.effective_from.isoformat()} as an assumption."
            )
    return 0.0 if previous is None else float(previous.value)


def asset_class(asset: Asset) -> AssetClass:
    if asset.asset_class is not None:
        return asset.asset_class
    if asset.kind == "mutual_fund" and asset.subtype in {"debt", "liquid"}:
        return "debt"
    return _ASSET_CLASSES.get(asset.kind, "debt")


def _macro_return(plan: Plan, category: AssetClass) -> float:
    macro = plan.macro
    return {
        "equity": macro.equity_return, "debt": macro.debt_return, "gold": macro.gold_return,
        "real_estate": macro.real_estate_return, "cash": macro.cash_return,
    }[category]


def annual_return(
    plan: Plan,
    asset: Asset,
    month: int,
    rules: RuleBook,
    override: Array | None = None,
    warnings: set[str] | None = None,
) -> float:
    """Effective annual return for this month before scheme-specific interest accrual."""
    if asset.kind in _NON_PORTFOLIO:
        return 0.0
    when = plan.date_at_month(month)
    if asset.kind in {"epf", "ppf"}:
        details = asset.epf if asset.kind == "epf" else asset.ppf
        rate = details.interest_rate if details is not None else None
        if rate is None:
            rate = asset.expected_return
        return _projected_scheme_rate(rules, f"{asset.kind}.interest_rate", when, warnings) if (
            rate is None
        ) else rate
    if asset.kind in {"scss", "nsc", "kvp"}:
        if asset.expected_return is not None:
            return asset.expected_return
        return _projected_scheme_rate(
            rules, f"{asset.kind}.interest_rate", asset.acquisition_date or plan.start_date, warnings,
        )

    def rate_for(category: AssetClass) -> float:
        if override is None:
            return _macro_return(plan, category)
        if override.ndim == 1:
            return float(override[month])
        return float(override[month, ASSET_CLASSES.index(category)])

    category = asset_class(asset)
    age = _owner_age(plan, asset, month)
    if override is None and asset.expected_return is not None:
        return asset.expected_return
    nps = asset.nps
    if nps is not None and nps.auto_choice is not None:
        table: object = rules.get(f"nps.lifecycle.{nps.auto_choice.lower()}", when)
        if isinstance(table, dict) and table:
            schedule = sorted((float(str(key)), float(value)) for key, value in table.items())
            ages, equity_shares = zip(*schedule, strict=True)
            equity_share = float(np.interp(age, ages, equity_shares))
            return equity_share * rate_for("equity") + (1 - equity_share) * rate_for("debt")
        if warnings is not None:
            warnings.add(f"NEEDS VERIFICATION: lifecycle allocation {nps.auto_choice!r}.")
    if nps is not None and nps.equity_share is not None:
        return nps.equity_share * rate_for("equity") + (1 - nps.equity_share) * rate_for("debt")
    if category == "equity" and asset.kind in {"equity", "mutual_fund"} and plan.glide_path:
        if plan.strategy.rebalance == "annual":
            age = _owner_age(plan, asset, month - month % 12)
        weight = float(np.interp(
            age, [point.age for point in plan.glide_path], [point.equity_share for point in plan.glide_path],
        ))
        return weight * rate_for("equity") + (1 - weight) * rate_for("debt")
    return rate_for(category)


def future_value(
    opening: float,
    monthly_contribution: float,
    monthly_return: float,
    months: int,
    *,
    monthly_contribution_growth: float = 0,
    timing: str = "end",
) -> float:
    """Closed-form ordinary or growing annuity, including the equal-rates limit."""
    if months < 0 or min(monthly_return, monthly_contribution_growth) <= -1:
        raise ValueError("Months must be nonnegative and rates must exceed -100%.")
    if timing not in {"start", "end"}:
        raise ValueError("Contribution timing must be start or end.")
    if months == 0:
        return opening
    stock_rate = float(np.log1p(monthly_return))
    saving_rate = float(np.log1p(monthly_contribution_growth))
    difference = stock_rate - saving_rate
    opening_factor = float(np.exp(months * stock_rate))
    if isclose(difference, 0, abs_tol=1e-14):
        contribution_factor = months * float(np.exp((months - 1) * stock_rate))
    else:
        contribution_factor = float(
            np.exp((months - 1) * saving_rate)
            * np.expm1(months * difference) / np.expm1(difference)
        )
    return float(opening * opening_factor + monthly_contribution * contribution_factor * (
        1 + monthly_return if timing == "start" else 1
    ))


def rental_income(asset: Asset, month: int) -> float:
    details = asset.property
    if details is None:
        return 0
    return float(
        rental_annual_value(asset, month) - details.monthly_maintenance
    )


def rental_annual_value(asset: Asset, month: int) -> float:
    """Monthly share of modeled rent less municipal tax, before section 22 deductions."""
    details = asset.property
    if details is None:
        return 0.0
    return float(
        details.monthly_rent * (1 + details.rent_growth) ** (month / 12) * (1 - details.vacancy)
        - details.annual_property_tax / 12
    )


def maturity_month(plan: Plan, asset: Asset) -> int | None:
    if asset.maturity is not None:
        if asset.maturity.date is not None:
            return plan.month_at_date(asset.maturity.date)
        if asset.maturity.age is not None:
            return round((asset.maturity.age - _owner_age(plan, asset, 0)) * 12)
    if asset.property is not None and asset.property.sale_age is not None:
        return round((asset.property.sale_age - _owner_age(plan, asset, 0)) * 12)
    return None


def _event_months(plan: Plan, limit: int) -> dict[int, list[int]]:
    events: dict[int, list[int]] = {}
    for index, event in enumerate(plan.emergencies):
        for month in event_months(plan, event):
            if month < limit:
                events.setdefault(month, []).append(index)
    return events


def payroll_schedule(plan: Plan, months: int, job_loss: NDArray[np.bool_] | None = None) -> PayrollSchedule:
    employment = plan.employment
    salary = employment.gross_annual_salary / 12
    basic = employment.basic_pay
    da = employment.da
    rate = employment.salary_growth
    contract_end = employment.employment_end_date
    employment_type: str = employment.employment_type
    rate_changes = sorted(employment.salary_growth_schedule, key=lambda change: change.date)
    changes = sorted(employment.job_changes, key=lambda change: change.date)
    salary_values = np.zeros(months, dtype=np.float64)
    wage_values = np.zeros(months, dtype=np.float64)
    primary_active = np.zeros(months, dtype=np.bool_)
    spouse_values = np.zeros(months, dtype=np.float64)
    spouse_active = np.zeros(months, dtype=np.bool_)
    types = []
    rate_index = 0
    change_index = 0
    spouse = plan.profile.spouse
    for month in range(months):
        when = plan.date_at_month(month)
        while rate_index < len(rate_changes) and plan.month_at_date(rate_changes[rate_index].date) <= month:
            rate = rate_changes[rate_index].rate
            rate_index += 1
        while change_index < len(changes) and plan.month_at_date(changes[change_index].date) <= month:
            change = changes[change_index]
            if change.gross_annual_salary is not None:
                salary = change.gross_annual_salary / 12
            if change.basic_pay is not None:
                basic = change.basic_pay
            if change.da is not None:
                da = change.da
            if change.employment_type is not None:
                employment_type = change.employment_type
            contract_end = change.employment_end_date
            change_index += 1
        active = month < plan.retirement_month and (
            contract_end is None or when <= contract_end
        ) and (job_loss is None or not job_loss[month])
        primary_active[month] = active
        salary_values[month] = salary if active else 0
        wage_values[month] = basic + da if active else 0
        types.append(employment_type)
        if spouse is not None and month < round((spouse.retirement_age - spouse.age) * 12):
            spouse_active[month] = True
            spouse_values[month] = spouse.income / 12
        factor = 1 + monthly_rate(rate)
        salary *= factor
        basic *= factor
        da *= factor
    return PayrollSchedule(
        salary_values, wage_values, spouse_values, primary_active, spouse_active, tuple(types),
    )


@dataclass(frozen=True)
class LoanMonth:
    balance: float
    payment: float
    months_left: int


def advance_loan(loan: Loan, balance: float, months_left: int, prepayment: float = 0) -> LoanMonth:
    """Accrued interest, optional principal prepayment and end-of-month EMI."""
    prepaid = min(balance, prepayment)
    due = (balance - prepaid) * (1 + monthly_rate(loan.rate))
    payment = due if months_left <= 1 else min(due, loan.emi)
    return LoanMonth(due - payment, prepaid + payment, max(0, months_left - 1))


def loan_prepayment(plan: Plan, loan: Loan, month: int) -> float:
    if loan.prepayment_age is not None and plan.month_at_age(loan.prepayment_age) == month:
        return loan.prepayment_amount
    return 0.0


def health_claim(plan: Plan, amount: float, used_this_fy: float = 0) -> float:
    protection = plan.insurance
    benefit = max(0, amount - protection.health_deductible) * (1 - protection.health_copay)
    if protection.health_sub_limit is not None:
        benefit = min(benefit, protection.health_sub_limit)
    return min(benefit, max(0, protection.health_sum_insured - used_this_fy))


def gratuity_amount(
    plan: Plan, asset: Asset, rules: RuleBook, month: int,
    warnings: set[str] | None = None, payroll: PayrollSchedule | None = None,
) -> float:
    details = asset.gratuity
    if details is None or details.expected_amount is not None:
        return asset.current_balance if details is None else details.expected_amount or 0
    when = plan.date_at_month(month)
    days = _number(rules, "gratuity.days", when, warnings)
    divisor = _number(rules, "gratuity.month_divisor", when, warnings)
    round_fraction = _number(rules, "gratuity.round_fraction_years", when, warnings)
    minimum = _number(rules, "gratuity.minimum_service", when, warnings)
    cap = _number(rules, "gratuity.statutory_payment_cap", when, warnings)
    if days is None or not divisor or round_fraction is None or minimum is None or cap is None:
        return 0
    service = details.service_years
    wage = details.last_basic_da
    if wage is None and asset.owner == "primary":
        schedule = payroll if payroll is not None else payroll_schedule(plan, month)
        wages = schedule.basic_da[:month]
        earning_months = np.flatnonzero(wages)
        wage = float(wages[earning_months[-1]]) if earning_months.size else None
    if service is None or wage is None:
        if warnings is not None:
            warnings.add(f"{asset.id}: provide the final basic plus DA and qualifying service for gratuity.")
        return 0
    if details.government_service_exempt or (asset.owner == "primary" and (
        plan.employment.contract_status != "permanent" or plan.employment.employment_type != "private"
    )):
        if warnings is not None:
            warnings.add(f"NEEDS VERIFICATION: {asset.id} enter the employer-confirmed gratuity for this employment type.")
        return 0
    years = floor(service)
    rounded_up = service - years > round_fraction and not isclose(
        service - years, round_fraction, rel_tol=0.0, abs_tol=1e-10,
    )
    return min(cap, days / divisor * wage * (years + int(rounded_up))) if service >= minimum else 0


def gratuity_month(plan: Plan, asset: Asset) -> int:
    age = asset.gratuity.receipt_age if asset.gratuity is not None else None
    if age is not None:
        return round((age - _owner_age(plan, asset, 0)) * 12)
    if asset.owner == "spouse" and plan.profile.spouse is not None:
        return round((plan.profile.spouse.retirement_age - plan.profile.spouse.age) * 12)
    return plan.retirement_month


def eps_pension(
    plan: Plan, asset: Asset, rules: RuleBook, payroll: PayrollSchedule,
    contributing_months: int = 0, warnings: set[str] | None = None,
) -> Income | None:
    details = asset.eps
    if details is None:
        return None
    when = plan.date_at_month(plan.retirement_month)
    normal_age = _number(rules, "eps.pension_age", when, warnings)
    start_age = details.pension_start_age if details.pension_start_age is not None else normal_age
    if start_age is None:
        return None
    primary_timeline_age = start_age + plan.current_age - _owner_age(plan, asset, 0)
    manual = details.manual_monthly_pension
    if manual is not None:
        return Income(
            name=asset.name or "EPS pension", kind="eps", owner=asset.owner, monthly_amount=manual,
            start_age=max(0, primary_timeline_age), tax_category="pension",
        )
    if normal_age is None:
        return None
    minimum = _number(rules, "eps.min_service_years", when, warnings)
    round_fraction = _number(rules, "eps.eligible_service_round_up_fraction", when, warnings)
    ceiling = _number(rules, "eps.wage_ceiling", when, warnings)
    divisor = _number(rules, "eps.divisor", when, warnings)
    minimum_pension = _number(rules, "eps.minimum_pension", when, warnings)
    early_age = _number(rules, "eps.early_age", when, warnings)
    if (minimum is None or round_fraction is None or ceiling is None or not divisor
            or minimum_pension is None or early_age is None):
        return None
    service = details.service_years + contributing_months / 12
    eligible_years = floor(service) + int(service - floor(service) >= round_fraction)
    if eligible_years < minimum or start_age < early_age:
        return None
    pensionable_salary = details.pensionable_salary
    if pensionable_salary is None and asset.owner == "primary":
        wages = payroll.basic_da[payroll.basic_da > 0]
        average_months = _number(rules, "eps.salary_average_months", when)
        if average_months and wages.size:
            pensionable_salary = float(np.mean(np.minimum(wages[-int(average_months):], ceiling)))
    if pensionable_salary is None:
        if warnings is not None:
            warnings.add(f"{asset.id}: enter pensionable salary to project the EPS pension.")
        return None
    pension = max(minimum_pension, min(pensionable_salary, ceiling) * service / divisor)
    if start_age < normal_age:
        reduction = _number(rules, "eps.early_reduction", when, warnings)
        if reduction is None:
            return None
        pension *= max(0, 1 - reduction * (normal_age - start_age))
    elif start_age > normal_age:
        increase = _number(rules, "eps.deferred_increase", when, warnings)
        max_deferred = _number(rules, "eps.deferred_max_age", when, warnings)
        if increase is None or max_deferred is None or start_age > max_deferred:
            return None
        pension *= 1 + increase * floor(start_age - normal_age)
    return Income(
        name=asset.name or "EPS pension", kind="eps", owner=asset.owner, monthly_amount=pension,
        start_age=max(0, primary_timeline_age), tax_category="pension",
    )


def _payroll_epf(
    plan: Plan, asset: Asset, payroll: PayrollSchedule, month: int, rules: RuleBook,
    warnings: set[str],
) -> tuple[float, float, float]:
    if asset.owner != "primary" or payroll.employment_type[month] == "self_employed":
        return 0, 0, 0
    amount = float(payroll.basic_da[month])
    if not payroll.primary_active[month]:
        return 0, 0, 0
    when = plan.date_at_month(month)
    details = asset.epf
    employee_rate = details.employee_rate if details is not None else None
    employer_rate = details.employer_rate if details is not None else None
    eps_applies = details is None or details.eps_applies
    if employee_rate is None:
        employee_rate = _number(rules, "epf.employee_rate", when, warnings) if amount else 0
    if employer_rate is None:
        employer_rate = _number(rules, "epf.employer_rate", when, warnings) if amount else 0
    ceiling = _number(rules, "epf.wage_ceiling", when, warnings) if amount else 0
    if employee_rate is None or employer_rate is None or ceiling is None:
        return 0, 0, 0
    wage = amount if plan.employment.epf_full_wage else min(amount, ceiling)
    employee = wage * employee_rate + plan.employment.vpf
    employer = wage * employer_rate
    eps = 0.0
    if employer and eps_applies:
        pension_age = _number(rules, "eps.pension_age", when, warnings)
        eps_ceiling = _number(rules, "eps.wage_ceiling", when, warnings)
        diversion = _number(rules, "eps.diversion_rate", when, warnings)
        if pension_age is None or eps_ceiling is None or diversion is None:
            return employee, 0, 0
        if plan.age_at_month(month) < pension_age:
            eps = min(employer, min(amount, eps_ceiling) * diversion)
    return employee, employer - eps, eps


def _planned_contribution(plan: Plan, asset: Asset, month: int) -> float:
    when = plan.date_at_month(month)
    if asset.contribution_frequency == "annual" and when.month != (
        asset.contribution_month or plan.start_date.month
    ):
        return 0
    exponent = month // 12 if plan.contribution_growth_mode == "annual" else month / 12
    return asset.contribution * (1 + asset.contribution_growth) ** exponent


def _ppf_opening_fy(asset: Asset) -> int | None:
    if asset.ppf is None:
        return None
    if asset.ppf.opening_date is not None:
        return financial_year(asset.ppf.opening_date)
    return asset.ppf.opening_year


def _ppf_contribution(
    plan: Plan, asset: Asset, accrual: _Accrual, amount: float, when: date, rules: RuleBook,
    owner_paid: float, warnings: set[str],
) -> float:
    details = asset.ppf
    if details is not None and details.annual_deposit is not None:
        contribution_month = asset.contribution_month or FINANCIAL_YEAR_START_MONTH
        amount = details.annual_deposit if when.month == contribution_month else 0
    if not amount:
        return 0
    if accrual.opening_fy is None or accrual.ppf_maturity_fy is None:
        warnings.add(f"{asset.id}: PPF opening date is needed to allow any new deposits.")
        return 0
    if financial_year(when) < accrual.opening_fy or (
        details is not None and details.opening_date is not None and
        when < details.opening_date.replace(day=1)
    ):
        return 0
    if financial_year(when) > accrual.ppf_maturity_fy:
        if (
            details is None or not details.extend_with_contributions or not details.extension_blocks
            or plan.profile.resident_status == "nri"
        ):
            return 0
        block = _number(rules, "ppf.extension_years", when, warnings)
        if block is None or financial_year(when) > accrual.ppf_maturity_fy + block * details.extension_blocks:
            return 0
    cap = _number(rules, "ppf.annual_cap", when, warnings)
    allowed = min(amount, max(0, cap - owner_paid)) if cap is not None else 0
    if allowed < amount:
        warnings.add(f"{asset.id}: PPF contribution limited by the financial-year cap.")
    return allowed


def _period_interest(
    plan: Plan, asset: Asset, accrual: _Accrual, month: int, opening_after_start: float,
    closing_before_credit: float, contribution: float, annual: float, rules: RuleBook,
    warnings: set[str],
) -> float:
    """Interest earned on the prescribed monthly base, with annual scheme credit."""
    when = plan.date_at_month(month)
    if asset.kind == "epf":
        following_month = rules.get("epf.interest_first_month_after_contribution", when)
        if following_month is not True:
            warnings.add("NEEDS VERIFICATION: EPF monthly running-balance accrual timing.")
            return 0
        # A statutory 1/12-year accrual period on principal. The interest stays off
        # balance until the annual credit, so it does not earn interest each month.
        earned = min(opening_after_start, max(0, closing_before_credit - contribution)) * annual * (1 / 12)
    else:
        cutoff = _number(rules, "ppf.interest_cutoff_day", when, warnings)
        if cutoff is None:
            return 0
        deposit_day = asset.ppf.contribution_day if asset.ppf is not None else (
            1 if plan.contribution_timing == "start" else 31
        )
        by_cutoff = opening_after_start + (contribution if deposit_day <= cutoff else 0)
        minimum_balance = min(by_cutoff, closing_before_credit)
        earned = minimum_balance * annual * (1 / 12)
    accrual.interest += earned
    if when.month != FINANCIAL_YEAR_END_MONTH:
        return 0
    credit = accrual.interest
    accrual.interest = 0
    return credit


class _PreRetirementTax:
    def __init__(self, plan: Plan, rules: RuleBook, payroll: PayrollSchedule, warnings: set[str]):
        self.plan = plan
        self.rules = rules
        self.warnings = warnings
        self.income: dict[tuple[Owner, int], TaxIncome] = {}
        self.paid: dict[tuple[Owner, int], float] = {}
        for month, (salary, spouse_salary) in enumerate(zip(payroll.salary, payroll.spouse_salary, strict=True)):
            year = financial_year(plan.date_at_month(month))
            for owner, amount in (("primary", salary), ("spouse", spouse_salary)):
                if amount:
                    key = (cast(Owner, owner), year)
                    prior = self.income.get(key, TaxIncome())
                    self.income[key] = replace(prior, salary=prior.salary + float(amount))

    def _tax(self, asset: Asset, month: int, year: int, income: TaxIncome) -> float:
        inputs = self.plan.tax
        if asset.owner == "spouse":
            inputs = inputs.model_copy(update={
                "other_income": inputs.spouse_other_income, "deductions": inputs.spouse_deductions,
                "age_category": None,
            })
        fy_end_month = self.plan.month_at_date(_financial_year_end_month(year))
        age = _owner_age(self.plan, asset, fy_end_month)
        adjusted = with_capital_loss_history(income, self.income, asset.owner, year, inputs, self.rules)
        tax = compute_tax(
            adjusted, inputs, self.rules, year, age, self.plan.profile.resident_status == "resident",
            round_tax=False,
        )
        self.warnings.update(tax.warnings)
        return tax.total

    def evaluate(self, asset: Asset, month: int, update: TaxIncome, *, commit: bool = False) -> float:
        when = self.plan.date_at_month(month)
        year = financial_year(when)
        key = (asset.owner, year)
        base = self.income.get(key, TaxIncome())
        if update == base:
            return 0.0
        delta = self._tax(asset, month, year, update) - self._tax(asset, month, year, base)
        update, charge = post_incremental_tax(update, base, delta)
        if commit:
            self.income[key] = update
            self.paid[key] = self.paid.get(key, 0) + charge
        return charge

    def quote(
        self, asset: Asset, month: int, gain: float, proceeds: float, *,
        lot_fraction: float, commit: bool = False, maturity: bool = False,
    ) -> float:
        when = asset.maturity.date if maturity and asset.maturity is not None and asset.maturity.date else self.plan.date_at_month(month)
        year = financial_year(when)
        base = self.income.get((asset.owner, year), TaxIncome())
        field_name, amount = sale_tax_item(
            asset, gain, proceeds, when, self.rules, self.warnings,
            lot_fraction=lot_fraction, scheduled_maturity=maturity and asset.maturity is not None and asset.maturity.date is not None,
        )
        if field_name == "exempt_income":
            return 0.0
        return self.evaluate(asset, month, replace(base, **{field_name: getattr(base, field_name) + amount}), commit=commit)

    def income_line(self, asset: Asset, month: int, category: str, amount: float) -> float:
        year = financial_year(self.plan.date_at_month(month))
        base = self.income.get((asset.owner, year), TaxIncome())
        update = replace(base, **{category: getattr(base, category) + amount})
        return self.evaluate(asset, month, update, commit=True)


@dataclass(frozen=True)
class _MonthlyContribution:
    total: float
    own_amount: float
    epf_taxable: float
    eps: float


def _contribute(
    plan: Plan, asset: Asset, payroll: PayrollSchedule, month: int,
    rules: RuleBook, accrual: _Accrual, owner_ppf_paid: float, warnings: set[str],
    *, payroll_epf: bool = True,
) -> _MonthlyContribution:
    when = plan.date_at_month(month)
    active = payroll.primary_active[month] if asset.owner == "primary" else payroll.spouse_active[month]
    if not active or asset.kind in _NON_PORTFOLIO:
        return _MonthlyContribution(0, 0, 0, 0)
    amount = _planned_contribution(plan, asset, month)
    if asset.kind == "ppf":
        amount = _ppf_contribution(plan, asset, accrual, amount, when, rules, owner_ppf_paid, warnings)
        return _MonthlyContribution(amount, amount, 0, 0)
    if asset.kind == "scss" and amount:
        minimum = _number(rules, "scss.minimum_age", when, warnings)
        if minimum is None or _owner_age(plan, asset, month) < minimum:
            warnings.add(f"{asset.id}: SCSS deposits are limited to the standard eligible age.")
            amount = 0
    if asset.kind == "epf":
        employee, employer, eps = _payroll_epf(plan, asset, payroll, month, rules, warnings) if (
            payroll_epf
        ) else (0.0, 0.0, 0.0)
        own = amount + employee
        key = "epf.taxable_employee_threshold"
        if asset.epf is not None and asset.epf.employer_rate == 0:
            key = "epf.taxable_employee_threshold_no_employer"
        threshold = _number(rules, key, when, warnings) if own else None
        taxable = 0 if threshold is None else max(0, own - max(0, threshold - accrual.deposited_fy))
        accrual.deposited_fy += own
        return _MonthlyContribution(own + employer, own, taxable, eps)
    if asset.nps is not None:
        nps = asset.nps
        exponent = month // 12 if plan.contribution_growth_mode == "annual" else month / 12
        factor = (1 + asset.contribution_growth) ** exponent
        own = amount + nps.employee_contribution * factor
        return _MonthlyContribution(own + nps.employer_contribution * factor, own, 0, 0)
    return _MonthlyContribution(amount, amount, 0, 0)


def _reserve_asset(plan: Plan) -> Asset:
    identifiers = {asset.id for asset in plan.household_assets}
    identifier = "_cash_proceeds"
    while identifier in identifiers:
        identifier += "_"
    return Asset(
        id=identifier, name="Accumulation cash proceeds", kind="cash", tax_category="interest",
        asset_class="cash",
    )


def _initial_accrual(asset: Asset, rules: RuleBook, plan: Plan, warnings: set[str]) -> _Accrual:
    if asset.epf is not None:
        return _Accrual(
            taxable_balance=min(asset.current_balance, asset.epf.existing_taxable_balance),
            deposited_fy=asset.epf.employee_contribution_fy_to_date,
        )
    ppf = asset.ppf
    if ppf is None:
        return _Accrual()
    opening_fy = _ppf_opening_fy(asset)
    years = _number(rules, "ppf.maturity_years", plan.start_date, warnings)
    if ppf.opening_date is None and ppf.opening_year is not None:
        warnings.add(f"{asset.id}: PPF opening year interpreted as the opening financial year.")
    return _Accrual(
        deposited_fy=ppf.fy_deposits_to_date,
        opening_fy=opening_fy,
        ppf_maturity_fy=opening_fy + int(years) if opening_fy is not None and years is not None else None,
    )


def _initial_account(asset: Asset, accrual: _Accrual, plan: Plan, warnings: set[str]) -> AccountState:
    balance = 0.0 if asset.kind in _NON_PORTFOLIO else asset.current_balance
    if asset.property is not None and asset.property.self_occupied:
        balance = 0.0
    cost_basis = asset.cost_basis
    if asset.contribution and asset.tax_category in _GAIN_CATEGORIES:
        warnings.add(f"NEEDS VERIFICATION: {asset.id} uses pooled basis for future contributions. Enter separately dated lots for tax-sensitive disposals.")
    if cost_basis is None:
        cost_basis = balance
        if balance and (asset.tax_category in _GAIN_CATEGORIES or asset.capital_gains is not None or asset.kind == "real_estate"):
            warnings.add(f"NEEDS VERIFICATION: {asset.id} opening tax basis assumed equal to balance.")
    nps = asset.nps
    return AccountState(
        asset, balance, cost_basis,
        own_contributions=(nps.own_contributions or 0) if nps is not None else 0.0,
        prior_withdrawals=nps.previous_partial_withdrawals if nps is not None else 0,
        last_withdrawal_month=(
            plan.month_at_date(nps.last_partial_withdrawal_date)
            if nps is not None and nps.last_partial_withdrawal_date is not None else None
        ),
        nps_prior_partial_amount=nps.previous_partial_withdrawal_amount if nps is not None else None,
        nps_used_housing=nps.used_housing_withdrawal if nps is not None else None,
        taxable_balance=accrual.taxable_balance,
        ppf_balance_history=asset.ppf.balance_history.copy() if asset.ppf is not None else {},
    )


def _pay(
    accounts: list[AccountState], target: float, plan: Plan, rules: RuleBook, month: int,
    tax: _PreRetirementTax, facilities: tuple[BorrowingFacility, ...], event: Emergency | None,
) -> WithdrawalResult:
    by_id = {account.asset.id: account for account in accounts}

    def sale(asset: Asset, gross: float, gain: float, *, commit: bool) -> float:
        account = by_id[asset.id]
        fraction = account.remaining_opening_lot * gross / account.balance
        return tax.quote(asset, month, gain, gross, lot_fraction=fraction, commit=commit)

    def commit_sale(asset: Asset, gross: float, gain: float) -> None:
        sale(asset, gross, gain, commit=True)

    return withdraw(accounts, target, WithdrawalContext(
        plan, rules, month, event=event, borrowing_facilities=facilities,
        tax_quote=lambda asset, gross, gain: sale(asset, gross, gain, commit=False),
        tax_commit=commit_sale,
    ))


def _settle(
    plan: Plan, account: AccountState, reserve: AccountState, month: int, rules: RuleBook,
    tax: _PreRetirementTax, payroll: PayrollSchedule, warnings: set[str], ledger: _Ledger,
) -> None:
    asset = account.asset
    if account.settled:
        return
    if asset.kind == "nps" and (asset.nps is None or asset.nps.tier == 1):
        if maturity_month(plan, asset) == month:
            warnings.add(f"{asset.id}: generic maturity is ignored for Tier I NPS. Check the exit settings.")
        return
    if asset.kind == "gratuity" and gratuity_month(plan, asset) == month:
        proceeds = gratuity_amount(plan, asset, rules, month, warnings, payroll)
    elif maturity_month(plan, asset) == month:
        if asset.maturity is not None and asset.maturity.proceeds is not None:
            proceeds = asset.maturity.proceeds
        else:
            costs = asset.property.sale_cost_rate if asset.property is not None else 0.0
            proceeds = account.balance * (1 - costs)
    else:
        return
    if asset.kind == "epf":
        net = asset.epf.confirmed_net_settlement if asset.epf is not None else None
        if net is None:
            warnings.add(f"NEEDS VERIFICATION: {asset.id} dated EPF settlement requires confirmed proceeds net of tax.")
            return
        charge = proceeds - net
    elif asset.kind in {"gratuity", "leave_encashment"}:
        when = plan.date_at_month(month)
        previous = [item for (owner, _), item in tax.income.items() if owner == asset.owner]
        prior = tax.income.get((asset.owner, financial_year(when)), TaxIncome())
        update = retirement_receipt(
            prior, asset, proceeds, when, rules, warnings,
            earlier_private_gratuity=sum(item.private_gratuity_exempt for item in previous),
            earlier_leave_exemption=sum(item.leave_encashment_exempt for item in previous),
        )
        charge = tax.evaluate(asset, month, update, commit=True)
    elif asset.kind == "real_estate":
        when = asset.maturity.date if asset.maturity is not None and asset.maturity.date else plan.date_at_month(month)
        prior = tax.income.get((asset.owner, financial_year(when)), TaxIncome())
        gross = account.balance if asset.maturity is None or asset.maturity.proceeds is None else proceeds
        sale = property_sale(prior, asset, gross, proceeds, account.cost_basis, when, rules, warnings,
                             resident=plan.profile.resident_status == "resident")
        charge = tax.evaluate(asset, month, sale, commit=True)
    else:
        charge = tax.quote(asset, month, proceeds - account.cost_basis, proceeds,
                           lot_fraction=account.remaining_opening_lot, commit=True, maturity=True)
    ledger.distributions[asset.id][month] += account.balance
    account.balance = 0.0
    account.cost_basis = 0.0
    account.accrued_interest = 0.0
    account.taxable_accrued_interest = 0.0
    account.settled = True
    net = max(0.0, proceeds - charge)
    reserve.balance += net
    reserve.cost_basis += net
    ledger.contributions[reserve.asset.id][month] += net


def _apply_contribution(account: AccountState, contribution: _MonthlyContribution) -> None:
    account.balance += contribution.total
    account.cost_basis += contribution.total
    account.own_contributions += contribution.own_amount
    account.taxable_balance += contribution.epf_taxable


def _project_eps(
    plan: Plan, assets: list[Asset], rules: RuleBook, payroll: PayrollSchedule,
    eps_months: int, warnings: set[str],
) -> tuple[Income, ...]:
    explicit = [asset for asset in assets if asset.kind == "eps"]
    if not any(asset.owner == "primary" for asset in explicit):
        epf = next(
            (asset for asset in assets if asset.kind == "epf" and asset.owner == "primary"
             and asset.epf is not None and asset.epf.eps_applies and asset.epf.service_years is not None),
            None,
        )
        if epf is not None and epf.epf is not None:
            explicit.append(Asset(id=f"{epf.id}-eps", kind="eps", eps=EPS(service_years=epf.epf.service_years or 0)))
    return tuple(
        result for asset in explicit
        if (result := eps_pension(
            plan, asset, rules, payroll, eps_months if asset.owner == "primary" else 0, warnings,
        )) is not None
    )


def accumulate(
    plan: Plan, rules: RuleBook, annual_returns: Array | None = None,
) -> AccumulationResult:
    """Project opening balances to retirement and retain a per-account monthly ledger."""
    months = plan.retirement_month
    warnings: set[str] = set()
    asset_list = list(plan.household_assets)
    if sum(asset.kind == "epf" and asset.owner == "primary" for asset in asset_list) > 1:
        warnings.add("NEEDS VERIFICATION: payroll EPF credited only to the first primary EPF account.")
    reserve_model = _reserve_asset(plan)
    assets = [*asset_list, reserve_model]
    ledger = _Ledger.make(assets, months)
    accruals = {asset.id: _initial_accrual(asset, rules, plan, warnings) for asset in assets}
    accounts = [_initial_account(asset, accruals[asset.id], plan, warnings) for asset in assets]
    reserve = accounts[-1]
    for account in accounts:
        ledger.balances[account.asset.id][0] = account.balance

    scheduled = _event_months(plan, months)
    job_loss = np.zeros(months, dtype=np.bool_)
    job_event: dict[int, Emergency] = {}
    for event_month, indices in scheduled.items():
        for index in indices:
            job = plan.emergencies[index]
            if job.kind == "job_loss":
                end = min(months, event_month + (job.duration_months or 1))
                job_loss[event_month:end] = True
                for affected_month in range(event_month, end):
                    job_event.setdefault(affected_month, job)
    payroll = payroll_schedule(plan, months, job_loss)
    expense = expense_schedule(plan)
    tax = _PreRetirementTax(plan, rules, payroll, warnings)
    facilities = borrowing_facilities(plan.loans)
    loans = [loan for loan in plan.loans if loan.outstanding > 0]
    shortfalls = np.zeros(months, dtype=np.float64)
    events: list[AccumulationEmergency] = []
    healthcare_paid: dict[int, float] = {}
    epf_interest: dict[tuple[Owner, int], float] = {}
    rental_by_fy: dict[tuple[Owner, int], float] = {}
    ppf_paid: dict[Owner, float] = {"primary": 0.0, "spouse": 0.0}
    for asset in assets:
        if asset.kind == "ppf":
            ppf_paid[asset.owner] += accruals[asset.id].deposited_fy
    eps_months = 0
    main_epf = next((asset.id for asset in assets if asset.kind == "epf" and asset.owner == "primary"), None)
    for month in range(months):
        when = plan.date_at_month(month)
        fy = financial_year(when)
        if month and when.month == FINANCIAL_YEAR_START_MONTH:
            ppf_paid = {"primary": 0.0, "spouse": 0.0}
            for accrual in accruals.values():
                accrual.deposited_fy = 0.0
        for account in accounts[:-1]:
            _settle(plan, account, reserve, month, rules, tax, payroll, warnings, ledger)

        pending: dict[str, _MonthlyContribution] = {}
        interest_tax = 0.0
        for account in accounts:
            asset = account.asset
            if account.settled or (asset.property is not None and asset.property.self_occupied):
                continue
            contribution = _contribute(
                plan, asset, payroll, month, rules, accruals[asset.id], ppf_paid[asset.owner], warnings,
                payroll_epf=asset.id == main_epf,
            )
            if asset.kind == "ppf":
                ppf_paid[asset.owner] += contribution.total
            if contribution.eps:
                eps_months += 1
            pending[asset.id] = contribution
            ledger.contributions[asset.id][month] += contribution.total
            if plan.contribution_timing == "start":
                _apply_contribution(account, contribution)

        loan_payment = 0.0
        surviving_loans: list[Loan] = []
        for loan in loans:
            payment = advance_loan(
                loan, loan.outstanding, loan.remaining_tenure, loan_prepayment(plan, loan, month),
            )
            loan_payment += payment.payment
            if payment.balance > 1e-8:
                surviving_loans.append(loan.model_copy(update={
                    "outstanding": payment.balance, "remaining_tenure": payment.months_left,
                }))
        loans = surviving_loans
        rent = 0.0
        for account in accounts:
            asset = account.asset
            if asset.property is not None and not asset.property.self_occupied and not account.settled:
                amount = rental_income(asset, month)
                key = (asset.owner, fy)
                rental_by_fy[key] = rental_by_fy.get(key, 0.0) + amount
                previous = tax.income.get(key, TaxIncome())
                update = replace(
                    previous,
                    rent=previous.rent + rental_annual_value(asset, month),
                    rental_loan_interest=previous.rental_loan_interest + asset.property.annual_deductible_loan_interest / 12,
                )
                rent += amount - tax.evaluate(asset, month, update, commit=True)

        requests: list[tuple[str, float, Emergency | None]] = []
        if month in job_event or not payroll.primary_active[month]:
            essentials_due = expense.total[month] + loan_payment
            need = max(0.0, float(essentials_due - payroll.spouse_salary[month] - rent))
            job_gap = job_event.get(month)
            requests.append((job_gap.name if job_gap is not None else "Income gap", need, job_gap))
        elif expense.goals[month] > 0:
            requests.append(("One-off goal", float(expense.goals[month]), None))

        requests.extend(
            (scheduled_event.name, emergency_amount(plan, scheduled_event, month), scheduled_event)
            for index in scheduled.get(month, [])
            if (scheduled_event := plan.emergencies[index]).amount > 0
        )
        for name, requested, event in requests:
            insured = 0.0 if event is None else insurance_offset(
                plan.insurance, event, requested, healthcare_paid.get(fy, 0.0),
            )
            healthcare_paid[fy] = healthcare_paid.get(fy, 0.0) + insured
            result = _pay(accounts, requested - insured, plan, rules, month, tax, facilities, event)
            warnings.update(result.warnings)
            shortfalls[month] += result.shortfall
            loans.extend(result.borrowing)
            if requested > 0:
                events.append(AccumulationEmergency(month, name, requested, insured, result))
            for line in result.audit:
                if line.source in ledger.distributions:
                    ledger.distributions[line.source][month] += line.gross

        for account in accounts:
            asset = account.asset
            if not account.settled and not (asset.property is not None and asset.property.self_occupied):
                accrual = accruals[asset.id]
                opening = ledger.balances[asset.id][month]
                contribution = pending[asset.id]
                annual = annual_return(plan, asset, month, rules, annual_returns, warnings)
                growth = 0.0
                if asset.kind in {"epf", "ppf"}:
                    if plan.contribution_timing == "end":
                        _apply_contribution(account, contribution)
                    growth = _period_interest(
                        plan, asset, accrual, month, float(opening), account.balance, contribution.total,
                        annual, rules, warnings,
                    )
                    if asset.kind == "epf":
                        taxable_principal = max(0.0, account.taxable_balance - contribution.epf_taxable)
                        account.taxable_accrued_interest += taxable_principal * annual / 12
                        if when.month == FINANCIAL_YEAR_END_MONTH:
                            taxable = account.taxable_accrued_interest
                            account.taxable_balance += taxable
                            account.taxable_accrued_interest = 0.0
                            key = (asset.owner, fy)
                            epf_interest[key] = epf_interest.get(key, 0.0) + taxable
                            interest_tax += tax.income_line(asset, month, "epf_taxable_interest", taxable)
                    account.accrued_interest = accrual.interest
                else:
                    growth = account.balance * monthly_rate(annual)
                    if plan.contribution_timing == "end":
                        _apply_contribution(account, contribution)
                    if growth > 0.0 and credits_taxable_interest(asset):
                        interest_tax += tax.income_line(asset, month, "interest", growth)
                        account.cost_basis += growth
                account.balance += growth
                if asset.kind == "ppf" and when.month == FINANCIAL_YEAR_END_MONTH:
                    account.ppf_balance_history[fy] = account.balance
                ledger.growth[asset.id][month] = growth
            ledger.balances[asset.id][month + 1] = account.balance
        if interest_tax > 0.0:
            funding = _pay(accounts, interest_tax, plan, rules, month, tax, facilities, None)
            warnings.update(funding.warnings)
            shortfalls[month] += funding.shortfall
            closing = {account.asset.id: account.balance for account in accounts}
            for line in funding.audit:
                ledger.distributions[line.source][month] += line.gross
                ledger.balances[line.source][month + 1] = closing[line.source]

    corpus = sum(account.balance + account.accrued_interest for account in accounts)
    pensions = _project_eps(plan, assets, rules, payroll, eps_months, warnings)
    return AccumulationResult(
        accounts=accounts, balances=ledger.balances, contributions=ledger.contributions,
        deflator=expense.deflator[:months + 1], warnings=tuple(sorted(warnings)), projected_corpus=corpus,
        growth=ledger.growth, distributions=ledger.distributions, salary=payroll.salary,
        spouse_salary=payroll.spouse_salary, pre_retirement_shortfalls=shortfalls, events=tuple(events),
        loans=tuple(loans), eps_pensions=pensions,
        epf_taxable_interest_by_fy=epf_interest, rental_income_by_fy=rental_by_fy,
        tax_income_by_fy=tax.income, tax_paid_by_fy=tax.paid, borrowing_facilities=facilities,
    )
