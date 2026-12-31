"""Versioned, JSON-serialisable boundaries for the monthly planning engine."""

from __future__ import annotations

from calendar import monthrange
from datetime import date as Date
from typing import Annotated, Literal, Self, cast

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from .rules_loader import ANNUAL_INFLATION_STEP_MONTH, _model_defaults

Money = Annotated[float, Field(ge=0)]
Rate = Annotated[float, Field(gt=-1)]
Fraction = Annotated[float, Field(ge=0, le=1)]
Age = Annotated[float, Field(ge=0, le=130)]
PositiveCount = Annotated[int, Field(gt=0)]
Month = Annotated[int, Field(ge=1, le=12)]
Regime = Literal["old", "new", "compare"]
Owner = Literal["primary", "spouse"]
AssetClass = Literal["equity", "debt", "gold", "real_estate", "cash"]
ASSET_CLASSES: tuple[AssetClass, ...] = ("equity", "debt", "gold", "real_estate", "cash")
AssetKind = Literal[
    "cash", "emergency_fund", "epf", "eps", "ppf", "nps", "mutual_fund", "equity",
    "fd", "rd", "scss", "nsc", "kvp", "small_savings", "gold", "real_estate",
    "gratuity", "annuity", "insurance", "leave_encashment", "other",
]
TaxCategory = Literal[
    "exempt", "slab", "salary", "interest", "equity", "debt", "other_gains",
    "rent", "pension", "annuity", "epf_interest", "nps", "gratuity", "other",
]
StrategyKind = Literal[
    "fixed_real", "fixed_percentage", "guardrails", "expense_driven", "bucket",
    "floor_upside",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_default=True)


def _macro_default(name: str) -> float:
    return cast(float, _model_defaults("macro.yaml", "macro.base")[name])


def _strategy_default(name: str) -> float:
    return cast(float, _model_defaults("model_defaults.yaml", "model.strategy_example")[name])


class AgePoint(Contract):
    age: Age
    value: Money


def _spending_smile() -> list[AgePoint]:
    points = cast(list[dict[str, float]], _model_defaults("model_defaults.yaml", "model.spending_smile")["points"])
    return [AgePoint.model_validate(point) for point in points]


class GlidePoint(Contract):
    age: Age
    equity_share: Fraction


class RateChange(Contract):
    date: Date
    rate: Rate


class JobChange(Contract):
    date: Date
    gross_annual_salary: Money | None = None
    basic_pay: Money | None = None
    da: Money | None = None
    employment_type: Literal["private", "government", "self_employed"] | None = None
    employment_end_date: Date | None = None

    @model_validator(mode="after")
    def check_employment_end(self) -> Self:
        if self.employment_end_date is not None and self.employment_end_date < self.date:
            raise ValueError("Employment end date must follow the job change")
        return self


class Employment(Contract):
    gross_annual_salary: Money = 0
    basic_pay: Money = 0
    da: Money = 0
    salary_growth: Rate = 0
    salary_growth_schedule: list[RateChange] = Field(default_factory=list)
    job_changes: list[JobChange] = Field(default_factory=list)
    employment_type: Literal["private", "government", "self_employed"] = "private"
    epf_full_wage: bool = False
    vpf: Money = 0
    employment_end_date: Date | None = None
    contract_status: Literal["permanent", "fixed_term", "contract"] = "permanent"

    @model_validator(mode="after")
    def check_change_dates(self) -> Self:
        for changes in (self.salary_growth_schedule, self.job_changes):
            dates = [change.date for change in changes]
            if len(dates) != len(set(dates)):
                raise ValueError("Each schedule may contain only one change per date")
        return self


class EPF(Contract):
    employee_rate: Fraction | None = None
    employer_rate: Fraction | None = None
    interest_rate: Rate | None = None
    eps_applies: bool = True
    existing_taxable_balance: Money = 0
    employee_contribution_fy_to_date: Money = 0
    employment_start_date: Date | None = None
    service_years: Money | None = None
    confirmed_net_settlement: Money | None = None


class EPS(Contract):
    service_years: Money = 0
    pensionable_salary: Money | None = None
    pension_start_age: Age | None = None
    manual_monthly_pension: Money | None = None


