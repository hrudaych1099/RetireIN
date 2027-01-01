import streamlit as st

from retirein.app.ui import init, inr_number, json_detail, notices, pct, plan_data, save

plan = init()
st.title("Assumptions and tax")
st.caption("Inflation changes future expenses, while return assumptions change account growth. Tax settings affect the income and withdrawals available to spend. Use figures you can explain and compare less favorable assumptions.")
st.caption("The tax estimate uses the Income-tax Act, 2025 for Tax Year 2026–27. Other years may use this year's rules as a forecast. Review the rule notices.")
data = plan_data(plan)
with st.form("assumptions"):
    a, b = st.columns(2)
    with a:
        for name, label in [("general_inflation", "General inflation"), ("healthcare_inflation", "Healthcare inflation"), ("education_inflation", "Education inflation"), ("equity_return", "Equity return"), ("debt_return", "Debt return")]:
            data["macro"][name] = pct(label, getattr(plan.macro, name), key=name)
    with b:
        for name, label in [("gold_return", "Gold return"), ("real_estate_return", "Property return"), ("cash_return", "Cash return")]:
            data["macro"][name] = pct(label, getattr(plan.macro, name), key=name)
        data["tax"]["regime"] = st.selectbox("Tax regime", ["new", "old", "compare"], index=["new", "old", "compare"].index(plan.tax.regime))
        data["tax"]["other_income"] = inr_number("Other annual taxable income", plan.tax.other_income, key="tax_other")
        data["tax"]["deductions"] = inr_number("Eligible annual old-regime deductions", plan.tax.deductions, key="tax_deductions")
    submitted = st.form_submit_button("Save assumptions", type="primary")
if submitted:
    save(data)
st.subheader("Advanced policy and model inputs")
st.caption("Use these only when the basic fields do not describe your situation; they can change the tax estimate or the timing of modeled cash flows.")
st.caption("Enter opening_capital_losses under tax for unused losses from prior filed returns. Enable forecast_timely_loss_returns only when assuming future loss returns are filed on time.")
advanced = json_detail("Full assumptions JSON", {k: data[k] for k in ["macro", "tax", "strategy", "simulation", "inflation_mode", "annual_inflation_step_month"]}, key="assumptions_json")
if st.button("Save advanced assumptions"):
    data.update(advanced)
    save(data)
notices()
