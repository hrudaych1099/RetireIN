# RetireIN

RetireIN is a Streamlit retirement planning tool for Indian individuals and households. It uses a monthly INR model, keeps nominal and inflation-adjusted values, and includes versioned rules and assumptions in the result record.

**Educational tool, not investment, tax, or legal advice.**

## Run locally

Install Python 3.11 or later and run these commands from the repository root.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m streamlit run retirein/app/Home.py --server.address 127.0.0.1
```

On macOS or Linux use `.venv/bin/python`. This release targets local personal use. Profiles stay in session memory and can be downloaded and re-imported as JSON. Downloads can contain sensitive personal and financial information. Review the [release limitations](retirein/docs/user_guide.md#release-limitations) before using the results.

## Deploy on Streamlit Community Cloud

Hosted deployment requires a separate privacy, access and regulatory review. The local release was tested with Streamlit 1.69. The navigation tooltips require Streamlit 1.67 or later. [Streamlit 2026 release notes](https://docs.streamlit.io/develop/quick-reference/release-notes/2026#version-1670)

## Verify

```powershell
python -m pytest -q
python -m ruff check retirein
python -m mypy
```

- [Formulas and engine contracts](retirein/docs/formulas.md)
- [Assumptions](retirein/docs/assumptions.md)
- [User guide and JSON input contract](retirein/docs/user_guide.md)
- [Five persona result data](retirein/docs/persona_results.json)

## Annual rule review

- Refresh the tax-year slabs, deduction and rebate rules, age bands, surcharge and cess. Check marginal relief, special gains rates, effective dates and thresholds for each asset class.
- Verify EPF interest after notification, wage and taxable-interest thresholds, advance eligibility and EPS pension terms. Check the employee's coverage and contribution history.
- Review the latest small-savings circular for PPF, SCSS, NSC and deposit rates. Confirm maturities, cap changes, residency eligibility and early-exit mechanics.
- Check PFRDA exit, annuity, withdrawal eligibility and limits against the current sector-specific tables. Confirm tax exemptions separately with the Income Tax Department.
- Review gratuity, leave encashment, rental and pension tax treatment. Record the source, effective date, verification date and affected fixture for each change.
- Refresh data source and licence details for any supplied historical or mortality data. Treat planning return and inflation presets as assumptions.