class PPF(Contract):
    opening_year: Annotated[int, Field(ge=1900, le=2200)] | None = None
    opening_date: Date | None = None
    annual_deposit: Money | None = None
    interest_rate: Rate | None = None
    extension_blocks: Annotated[int, Field(ge=0)] = 0
    extend_with_contributions: bool = False
    contribution_day: Annotated[int, Field(ge=1, le=31)] = 1
    fy_deposits_to_date: Money = 0
    balance_history: dict[int, Money] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_opening(self) -> Self:
        if self.opening_year and self.opening_date and self.opening_date.year != self.opening_year:
            raise ValueError("PPF opening year and date must agree")
        return self


class NPS(Contract):
    tier: Literal[1, 2] = 1
    employee_contribution: Money = 0
    employer_contribution: Money = 0
    government: bool = False
    equity_share: Fraction | None = None
    corporate_bond_share: Fraction | None = None
    government_bond_share: Fraction | None = None
    auto_choice: str | None = None
    own_contributions: Money | None = None
    previous_partial_withdrawals: Annotated[int, Field(ge=0)] = 0
    opening_date: Date | None = None
    pensionable_exit_age: Age | None = None
    exit_route: Literal["normal", "premature", "defer"] | None = None
    all_citizen: bool | None = None
    last_partial_withdrawal_date: Date | None = None
    previous_partial_withdrawal_amount: Money | None = None
    used_housing_withdrawal: bool | None = None

    @model_validator(mode="after")
    def check_allocation(self) -> Self:
        shares = self.equity_share, self.corporate_bond_share, self.government_bond_share
        if any(share is not None for share in shares):
            if self.auto_choice or any(share is None for share in shares):
                raise ValueError("Choose auto allocation or enter all three NPS shares")
            if abs(sum(share for share in shares if share is not None) - 1) > 1e-9:
                raise ValueError("NPS asset shares must add to 100%")
        return self


class Property(Contract):
    self_occupied: bool = False
    monthly_rent: Money = 0
    rent_growth: Rate = 0
    vacancy: Fraction = 0
    monthly_maintenance: Money = 0
    annual_property_tax: Money = 0
    sale_age: Age | None = None
    sale_cost_rate: Fraction = 0
    emergency_sale_allowed: bool = False
    annual_deductible_loan_interest: Money = 0
    stamp_duty_value_at_sale: Money | None = None
    indexed_cost_at_sale: Money | None = None


class Gratuity(Contract):
    expected_amount: Money | None = None
    service_years: Money | None = None
    last_basic_da: Money | None = None
    receipt_age: Age | None = None
    tax_exempt_amount: Money | None = None
    government_service_exempt: bool = False
    prior_exempt_gratuity: Money = 0


class LeaveEncashment(Contract):
    retirement: bool = True
    government_employee: bool = False
    eligible_leave_salary: Money | None = None
    average_monthly_salary: Money | None = None
    prior_exempt_amount: Money = 0


class CapitalGains(Contract):
    treatment: Literal[
        "equity_stt", "listed_other", "other", "specified_fund", "market_linked_debenture",
        "unlisted_bond", "sovereign_gold_bond",
    ]
    grandfathering_fair_value: Money | None = None
    sgb_held_from_original_issue: bool = False
    listed_fund_units: bool = False


class Maturity(Contract):
    date: Date | None = None
    age: Age | None = None
    proceeds: Money | None = None
    premature_withdrawal_allowed: bool = False
    premature_penalty_rate: Fraction | None = None

    @model_validator(mode="after")
    def check_date(self) -> Self:
        if self.date is not None and self.age is not None:
            raise ValueError("Enter a maturity date or a maturity age")
        return self


AnnuityType = Literal["life", "return_of_purchase_price", "joint_life"]


class Annuity(Contract):
    annual_rate: Money = 0
    start_age: Age | None = None
    escalation: Rate = 0
    annuity_type: AnnuityType = "life"
    monthly_amount: Money | None = None
    survivor_ratio: Fraction = 0


