"""Liquidity quotes and auditable withdrawals shared by both planning phases."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Literal

from scipy.optimize import brentq

from .expenses import financial_year, inflation_factors, monthly_rate
from .rules_loader import RuleBook
from .schemas import Asset, Emergency, Insurance, Loan, Plan

EPSILON = 1e-8
DEFAULT_ORDER = (
    "emergency_fund", "cash", "debt_fund", "fd", "rd", "mutual_fund", "equity",
    "gold", "scss", "nsc", "kvp", "small_savings", "ppf", "nps", "epf",
    "other", "loan", "real_estate",
)


@dataclass
class AccountState:
    asset: Asset
    balance: float
    cost_basis: float
    own_contributions: float = 0
    prior_withdrawals: int = 0
    accrued_interest: float = 0
    taxable_balance: float = 0
    taxable_accrued_interest: float = 0
    ppf_balance_history: dict[int, float] = field(default_factory=dict)
    withdrawals_by_fy: dict[int, int] = field(default_factory=dict)
    last_withdrawal_month: int | None = None
    settled: bool = False
    nps_prior_partial_amount: float | None = None
    nps_used_housing: bool | None = None
    remaining_opening_lot: float = 1.0


@dataclass
class BorrowingFacility:
    id: str
    available_limit: float
    rate: float
    term_months: int
    fee_rate: float = 0


@dataclass(frozen=True)
class WithdrawalContext:
    plan: Plan
    rules: RuleBook
    month: int
    event: Emergency | None = None
    tax_quote: Callable[[Asset, float, float], float] | None = None
    ordered_sources: list[str] | Literal["auto", "tax_aware"] | None = None
    borrowing_facilities: Sequence[BorrowingFacility] = ()
    tax_commit: Callable[[Asset, float, float], None] | None = None


@dataclass(frozen=True)
class WithdrawalLine:
    source: str
    gross: float
    tax: float
    penalty: float
    exit_load: float
    net: float
    remaining_balance: float
    gain: float = 0


@dataclass(frozen=True)
class WithdrawalResult:
    target: float
    net: float
    shortfall: float
    audit: tuple[WithdrawalLine, ...]
    warnings: tuple[str, ...]
    borrowing: tuple[Loan, ...] = ()


def borrowing_facilities(loans: Sequence[Loan]) -> tuple[BorrowingFacility, ...]:
    return tuple(
        BorrowingFacility(loan.name, loan.available_limit, loan.rate,
                          loan.remaining_tenure, loan.origination_fee_rate)
        for loan in loans if loan.available_limit > 0 and loan.remaining_tenure > 0
    )


def event_months(plan: Plan, event: Emergency) -> Iterator[int]:
    if event.probability == 0:
        return
    if event.month is not None:
        month = event.month
    elif event.age is not None:
        month = plan.month_at_age(event.age)
    else:
        return
    frequency = event.frequency_months if event.recurring else None
    if frequency is None:
        if 0 <= month <= plan.horizon_month:
            yield month
        return
    first = month if month >= 0 else month % frequency
    yield from range(first, plan.horizon_month + 1, frequency)


def emergency_amount(plan: Plan, event: Emergency, month: int) -> float:
    if event.amount_basis == "nominal" or not event.inflate_to_event_date:
        return event.amount
    rate = event.inflation_rate
    if rate is None:
        rate = (
            plan.macro.healthcare_inflation
            if event.kind in {"medical", "long_term_care"} else plan.macro.general_inflation
        )
    return event.amount * float(inflation_factors(plan, rate)[month])


def insurance_offset(
    insurance: Insurance, event: Emergency, gross: float, used_this_fy: float = 0,
) -> float:
    if event.kind not in {"medical", "long_term_care"} or not event.insurance_eligible:
        return 0.0
    covered = max(0.0, gross - insurance.health_deductible) * (1 - insurance.health_copay)
    available = max(0.0, insurance.health_sum_insured - used_this_fy)
    return min(covered, available, insurance.health_sub_limit or available) if (
        insurance.health_sub_limit != 0
    ) else 0.0


def _asset_age(context: WithdrawalContext, asset: Asset) -> float:
    spouse = context.plan.profile.spouse
    if asset.owner == "spouse" and spouse is not None:
        return spouse.age + context.month / 12
    return context.plan.age_at_month(context.month)


def _rule(context: WithdrawalContext, key: str, warnings: set[str]) -> float | None:
    when = context.plan.date_at_month(context.month)
    value = context.rules.get(key, when)
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        return float(value)
    warning = context.rules.lookup_warning(key, when)
    if warning:
        warnings.add(warning)
    return None


def _ppf_limit(account: AccountState, context: WithdrawalContext, warnings: set[str]) -> float:
    details = account.asset.ppf
    if details is None or (details.opening_date is None and details.opening_year is None):
        warnings.add(f"NEEDS VERIFICATION: {account.asset.id} needs a PPF opening date or year.")
        return 0
    current_fy = financial_year(context.plan.date_at_month(context.month))
    open_fy = financial_year(details.opening_date) if details.opening_date else details.opening_year
    maturity_years = _rule(context, "ppf.maturity_years", warnings)
    if open_fy is None or maturity_years is None:
        return 0
    maturity_fy = open_fy + int(maturity_years) + 1
    extension_years = (
        _rule(context, "ppf.extension_years", warnings) if details.extension_blocks else 0
    )
    if extension_years is None:
        return 0
    if current_fy >= maturity_fy + details.extension_blocks * int(extension_years):
        return account.balance
    if current_fy >= maturity_fy:
        warnings.add(f"NEEDS VERIFICATION: {account.asset.id} PPF extension withdrawal allowance.")
        return 0
    if context.event is None:
        return 0
    offset = _rule(context, "ppf.withdrawal_opening_fy_offset", warnings)
    history_offset = _rule(context, "ppf.withdrawal_history_offset", warnings)
    rate = _rule(context, "ppf.withdrawal_rate", warnings)
    frequency = _rule(context, "ppf.withdrawals_per_fy", warnings)
    if offset is None or history_offset is None or rate is None or frequency is None:
        return 0
    if current_fy - open_fy < offset or account.withdrawals_by_fy.get(current_fy, 0) >= frequency:
        return 0
    history = {**details.balance_history, **account.ppf_balance_history}
    required_fys = current_fy - 1, current_fy - int(history_offset)
    if any(fy not in history for fy in required_fys):
        warnings.add(f"NEEDS VERIFICATION: {account.asset.id} requires both historical PPF balances.")
        return 0
    return min(account.balance, rate * min(history[fy] for fy in required_fys))


def _nps_limit(account: AccountState, context: WithdrawalContext, warnings: set[str]) -> float:
    details = account.asset.nps
    event = context.event
    if event is None or details is None:
        return 0
    when = context.plan.date_at_month(context.month)
    purposes: object = context.rules.get("nps.partial_purposes", when)
    purpose = event.permitted_purpose
    if purposes is None:
        warning = context.rules.lookup_warning("nps.partial_purposes", when)
        if warning:
            warnings.add(warning)
        return 0
    if not isinstance(purposes, list) or purpose not in purposes:
        return 0
    rate = _rule(context, "nps.partial_own_contribution_rate", warnings)
    years = _rule(context, "nps.partial_min_years", warnings)
    max_count = _rule(context, "nps.partial_max_count", warnings)
    gap = _rule(context, "nps.partial_gap_months", warnings)
    normal_age = _rule(context, "nps.normal_age", warnings)
    if any(value is None for value in (rate, years, max_count, gap, normal_age)):
        return 0
    assert rate is not None and years is not None and max_count is not None
    assert gap is not None and normal_age is not None
    age = _asset_age(context, account.asset)
    max_age = _rule(context, "nps.maximum_exit_age", warnings)
    if max_age is None or age > max_age:
        return 0
    after_retirement = age >= max(
        normal_age, details.pensionable_exit_age or normal_age,
    )
    if after_retirement:
        gap = _rule(context, "nps.partial_post_retirement_gap_months", warnings)
        if gap is None:
            return 0
    if details.opening_date is None or (account.prior_withdrawals and (
        account.last_withdrawal_month is None or account.nps_prior_partial_amount is None
    )):
        warnings.add(f"NEEDS VERIFICATION: {account.asset.id} NPS opening date or earlier withdrawal date and total.")
        return 0
    if context.month - context.plan.month_at_date(details.opening_date) < years * 12:
        return 0
    if not after_retirement and account.prior_withdrawals >= max_count:
        return 0
    if account.last_withdrawal_month is not None and context.month - account.last_withdrawal_month < gap:
        return 0
    if purpose == "housing" and (
        account.nps_used_housing is True
        or (account.prior_withdrawals > 0 and account.nps_used_housing is None)
    ):
        warnings.add(f"NEEDS VERIFICATION: {account.asset.id} must qualify for a first NPS housing withdrawal.")
        return 0
    remaining_limit = account.own_contributions * rate - (account.nps_prior_partial_amount or 0)
    return min(account.balance, max(0.0, remaining_limit))


def _maturity_month(context: WithdrawalContext, asset: Asset) -> int | None:
    maturity = asset.maturity
    if maturity is not None:
        if maturity.date is not None:
            return context.plan.month_at_date(maturity.date)
        if maturity.age is not None:
            spouse = context.plan.profile.spouse
            if asset.owner == "spouse" and spouse is not None:
                return round((maturity.age - spouse.age) * 12)
            return context.plan.month_at_age(maturity.age)
    return None


def _limit(account: AccountState, context: WithdrawalContext, warnings: set[str]) -> tuple[float, float]:
    asset = account.asset
    age = _asset_age(context, asset)
    if account.balance <= EPSILON or (asset.available_age is not None and age < asset.available_age):
        return 0, 0
    if account.settled:
        return account.balance, 0
    if asset.kind == "ppf":
        return _ppf_limit(account, context, warnings), 0
    if asset.kind == "nps" and (asset.nps is None or asset.nps.tier == 1):
        return _nps_limit(account, context, warnings), 0
    if asset.kind == "epf":
        if context.event is not None:
            _rule(context, "epf.medical_advance_limit", warnings)
        return 0, 0
    if asset.kind in {"eps", "annuity", "gratuity", "insurance", "leave_encashment"}:
        return 0, 0
    if asset.kind == "real_estate":
        if context.event is not None and asset.property is not None and asset.property.emergency_sale_allowed:
            warnings.add(f"{asset.id}: enter a dated whole-property sale to model cash from the property.")
        return 0, 0
    maturity = _maturity_month(context, asset)
    if maturity is None and asset.kind in {"scss", "nsc"}:
        lock_key = "scss.lock_years" if asset.kind == "scss" else "nsc.maturity_years"
        years = _rule(context, lock_key, warnings)
        if asset.acquisition_date is not None and years is not None:
            maturity = context.plan.month_at_date(asset.acquisition_date) + round(years * 12)
        else:
            warnings.add(f"NEEDS VERIFICATION: {asset.id} requires a maturity or acquisition date.")
            return 0, 0
    if maturity is not None:
        if context.month >= maturity:
            return account.balance, 0
        if asset.kind in {"nsc", "scss"}:
            if asset.kind == "nsc":
                _rule(context, "nsc.premature_exception", warnings)
            else:
                warnings.add(f"NEEDS VERIFICATION: {asset.id} SCSS closure/interest clawback.")
            return 0, 0
        maturity_details = asset.maturity
        if maturity_details is None or not maturity_details.premature_withdrawal_allowed:
            return 0, 0
        penalty = maturity_details.premature_penalty_rate
        if asset.kind in {"fd", "rd"} and penalty is None:
            warnings.add(f"NEEDS VERIFICATION: {asset.id} premature withdrawal penalty.")
            return 0, 0
        return account.balance, asset.penalty_rate if penalty is None else penalty
    if asset.liquidity in {"locked", "illiquid"} and asset.available_age is None:
        return 0, 0
    return account.balance, asset.penalty_rate


def _key(asset: Asset) -> str:
    if asset.kind == "mutual_fund" and (asset.asset_class == "debt" or asset.subtype in {"debt", "liquid"}):
        return "debt_fund"
    return asset.kind


def _quote(account: AccountState, gross: float, penalty_rate: float, context: WithdrawalContext) -> WithdrawalLine:
    if gross == 0:
        return WithdrawalLine(account.asset.id, 0, 0, 0, 0, 0, account.balance)
    penalty = gross * penalty_rate
    exit_load = gross * account.asset.exit_load_rate
    gain = gross * (1 - account.cost_basis / account.balance) - exit_load
    tax = max(0.0, context.tax_quote(account.asset, gross, gain)) if context.tax_quote else 0.0
    return WithdrawalLine(
        account.asset.id, gross, tax, penalty, exit_load,
        gross - tax - penalty - exit_load, max(0, account.balance - gross), gain,
    )


def withdraw(accounts: list[AccountState], target: float, context: WithdrawalContext) -> WithdrawalResult:
    """Cover a net target in source order without overdrawing or bypassing lock-ins."""
    if target <= EPSILON:
        return WithdrawalResult(max(0, target), 0, 0, (), ())
    warnings: set[str] = set()
    order = context.ordered_sources
    if order is None and context.event is not None:
        order = context.event.allowed_sources
    if order is None:
        order = context.plan.strategy.withdrawal_order
    chosen = tuple(order) if isinstance(order, list) else DEFAULT_ORDER
    allows_loans = context.event is not None and "loan" in chosen
    candidates: list[tuple[float, AccountState | BorrowingFacility, float, float]] = []
    for account in accounts:
        if account.asset.id in chosen:
            priority = chosen.index(account.asset.id)
        elif _key(account.asset) in chosen:
            priority = chosen.index(_key(account.asset))
        elif isinstance(order, list):
            continue
        else:
            priority = DEFAULT_ORDER.index("other")
        cap, penalty = _limit(account, context, warnings)
        if cap <= EPSILON:
            continue
        score = float(priority)
        if order in ("auto", "tax_aware"):
            gross = min(cap, target)
            cost = 1 - _quote(account, gross, penalty, context).net / gross
            lost_growth = max(account.asset.expected_return or 0, 0)
            score = cost + (lost_growth if order == "auto" else 0)
        candidates.append((score, account, cap, penalty))
    if allows_loans:
        for facility in context.borrowing_facilities:
            if facility.available_limit <= EPSILON or facility.fee_rate >= 1:
                continue
            score = (
                float(chosen.index("loan")) if order not in ("auto", "tax_aware")
                else facility.fee_rate + max(facility.rate, 0)
            )
            candidates.append((score, facility, facility.available_limit, facility.fee_rate))
    audit: list[WithdrawalLine] = []
    loans: list[Loan] = []
    remaining = target
    for _, source, cap, penalty in sorted(candidates, key=lambda item: item[0]):
        if remaining <= EPSILON:
            break
        if isinstance(source, BorrowingFacility):
            gross = min(cap, remaining / (1 - penalty))
            source.available_limit -= gross
            rate = monthly_rate(source.rate)
            term = source.term_months
            emi = gross / term if rate == 0 else gross * rate / (1 - (1 + rate) ** -term)
            loans.append(Loan(name=source.id, outstanding=gross, rate=source.rate,
                              emi=emi, remaining_tenure=term))
            line = WithdrawalLine(source.id, gross, 0, gross * penalty, 0,
                                  gross * (1 - penalty), source.available_limit)
        else:
            maximum = _quote(source, cap, penalty, context)
            if maximum.net <= EPSILON:
                continue
            gross = cap
            if maximum.net > remaining:
                gross = brentq(lambda amount, src=source, fee=penalty, need=remaining: _quote(src, amount, fee, context).net - need,
                               0, cap, xtol=1e-9)
            line = _quote(source, gross, penalty, context)
            if context.tax_commit is not None:
                context.tax_commit(source.asset, gross, line.gain)
            ratio = line.remaining_balance / source.balance
            source.remaining_opening_lot *= ratio
            source.cost_basis *= ratio
            source.accrued_interest *= ratio
            source.taxable_balance *= ratio
            source.taxable_accrued_interest *= ratio
            source.balance = line.remaining_balance
            if source.asset.kind == "ppf" and context.event is not None:
                fy = financial_year(context.plan.date_at_month(context.month))
                source.withdrawals_by_fy[fy] = source.withdrawals_by_fy.get(fy, 0) + 1
            nps = source.asset.nps
            if source.asset.kind == "nps" and nps is not None and nps.tier == 1 and not source.settled:
                if source.prior_withdrawals == 0:
                    source.nps_used_housing = False
                if context.event is not None and context.event.permitted_purpose == "housing":
                    source.nps_used_housing = True
                source.prior_withdrawals += 1
                source.last_withdrawal_month = context.month
                source.nps_prior_partial_amount = (source.nps_prior_partial_amount or 0.0) + gross
        audit.append(line)
        remaining -= line.net
    if abs(remaining) <= EPSILON:
        remaining = 0
    return WithdrawalResult(target, target - remaining, max(0.0, remaining),
                            tuple(audit), tuple(sorted(warnings)), tuple(loans))
