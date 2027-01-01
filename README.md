# RetireIN

RetireIN is a Streamlit retirement-planning application for Indian individuals and households. It models monthly cash flows in Indian rupees, separates nominal and inflation-adjusted values, and records the assumptions and rules used to produce each result.

> **Important:** RetireIN is an educational scenario-planning tool. It is not investment, tax, legal, insurance, or pension advice. Verify decisions and statutory entitlements with the relevant provider and a qualified professional.

## What it does

- Builds a household plan from income, expenses, goals, assets, pensions, loans, insurance, and planned emergencies.
- Projects accumulation up to retirement and retirement income after retirement.
- Models common Indian schemes and rules, including EPF, PPF, NPS, SCSS, NSC, and related tax assumptions where supported by the configured rules.
- Compares withdrawal strategies, assumptions, and scenarios.
- Runs emergency-funding, sensitivity, and Monte Carlo risk analysis.
- Shows cash shortfalls, essential shortfalls, funded ratio, audit entries, and rule-verification warnings.
- Exports a plan/report and supports JSON import and export through a validated Pydantic input contract.

## Application areas

The Streamlit app is organised into these sections:

1. Profile and income
2. Expenses and goals
3. Assets and glide path
4. Assumptions and tax
5. Accumulation
6. Retirement income
7. Emergency
8. Risk
9. Report
10. Methods and references

## Run locally

Requirements:

- Python 3.11 or later
- A Windows, macOS, or Linux environment

From the repository root, create an environment and install the project:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
```

Start the application:

```powershell
.venv\Scripts\python -m streamlit run retirein/app/Home.py
```

On macOS or Linux, use `.venv/bin/python` in place of `.venv\Scripts\python`.

The application opens in a browser, normally at `http://localhost:8501`.

## Verify the project

Run the test suite and quality checks from the repository root:

```powershell
python -m pytest -q
python -m ruff check retirein
python -m mypy
```

The tests are under [`retirein/tests`](retirein/tests), and the core calculation engine is under [`retirein/engine`](retirein/engine).

## Documentation

- [User guide](retirein/docs/user_guide.md) — workflow, results, exports, and known limitations
- [Formulas and engine contracts](retirein/docs/formulas.md) — calculation definitions and interfaces
- [Assumptions and scope](retirein/docs/assumptions.md) — model boundaries and assumptions
- [Project audit](retirein/docs/Project_Report.md) — implementation status, open items, and verification register
- [Persona result data](retirein/docs/persona_results.json) — example result data used by the project

## Privacy and responsible use

Plans and exported reports can contain sensitive personal and financial information. Keep exports local unless you have reviewed the destination and removed data that should not be shared. The application is designed for local scenario planning; any hosted deployment requires its own privacy, access-control, data-retention, and regulatory review.

Before relying on a result:

1. Read every `NEEDS VERIFICATION` warning.
2. Confirm tax-year, scheme, pension, and benefit rules against current official sources.
3. Check the monthly cash-flow result, not only the projected or required corpus.
4. Re-run the plan when dates, income, expenses, rules, or assumptions change.

## Rules and maintenance

Statutory and macroeconomic inputs are versioned in [`retirein/rules`](retirein/rules). They are assumptions/configuration for the model and should be reviewed before each tax year or whenever applicable rules change. See the [release limitations](retirein/docs/user_guide.md#release-limitations) and the project audit for known gaps.

## License

This project is licensed under the [MIT License](LICENSE).

## AI Disclosure

Portions of this codebase, documentation, and UI were developed with the assistance of AI coding tools. All financial models, tax/scheme rules, and outputs should be independently verified against official sources before relying on them for financial decisions.