class Asset(Contract):
    id: Annotated[str, Field(min_length=1)] = "portfolio"
    kind: AssetKind = "mutual_fund"
    name: str = ""
    current_balance: Money = 0
    contribution: Money = 0
    contribution_frequency: Literal["monthly", "annual"] = "monthly"
    contribution_month: Month | None = None
    contribution_growth: Rate = 0
    expected_return: Rate | None = None
    volatility: Money | None = None
    liquidity: Literal["liquid", "notice", "locked", "illiquid"] = "liquid"
    tax_category: TaxCategory = "exempt"
    asset_class: AssetClass | None = None
    owner: Owner = "primary"
    cost_basis: Money | None = None
    acquisition_date: Date | None = None
    available_age: Age | None = None
    penalty_rate: Fraction = 0
    exit_load_rate: Fraction = 0
    subtype: str | None = None
    epf: EPF | None = None
    eps: EPS | None = None
    ppf: PPF | None = None
    nps: NPS | None = None
    property: Property | None = None
    gratuity: Gratuity | None = None
    maturity: Maturity | None = None
    annuity: Annuity | None = None
    capital_gains: CapitalGains | None = None
    leave_encashment: LeaveEncashment | None = None

    @model_validator(mode="after")
    def check_details_kind(self) -> Self:
        details = (
            ("epf", self.epf), ("eps", self.eps), ("ppf", self.ppf),
            ("nps", self.nps), ("real_estate", self.property),
            ("gratuity", self.gratuity), ("annuity", self.annuity),
            ("leave_encashment", self.leave_encashment),
        )
        for kind, detail in details:
            if detail is not None and self.kind != kind:
                raise ValueError(f"{kind} details are incompatible with {self.kind}")
        if self.capital_gains is not None and self.contribution:
            raise ValueError("Enter a capital-gains lot without future contributions. Put future investments in a separate account.")
        if self.epf is not None and self.epf.confirmed_net_settlement is not None and (
            self.maturity is None or self.maturity.proceeds is None
            or (self.maturity.date is None and self.maturity.age is None)
            or self.epf.confirmed_net_settlement > self.maturity.proceeds
        ):
            raise ValueError("Confirmed EPF net settlement requires dated gross proceeds at least as large as the net amount.")
        return self


class Spouse(Contract):
    name: str | None = None
    age: Age
    income: Money = 0
    retirement_age: Age
    assets: list[Asset] = Field(default_factory=list)
    survivor_expense_ratio: Fraction = 0.7
    horizon_age: Age = 95
    death_age: Age | None = None

    @model_validator(mode="after")
    def check_ages(self) -> Self:
        if not self.age <= self.retirement_age <= self.horizon_age:
            raise ValueError("Spouse ages must satisfy current ≤ retirement ≤ horizon")
        if self.death_age is not None and self.death_age < self.age:
            raise ValueError("Spouse death age must be on or after plan start")
        return self


class Profile(Contract):
    name: str | None = None
    date_of_birth: Date | None = None
    current_age: Age | None = None
    retirement_age: Age = 60
    planning_horizon_age: Age = 95
    sex: Literal["female", "male", "other", "unspecified"] | None = None
    marital_status: Literal["single", "married", "partnered", "divorced", "widowed"] = "single"
    spouse: Spouse | None = None
    city_tier: str | None = None
    resident_status: Literal["resident", "nri"] = "resident"
    death_age: Age | None = None

    @model_validator(mode="after")
    def check_ages(self) -> Self:
        if self.current_age is not None and self.date_of_birth is not None:
            raise ValueError("Enter a date of birth or a current age")
        if self.current_age is None and self.date_of_birth is None:
            self.current_age = 35
        if self.current_age is not None and self.retirement_age < self.current_age:
            raise ValueError("Retirement age must be on or after current age")
        if self.planning_horizon_age < self.retirement_age:
            raise ValueError("Planning horizon must be on or after retirement")
        return self


class Expense(Contract):
    category: str = "other"
    amount_today: Money = 0
    inflation_rate: Rate | None = None
    start_age: Age | None = None
    end_age: Age | None = None
    essential: bool = True
    step_changes: list[AgePoint] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.start_age is not None and self.end_age is not None and self.end_age <= self.start_age:
            raise ValueError("Expense end age must be after its start age")
        ages = [point.age for point in self.step_changes]
        if ages != sorted(set(ages)):
            raise ValueError("Expense step ages must be unique and increasing")
        return self


class Goal(Contract):
    name: Annotated[str, Field(min_length=1)]
    amount_today: Money
    target_year: Annotated[int, Field(ge=1900, le=2200)] | None = None
    target_age: Age | None = None
    inflation_rate: Rate | None = None
    flexible: bool = False

    @model_validator(mode="after")
    def check_target(self) -> Self:
        if (self.target_year is None) == (self.target_age is None):
            raise ValueError("Enter either a goal year or a goal age")
        return self


