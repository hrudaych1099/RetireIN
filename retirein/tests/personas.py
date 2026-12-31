"""Fictional household fixtures for end-to-end evaluation."""

from datetime import date

from retirein.engine.schemas import (
    EPF,
    EPS,
    NPS,
    PPF,
    Asset,
    Emergency,
    Employment,
    Expense,
    Income,
    Loan,
    Plan,
    Profile,
    SimulationSettings,
    Spouse,
)

START = date(2026, 12, 1)


def _mix(debt: float, equity: float, sip: float, emergency: float) -> list[Asset]:
    return [
        Asset(
            id="liquid-reserve", kind="emergency_fund", current_balance=emergency,
            asset_class="cash", tax_category="interest",
        ),
        Asset(
            id="fixed-income", kind="mutual_fund", current_balance=debt,
            asset_class="debt", tax_category="debt", cost_basis=debt,
        ),
        Asset(
            id="equity-investments", kind="mutual_fund", current_balance=equity,
            contribution=sip, contribution_growth=0.04, asset_class="equity",
            tax_category="equity", cost_basis=equity * 0.75,
            acquisition_date=date(2023, 4, 1),
        ),
    ]


def _expenses(housing: float, essentials: float, health: float, optional: float) -> list[Expense]:
    return [
        Expense(category="housing", amount_today=housing),
        Expense(category="food and utilities", amount_today=essentials),
        Expense(category="healthcare", amount_today=health),
        Expense(category="discretionary and travel", amount_today=optional, essential=False),
    ]


def evaluation_personas() -> dict[str, Plan]:
    return {
        "young-salaried": Plan(
            start_date=START,
            profile=Profile(current_age=30, retirement_age=60),
            employment=Employment(gross_annual_salary=1_200_000, basic_pay=45_000, salary_growth=0.06),
            expenses=_expenses(15_000, 19_000, 3_000, 6_000),
            assets=[
                *_mix(150_000, 400_000, 29_000, 240_000),
                Asset(id="epf", kind="epf", current_balance=280_000, epf=EPF(interest_rate=0.08, service_years=6)),
                Asset(id="eps", kind="eps", eps=EPS(service_years=6)),
            ],
        ),
        "mid-career-home-loan": Plan(
            start_date=START,
            profile=Profile(
                current_age=45, retirement_age=60, marital_status="married",
                spouse=Spouse(age=43, retirement_age=58, income=700_000),
            ),
            employment=Employment(gross_annual_salary=2_400_000, basic_pay=95_000, salary_growth=0.05),
            expenses=_expenses(8_000, 45_000, 8_000, 20_000),
            assets=_mix(1_800_000, 3_000_000, 35_000, 550_000),
            loans=[Loan(name="Mortgage", outstanding=3_400_000, rate=0.085,
                        emi=37_000, remaining_tenure=144)],
            emergencies=[Emergency(name="Roof repair", age=52, amount=350_000, kind="home_repair")],
        ),
        "fire-at-45": Plan(
            start_date=START,
            profile=Profile(current_age=45, retirement_age=45),
            expenses=_expenses(14_000, 30_000, 7_500, 22_000),
            assets=[
                *_mix(5_200_000, 15_000_000, 0, 950_000),
                Asset(id="nps", kind="nps", current_balance=1_650_000, liquidity="locked",
                      nps=NPS(opening_date=date(2020, 4, 1), own_contributions=1_000_000)),
            ],
            emergencies=[Emergency(name="Unexpected care", age=70, amount=700_000,
                                   kind="medical", probability=0.25)],
        ),
        "government-pension": Plan(
            start_date=START,
            profile=Profile(current_age=56, retirement_age=60),
            employment=Employment(gross_annual_salary=1_700_000, basic_pay=83_000,
                                  da=34_000, employment_type="government"),
            expenses=_expenses(9_000, 35_000, 6_000, 14_000),
            assets=_mix(2_100_000, 2_800_000, 25_000, 600_000),
            incomes=[Income(name="Entered pension", kind="ops", monthly_amount=64_000,
                            start_age=60, growth_rate=0.05)],
        ),
        "self-employed": Plan(
            start_date=START,
            profile=Profile(current_age=40, retirement_age=62),
            employment=Employment(gross_annual_salary=1_800_000, employment_type="self_employed"),
            expenses=_expenses(18_000, 33_000, 6_500, 15_000),
            assets=[
                *_mix(650_000, 1_900_000, 42_000, 600_000),
                Asset(
                    id="ppf", kind="ppf", current_balance=510_000, liquidity="locked",
                    ppf=PPF(opening_year=2019, annual_deposit=90_000, extension_blocks=1,
                            extend_with_contributions=True, interest_rate=0.07),
                ),
            ],
        ),
    }


BENCHMARK_SETTINGS = SimulationSettings(paths=10_000, seed=20261231)
