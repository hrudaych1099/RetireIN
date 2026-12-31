import streamlit as st

from retirein.app.ui import (
    clean_rows,
    editor,
    init,
    json_detail,
    notices,
    plan_data,
    save,
)

plan = init()
st.title("Assets and glide path")
st.caption("Amounts are ₹. Returns and growth are decimal fractions. Give each account a unique ID; scheme details can be entered in the JSON editor below.")
st.caption("For earlier NPS Tier I withdrawals, enter the count, last date and total amount withdrawn in the NPS account details. Confirm whether a housing withdrawal has been used.")
st.caption('For government NPS or an uncertain exit before 60, enter exit_route as "normal", "premature" or "defer" in NPS details after confirming eligibility. Use all_citizen only for the standard non-employment-linked account. The model uses the owner’s retirement month for an exit.')
st.caption("For an ordinary covered gratuity estimate, enter statutory monthly wages in last_basic_da and qualifying service. For government, fixed-term or employer-specific benefits, enter the confirmed expected_amount and tax details.")
st.caption("For capital gains, enter each purchase lot as a separate account with its acquisition date and cost. Use capital_gains in account details for the tax treatment and any eligible January 2018 value. Enter future contributions separately.")
st.caption("For a scheduled property sale, enter any applicable stamp-duty value and indexed cost in property details. Use leave_encashment for the employer's qualifying leave value and ten-month average, or its government retirement classification.")
data = plan_data(plan)
columns = ["id", "name", "kind", "current_balance", "contribution", "contribution_frequency", "contribution_growth", "expected_return", "asset_class", "liquidity", "tax_category", "cost_basis", "owner"]
frame = editor("Accounts", data["assets"], columns, key="assets_editor")
glide = editor("Glide path", data["glide_path"], ["age", "equity_share"], key="glide_editor", help="Equity share is a fraction from 0 to 1. Ages must increase.")
data["contribution_timing"] = st.selectbox("Contribution timing", ["end", "start"], index=["end", "start"].index(plan.contribution_timing))
data["assets"] = json_detail("Account scheme details (advanced JSON)", data["assets"], key="asset_json")
if st.button("Save accounts and glide path", type="primary"):
    simple = clean_rows(frame)
    full = {row["id"]: row for row in data["assets"] if "id" in row}
    data["assets"] = [{**full.get(row.get("id"), {}), **row} for row in simple]
    data["glide_path"] = clean_rows(glide)
    save(data)
notices()