class Loan(Contract):
    name: str = "Loan"
    outstanding: Money = 0
    rate: Rate = 0
    emi: Money = 0
    remaining_tenure: Annotated[int, Field(ge=0)] = 0
    prepayment_amount: Money = 0
    prepayment_age: Age | None = None
    available_limit: Money = 0
    origination_fee_rate: Fraction = 0


class Insurance(Contract):
    health_sum_insured: Money = 0
    health_monthly_premium: Money = 0
    health_premium_inflation: Rate | None = None
    health_copay: Fraction = 0
    health_deductible: Money = 0
    health_sub_limit: Money | None = None
    term_sum_assured: Money = 0
    term_end_age: Age | None = None
    term_monthly_premium: Money = 0
    emergency_fund_target_months: Money = 6


class Income(Contract):
    name: str = "Income"
    kind: Literal["eps", "ops", "ups", "pension", "family_pension", "annuity", "rent", "part_time", "other"] = "other"
    monthly_amount: Money = 0
    start_age: Age | None = None
    end_age: Age | None = None
    growth_rate: Rate = 0
    owner: Owner = "primary"
    survivor_ratio: Fraction = 0
    tax_category: TaxCategory = "slab"

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if self.start_age is not None and self.end_age is not None and self.end_age <= self.start_age:
            raise ValueError("Income end age must be after its start age")
        return self


def identity_correlation(size: int = len(ASSET_CLASSES)) -> list[list[float]]:
    return [[float(row == col) for col in range(size)] for row in range(size)]


class Macro(Contract):
    preset: Literal["conservative", "base", "optimistic", "custom"] = "base"
    general_inflation: Rate = Field(default_factory=lambda: _macro_default("general_inflation"))
    healthcare_inflation: Rate = Field(default_factory=lambda: _macro_default("healthcare_inflation"))
    education_inflation: Rate = Field(default_factory=lambda: _macro_default("education_inflation"))
    equity_return: Rate = Field(default_factory=lambda: _macro_default("equity_return"))
    debt_return: Rate = Field(default_factory=lambda: _macro_default("debt_return"))
    gold_return: Rate = Field(default_factory=lambda: _macro_default("gold_return"))
    real_estate_return: Rate = Field(default_factory=lambda: _macro_default("real_estate_return"))
    cash_return: Rate = Field(default_factory=lambda: _macro_default("cash_return"))
    volatilities: dict[AssetClass, Money] = Field(
        default_factory=lambda: cast(
            dict[AssetClass, float], _model_defaults("macro.yaml", "macro.base")["volatilities"],
        ),
    )
    correlation: list[list[float]] = Field(
        default_factory=lambda: cast(
            list[list[float]], _model_defaults("macro.yaml", "macro.base")["correlation"],
        ),
    )
    inflation_volatility: Money = Field(
        default_factory=lambda: _macro_default("inflation_volatility"),
    )
    inflation_mean_reversion: Fraction = Field(
        default_factory=lambda: _macro_default("inflation_mean_reversion"),
    )
    inflation_floor: Rate = Field(default_factory=lambda: _macro_default("inflation_floor"))

    @model_validator(mode="after")
    def check_correlation(self) -> Self:
        size = len(ASSET_CLASSES)
        dimension = len(self.correlation)
        if dimension not in {size, size + 1} or any(
            len(row) != dimension for row in self.correlation
        ):
            raise ValueError("Correlation must be 5×5 or 6×6 including inflation")
        matrix = np.asarray(self.correlation, dtype=np.float64)
        if not np.isfinite(matrix).all() or np.any(np.abs(matrix) > 1):
            raise ValueError("Correlation coefficients must be finite and in [-1, 1]")
        if not np.allclose(matrix, matrix.T, rtol=0, atol=1e-10):
            raise ValueError("Correlation must be symmetric")
        if not np.allclose(np.diag(matrix), 1, rtol=0, atol=1e-10):
            raise ValueError("Correlation must have a unit diagonal")
        if np.linalg.eigvalsh(matrix)[0] < -1e-10:
            raise ValueError("Correlation must be positive semidefinite")
        return self


class CapitalLoss(Contract):
    tax_year: Annotated[int, Field(ge=1900, le=2200)]
    owner: Owner = "primary"
    short_term: Money = 0
    long_term: Money = 0


