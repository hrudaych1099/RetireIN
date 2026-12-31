# RetireIN user guide

## Build a plan

1. Set the plan month, current age or birth date, retirement age and planning horizon. Add a spouse only if household projections need one.
2. Enter monthly expenses and one-off goals. Mark the portion that must be met as essential. Use start and end ages for expenses that only apply during part of retirement.
3. Add each investment account with its owner, current balance, contributions, return assumption, tax category and cost basis. For EPF, PPF and NPS, fill the scheme details you know. The engine reports missing details that affect access or tax.
4. Enter pensions, annuities, rent and other income. Set start and end ages and any survivor share. Enter loans, insurance cover and planned emergencies.
5. Choose a withdrawal strategy, tax regime, inflation and return assumptions. Run the base projection, then compare scenarios and risk results if available.

## Read the results

`Projected corpus` is the sum of modeled account values at retirement. `Required corpus` is a discounted estimate of future net spending need. The funded ratio compares these two amounts. The monthly retirement result is a stricter cash test: it follows scheme access limits, income, tax, emergencies and the selected withdrawal policy. A positive funded ratio does not guarantee that every monthly cash need is covered.

The balance chart shows nominal stocks unless labeled real. Gross withdrawals include amounts used for tax, exit loads and penalties. Net withdrawals are spendable cash. The income series shows gross modeled income, and net income is after estimated tax. Shortfalls are unmet cash needs. Essential shortfalls isolate the essential portion. Audit entries show where withdrawals or scheme transfers came from.

## Review warnings

Read `NEEDS VERIFICATION` messages before relying on a plan. Common causes include a missing scheme opening date or service history, a rule without verified coverage, missing cost basis, or tax years beyond verified policy coverage. An annuity payout rate is an entered assumption rather than a market quote. See [assumptions.md](assumptions.md) for calculation boundaries and [formulas.md](formulas.md) for strategy formulas.

Exported plans can include personal financial data. Review the file before sharing it. Recheck the plan when tax rules, scheme rules, income, costs or retirement dates change.

## Release limitations

This release supports personal scenario planning on a local computer. Use the monthly cash-flow result to check the plan before interpreting the funded ratio or the simulated percentage. See the [full audit backlog](Project_Report.md#9-what-is-missing-and-not-yet-implemented) and [verification register](Project_Report.md#11-needs_verification-register) for each open item and its evidence.

- **Tax and settlement.** Quick Start excludes investment tax. Advanced tax is an estimate using dated policies and forecast fallbacks. It omits filing, TDS and advance-tax reconciliation, a complete historical tax policy and several deduction, eligibility and surcharge cases. Enter investment lots separately. Broker reconciliation, STT, complex property and unquoted-equity valuation, statutory reinvestment relief, deferred property losses, REIT/InvIT distributions and cross-border treatment require a separate CA calculation. Enter confirmed EPF eligibility and gross and net settlement amounts. Have a CA validate gratuity, leave, pension or other settlement figures where they drive the plan.
- **Pensions and benefits.** Use EPFO, employer, pension-office or insurer figures for EPS service adjustments, higher pension, legacy and survivor benefits, UPS/OPS, state pension, fixed-term or special gratuity, commutation, EDLI and insurance payouts. EPF interest, service, trusts and advances have unresolved cases. Enter a confirmed NPS route and check annuity eligibility with the provider. The app does not schedule deferred NPS exits, systematic withdrawals, special or survivor exits or calculate the Tier II Tax Saver lock. Supply contractual dates and restrictions.
- **Fixed income, property and household.** PPF, SCSS, NSC/KVP, POMIS, floating-rate and bank/corporate deposits have incomplete coupon, reinvestment and early-exit mechanics. Enter actual terms and keep uncertain cash outside the spending reserve. The planner does not model a linked downsizing purchase, reverse mortgage, comprehensive insurance or long-term care coverage, statutory nomination and succession, or scheme-specific APY, PM-SYM, Vatsalya and SSY eligibility. Use confirmed recurring payments or expenses as separate plan entries where available.
- **Risk and timing.** Stochastic projections and the withdrawal-rate grid largely pool assets and simplify taxes, legal access, loan terms, pension timing and household longevity. Defaults are illustrative. The deterministic plan checks modeled shortfalls, with incomplete working-year income and cash budgeting. Age searches can miss short feasible windows between checkpoints. Solver results depend on search bounds, dates and strategy. Stress-test key dates and cash needs separately.
- **Privacy and release scope.** Keep sensitive exports local. Hosted retention, residency, privacy duties and regulatory classification require a separate deployment review by counsel and, where relevant, a SEBI RIA. Mobile and senior accessibility have no independent user testing. The figures support scenario comparison. Use a CA and the relevant scheme administrator for filing, entitlement or withdrawal decisions.

## Input contract

`Plan` is the Pydantic v2 boundary. Its JSON includes a schema version, planning month, household data, all model inputs and the simulation configuration. Export with `plan.model_dump_json()` and restore with `Plan.model_validate_json(payload)`. The import rejects unknown fields, infinite amounts, negative account balances and invalid windows. When clients edit values programmatically, pass the complete edited document through validation before simulating it.

Rates are decimals and amounts are raw Indian rupees. Pay components and VPF are monthly amounts. Salary is annual. Expenses and insurance premiums use monthly amounts. Each account contribution includes a monthly or annual frequency. An omitted return uses the relevant model or scheme input. An omitted asset cost basis is unknown and may affect tax results.

Age-based events fall in a calendar month. Dates supplied with a day inside the month normalize to its first day for the monthly grid. A February 29 birth uses the February birth month. Expense and income windows are start-inclusive and end-exclusive. An expense step sets a replacement amount in today's rupees at its specified age. The spending curve uses multipliers and the glide path uses equity fractions.

The correlation matrix uses equity, debt, gold, real estate and cash in that order, with the optional sixth row and column for inflation. Positive semidefinite matrices are valid and can represent perfectly correlated drivers. The stochastic implementation must choose a factorization that supports those cases.

An account uses `kind` to choose its scheme details. Accounts inside the spouse's profile are assigned to the spouse for household projections. Choose unique IDs across both people's accounts. Optional scheme inputs remain absent so the rules engine can flag omitted information or use a sourced value. The schema checks structural consistency. The applicable rule configuration determines statutory eligibility, permitted withdrawals and caps.

An assumptions snapshot contains the validated input document, rule version, seed, scenario and warnings. It can contain personal information that the user entered. It is part of the user's local export and should be shared only with the intended audience.
