import streamlit as st

from retirein.app.ui import (
    clean_rows,
    editor,
    init,
    inr_number,
    json_detail,
    notices,
    pct,
    plan_data,
    save,
)

plan = init()
st.title("Profile and income")
data = plan_data(plan)
with st.form("profile"):
    a, b, c = st.columns(3)
    with a:
        data["profile"]["name"] = st.text_input("Name (optional)", plan.profile.name or "") or None
        use_dob = st.checkbox("Use date of birth", value=plan.profile.date_of_birth is not None)
        if use_dob:
            data["profile"]["date_of_birth"] = st.date_input("Date of birth", value=plan.profile.date_of_birth).isoformat() if plan.profile.date_of_birth else st.date_input("Date of birth").isoformat()
            data["profile"]["current_age"] = None
        else:
            data["profile"]["current_age"] = st.number_input("Current age", 0.0, 130.0, float(plan.current_age))
            data["profile"]["date_of_birth"] = None
        data["profile"]["retirement_age"] = st.number_input("Retirement age", 0.0, 130.0, float(plan.profile.retirement_age))
        data["profile"]["planning_horizon_age"] = st.number_input("Plan through age", 0.0, 130.0, float(plan.profile.planning_horizon_age))
    with b:
        data["employment"]["gross_annual_salary"] = inr_number("Annual salary", plan.employment.gross_annual_salary, key="salary")
        data["employment"]["basic_pay"] = inr_number("Monthly basic pay", plan.employment.basic_pay, key="basic")
        data["employment"]["da"] = inr_number("Monthly DA", plan.employment.da, key="da")
        data["employment"]["salary_growth"] = pct("Salary growth", plan.employment.salary_growth, key="salary_growth")
        data["employment"]["employment_type"] = st.selectbox("Employment", ["private", "government", "self_employed"], index=["private", "government", "self_employed"].index(plan.employment.employment_type))
    with c:
        data["profile"]["resident_status"] = st.selectbox("Tax residence", ["resident", "nri"], index=["resident", "nri"].index(plan.profile.resident_status))
        data["profile"]["marital_status"] = st.selectbox("Household status", ["single", "married", "partnered", "divorced", "widowed"], index=["single", "married", "partnered", "divorced", "widowed"].index(plan.profile.marital_status))
        data["profile"]["spouse"] = json_detail("Spouse details (JSON)", data["profile"]["spouse"], key="spouse_json")
    submitted = st.form_submit_button("Save profile", type="primary")
if submitted:
    save(data)
st.subheader("Pensions and other income")
st.caption("For an employer family pension payable after the employee's death, add a family_pension row owned by the recipient.")
columns = ["name", "kind", "monthly_amount", "start_age", "end_age", "growth_rate", "owner", "survivor_ratio", "tax_category"]
frame = editor("Income", data["incomes"], columns, key="incomes_editor", help="Amounts are monthly ₹. Growth and survivor ratio are decimal fractions, for example 0.05 for 5%.")
if st.button("Save incomes"):
    data["incomes"] = clean_rows(frame)
    save(data)
notices()