class TaxInputs(Contract):
    regime: Regime = "new"
    age_category: Literal["under_60", "60_to_79", "80_plus"] | None = None
    other_income: Money = 0
    deductions: Money = 0
    state: str | None = None
    tds_awareness: bool = False
    spouse_other_income: Money = 0
    spouse_deductions: Money = 0
    opening_capital_losses: list[CapitalLoss] = Field(default_factory=list)
    forecast_timely_loss_returns: bool = False


class Emergency(Contract):
    name: str = "Emergency"
    age: Age | None = None
    month: Annotated[int, Field(ge=0)] | None = None
    amount: Money = 0
    amount_basis: Literal["today", "nominal"] = "today"
    inflate_to_event_date: bool = True
    inflation_rate: Rate | None = None
    probability: Fraction = 1
    recurring: bool = False
    frequency_months: PositiveCount | None = None
    allowed_sources: list[str] | Literal["auto"] | None = None
    kind: Literal[
        "medical", "home_repair", "family_support", "job_loss", "long_term_care", "other",
    ] = "other"
    duration_months: PositiveCount | None = None
    insurance_eligible: bool = False
    age_hazard: dict[int, Fraction] = Field(default_factory=dict)
    permitted_purpose: str | None = None

    @model_validator(mode="after")
    def check_event(self) -> Self:
        if (self.age is None) == (self.month is None):
            raise ValueError("Enter either an emergency month or an age")
        if self.recurring and self.frequency_months is None:
            raise ValueError("Recurring emergencies need a frequency in months")
        if self.kind == "job_loss" and self.duration_months is None:
            raise ValueError("Job loss needs a duration in months")
        if isinstance(self.allowed_sources, list) and len(set(self.allowed_sources)) != len(self.allowed_sources):
            raise ValueError("Emergency source priority contains a duplicate")
        return self


class Strategy(Contract):
    kind: StrategyKind = "expense_driven"
    initial_withdrawal_rate: Fraction = Field(
        default_factory=lambda: _strategy_default("initial_withdrawal_rate"),
    )
    target_monthly_spend: Money | None = None
    rebalance: Literal["none", "annual"] = "none"
    rebalance_tax: bool = False
    bucket_cash_years: Money = 2
    bucket_debt_years: Money = 3
    bucket_refill_rule: Literal["high_water_mark", "threshold", "annual", "none"] = "high_water_mark"
    bucket_refill_threshold: Rate = 0
    guardrail_band: Fraction = Field(default_factory=lambda: _strategy_default("guardrail_band"))
    guardrail_adjustment: Fraction = Field(
        default_factory=lambda: _strategy_default("guardrail_adjustment"),
    )
    guardrail_skip_inflation_after_loss: bool = True
    annuitization_pct: Fraction | None = None
    annuity_rate: Money = Field(default_factory=lambda: _strategy_default("annuity_rate"))
    annuity_type: AnnuityType = "life"
    annuity_start_age: Age | None = None
    annuity_escalation: Rate = 0
    annuity_survivor_ratio: Fraction = 0
    withdrawal_order: list[str] | Literal["auto", "tax_aware"] | None = None


class SimulationSettings(Contract):
    paths: Annotated[int, Field(ge=1, le=50_000)] = 10_000
    historical_csv: str | None = None
    historical_source: str | None = None
    historical_license: str | None = None
    bootstrap_block_months: PositiveCount = 12
    seed: Annotated[int, Field(ge=0)] = 42
    return_step: Literal["monthly", "annual"] = "monthly"
    longevity_mode: Literal["fixed", "mortality_table"] = "fixed"
    mortality_table: dict[int, Fraction] | None = None
    mode: Literal["parametric", "historical"] = "parametric"

    @model_validator(mode="after")
    def check_data(self) -> Self:
        if self.mode == "historical" and not self.historical_csv:
            raise ValueError("Historical simulation requires supplied CSV data")
        if self.longevity_mode == "mortality_table" and not self.mortality_table:
            raise ValueError("Mortality simulation requires a supplied mortality table")
        return self


def month_offset(origin: Date, target: Date) -> int:
    """Calendar month difference, independent of month length and leap days."""
    return (target.year - origin.year) * 12 + target.month - origin.month


def month_date(origin: Date, offset: int, *, keep_day: bool = False) -> Date:
    """Move in calendar months with optional day clamping at month end."""
    year, month = divmod(origin.year * 12 + origin.month - 1 + offset, 12)
    day = min(origin.day, monthrange(year, month + 1)[1]) if keep_day else 1
    return Date(year, month + 1, day)


