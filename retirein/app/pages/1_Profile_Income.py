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
st.caption("Ages set when earnings stop and how long the household plan runs. Set retirement age to current age to test retiring now; enter salary when the person will keep working.")
data = plan_data(plan)
include_spouse = st.checkbox("Include spouse in this plan", value=plan.profile.spouse is not None)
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
    if include_spouse:
        st.subheader("Spouse")
        st.caption("The spouse's age, salary, and retirement age let the plan count their earnings while they work and continue the household projection through their planning age.")
        spouse = data["profile"]["spouse"] or {}
        spouse_a, spouse_b, spouse_c = st.columns(3)
        with spouse_a:
            spouse["name"] = st.text_input("Spouse name (optional)", spouse.get("name") or "") or None
            spouse["age"] = st.number_input("Spouse current age", 0.0, 130.0, float(spouse.get("age", plan.current_age)))
        with spouse_b:
            spouse["income"] = inr_number("Spouse gross annual salary", spouse.get("income", 0), key="spouse_income")
            spouse["retirement_age"] = st.number_input("Spouse retirement age", 0.0, 130.0, float(spouse.get("retirement_age", max(60, spouse["age"]))))
        with spouse_c:
            spouse["horizon_age"] = st.number_input("Plan through spouse age", 0.0, 130.0, float(spouse.get("horizon_age", 95)))
        data["profile"]["spouse"] = spouse
        st.caption("Add the spouse's pension in the income section below. Salary continues until their retirement age.")
    else:
        data["profile"]["spouse"] = None
    submitted = st.form_submit_button("Save profile", type="primary")
if submitted and save(data):
    st.rerun()
st.subheader("Pensions and other income")
st.caption("Add recurring income the household can use after retirement. The recipient, monthly amount, and start age determine when it helps cover expenses; add an end age if payments stop.")
income_options = [None, *range(len(plan.incomes))]
chosen_income = st.selectbox("Income to edit", income_options, format_func=lambda index: "Add income" if index is None else f"{plan.incomes[index].name} ({plan.incomes[index].owner})")
entry = data["incomes"][chosen_income] if chosen_income is not None else {}
income_key = f"income_{chosen_income}"
with st.form("income_form", clear_on_submit=True):
    name = st.text_input("Income name", entry.get("name", ""), key=f"{income_key}_name", placeholder="e.g. Father's pension")
    a, b, c = st.columns(3)
    with a:
        kind = st.selectbox("Income type", ["pension", "eps", "ops", "ups", "family_pension", "annuity", "rent", "part_time", "other"],
                            index=["pension", "eps", "ops", "ups", "family_pension", "annuity", "rent", "part_time", "other"].index(entry.get("kind", "pension")), key=f"{income_key}_kind")
        amount = inr_number("Monthly amount", entry.get("monthly_amount", 0), key=f"{income_key}_amount")
    with b:
        owner = st.selectbox("Who receives it?", ["primary", "spouse"], index=["primary", "spouse"].index(entry.get("owner", "primary")),
                             format_func=lambda value: "Primary person" if value == "primary" else "Spouse", key=f"{income_key}_owner")
        start_age = st.number_input("Recipient's age when income starts", 0.0, 130.0, float(entry.get("start_age") or (plan.profile.spouse.retirement_age if owner == "spouse" and plan.profile.spouse else plan.profile.retirement_age)), key=f"{income_key}_start")
    with c:
        end_age = st.number_input("Recipient's age when income ends (optional)", 0.0, 130.0, float(entry.get("end_age") or 0), key=f"{income_key}_end",
                                  help="Leave at 0 if it continues for life or has no known end age.")
        growth = pct("Annual income increase", float(entry.get("growth_rate", 0)), key=f"{income_key}_growth")
    saved_income = st.form_submit_button("Save income", type="primary")
if saved_income:
    if not name.strip():
        st.error("Enter a name for this income.")
    else:
        updated = {**entry, "name": name.strip(), "kind": kind, "monthly_amount": amount,
                   "owner": owner, "start_age": start_age, "end_age": end_age or None, "growth_rate": growth}
        if chosen_income is None:
            data["incomes"].append(updated)
        else:
            data["incomes"][chosen_income] = updated
        if save(data):
            st.rerun()
if chosen_income is not None and st.button("Remove selected income"):
    data["incomes"].pop(chosen_income)
    if save(data):
        st.rerun()
with st.expander("Advanced income fields and table"):
    st.caption("Use this for survivor shares, tax categories, and income with special rules. Rates and survivor shares are decimal fractions.")
    columns = ["name", "kind", "monthly_amount", "start_age", "end_age", "growth_rate", "owner", "survivor_ratio", "tax_category"]
    frame = editor("Income", data["incomes"], columns, key="incomes_editor")
    if st.button("Save advanced incomes"):
        data["incomes"] = clean_rows(frame)
        if save(data):
            st.rerun()
with st.expander("Advanced spouse details"):
    st.caption("Use this for a death age, survivor expense ratio, or nested spouse assets.")
    data["profile"]["spouse"] = json_detail("Spouse JSON", data["profile"]["spouse"], key="spouse_json")
    if st.button("Save advanced spouse details") and save(data):
        st.rerun()
notices()