class Plan(Contract):
    schema_version: Literal["1"] = "1"
    start_date: Date = Field(default_factory=lambda: Date.today().replace(day=1))
    profile: Profile = Field(default_factory=Profile)
    employment: Employment = Field(default_factory=Employment)
    expenses: list[Expense] = Field(default_factory=list)
    goals: list[Goal] = Field(default_factory=list)
    assets: list[Asset] = Field(default_factory=list)
    loans: list[Loan] = Field(default_factory=list)
    insurance: Insurance = Field(default_factory=Insurance)
    incomes: list[Income] = Field(default_factory=list)
    macro: Macro = Field(default_factory=Macro)
    tax: TaxInputs = Field(default_factory=TaxInputs)
    emergencies: list[Emergency] = Field(default_factory=list)
    strategy: Strategy = Field(default_factory=Strategy)
    simulation: SimulationSettings = Field(default_factory=SimulationSettings)
    glide_path: list[GlidePoint] = Field(default_factory=list)
    contribution_timing: Literal["start", "end"] = "end"
    withdrawal_timing: Literal["start", "end"] = "start"
    inflation_mode: Literal["monthly", "annual"] = "monthly"
    annual_inflation_step_month: Month = ANNUAL_INFLATION_STEP_MONTH
    contribution_growth_mode: Literal["monthly", "annual"] = "annual"
    spending_shape: Literal["constant_real", "retirement_smile"] = "constant_real"
    spending_curve: list[AgePoint] = Field(default_factory=_spending_smile)

    @property
    def current_age(self) -> float:
        if self.profile.date_of_birth is not None:
            return month_offset(self.profile.date_of_birth, self.start_date) / 12
        if self.profile.current_age is None:
            raise ValueError("A date of birth or age is required")
        return self.profile.current_age

    @property
    def retirement_month(self) -> int:
        return self.month_at_age(self.profile.retirement_age)

    @property
    def horizon_month(self) -> int:
        primary = self.month_at_age(self.profile.planning_horizon_age)
        spouse = self.profile.spouse
        return primary if spouse is None else max(primary, round((spouse.horizon_age - spouse.age) * 12))

    @property
    def household_assets(self) -> tuple[Asset, ...]:
        spouse = self.profile.spouse
        return (
            *self.assets,
            *(asset.model_copy(update={"owner": "spouse"}) for asset in spouse.assets),
        ) if spouse else tuple(self.assets)

    def month_at_age(self, age: float) -> int:
        return round((age - self.current_age) * 12)

    def month_at_date(self, when: Date) -> int:
        return month_offset(self.start_date, when)

    def date_at_month(self, month: int) -> Date:
        return month_date(self.start_date, month)

    def age_at_month(self, month: int) -> float:
        return self.current_age + month / 12

    @model_validator(mode="after")
    def check_plan(self) -> Self:
        birth = self.profile.date_of_birth
        if birth is not None and self.month_at_date(birth) > 0:
            raise ValueError("Date of birth cannot be after the plan start month")
        self.start_date = self.start_date.replace(day=1)
        if self.current_age > self.profile.retirement_age + 1e-10:
            raise ValueError("Retirement age must be on or after current age")
        if self.profile.death_age is not None and self.profile.death_age < self.current_age:
            raise ValueError("Death age must be on or after plan start")
        ids = [asset.id for asset in self.household_assets]
        if len(ids) != len(set(ids)):
            raise ValueError("Asset IDs must be unique across the household")
        for points in (self.spending_curve, self.glide_path):
            ages = [point.age for point in points]
            if ages != sorted(set(ages)):
                raise ValueError("Curve ages must be unique and increasing")
        return self


class AssumptionsSnapshot(Contract):
    inputs: dict[str, JsonValue]
    rule_version: str
    seed: int | None = None
    scenario: str = "base"
    warnings: tuple[str, ...] = ()

    @classmethod
    def from_plan(
        cls, plan: Plan, rule_version: str, seed: int | None = None, *,
        scenario: str = "base", warnings: tuple[str, ...] = (),
    ) -> Self:
        return cls(
            inputs=plan.model_dump(mode="json"), rule_version=rule_version, seed=seed,
            scenario=scenario, warnings=warnings,
        )
