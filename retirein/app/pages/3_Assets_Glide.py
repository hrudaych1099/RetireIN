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
st.title("Assets and glide path")
st.caption("Accounts supply the money available to spend or invest. Enter each current balance, owner, and ongoing deposit so the plan can project what is available when work ends.")
data = plan_data(plan)

account_options = [None, *range(len(plan.assets))]
chosen_account = st.selectbox("Account to edit", account_options,
                              format_func=lambda index: "Add an account" if index is None else f"{plan.assets[index].name or plan.assets[index].id} ({plan.assets[index].owner})")
account = data["assets"][chosen_account] if chosen_account is not None else {}
account_key = f"account_{chosen_account}"
st.caption("Account type and investment mix set how the balance is projected. Regular deposits add to savings while working; tax treatment and account access affect what can be spent.")
kinds = [
    "cash", "emergency_fund", "mutual_fund", "equity", "fd", "rd", "epf", "eps",
    "ppf", "nps", "scss", "nsc", "kvp", "small_savings", "gold", "real_estate",
    "gratuity", "annuity", "insurance", "leave_encashment", "other",
]
tax_categories = [
    "exempt", "slab", "salary", "interest", "equity", "debt", "other_gains",
    "rent", "pension", "annuity", "epf_interest", "nps", "gratuity", "other",
]
with st.form("account_form", clear_on_submit=True):
    a, b = st.columns(2)
    with a:
        name = st.text_input("Account name", account.get("name", ""), key=f"{account_key}_name",
                             placeholder="e.g. Bank savings or mutual fund")
        kind = st.selectbox("Account type", kinds,
                            index=kinds.index(account.get("kind", "cash")) if account.get("kind", "cash") in kinds else kinds.index("other"),
                            format_func=lambda value: value.replace("_", " ").upper() if value in {"fd", "rd", "epf", "ppf", "nps"} else value.replace("_", " ").title(),
                            key=f"{account_key}_kind")
        owner = st.selectbox("Account holder", ["primary", "spouse"],
                             index=["primary", "spouse"].index(account.get("owner", "primary")),
                             format_func=lambda value: "Primary person" if value == "primary" else "Spouse",
                             key=f"{account_key}_owner")
        asset_classes = ["equity", "debt", "gold", "real_estate", "cash"]
        asset_class = st.selectbox("Investment mix", asset_classes,
                                   index=asset_classes.index(account["asset_class"]) if account.get("asset_class") in asset_classes else None,
                                   format_func=lambda value: value.replace("_", " ").title(),
                                   placeholder="Choose what this account holds", key=f"{account_key}_class")
        balance = inr_number("Current balance", account.get("current_balance", 0), key=f"{account_key}_balance")
    with b:
        contribution = inr_number("Regular deposit", account.get("contribution", 0), key=f"{account_key}_contribution")
        frequency = st.selectbox("Deposit frequency", ["monthly", "annual"],
                                  index=["monthly", "annual"].index(account.get("contribution_frequency", "monthly")),
                                  key=f"{account_key}_frequency")
        custom_return = st.checkbox("Use a return specific to this account", value=account.get("expected_return") is not None,
                                    key=f"{account_key}_custom_return")
        return_input = pct("Expected annual return", account.get("expected_return") or plan.macro.debt_return,
                           key=f"{account_key}_return")
        tax_category = st.selectbox("Tax treatment (required)", tax_categories,
                                    index=tax_categories.index(account["tax_category"]) if account.get("tax_category") in tax_categories else None,
                                    format_func=lambda value: value.replace("_", " ").title(), key=f"{account_key}_tax",
                                    placeholder="Choose the account's tax treatment",
                                    help="Choose the treatment applicable to this account. Verify it before using the tax estimate.")
    saved_account = st.form_submit_button("Save account", type="primary")
if saved_account:
    if not name.strip():
        st.error("Enter a name for this account.")
    elif asset_class is None:
        st.error("Choose an investment mix for this account.")
    elif tax_category is None:
        st.error("Choose a tax treatment for this account.")
    else:
        existing_ids = {item.id for item in plan.household_assets}
        number = 1
        while f"account-{number}" in existing_ids:
            number += 1
        account_id = account.get("id", f"account-{number}")
        updated = {**account, "id": account_id, "name": name.strip(), "kind": kind, "owner": owner,
                   "asset_class": asset_class,
                   "current_balance": balance, "contribution": contribution, "contribution_frequency": frequency,
                   "expected_return": return_input if custom_return else None, "tax_category": tax_category}
        if chosen_account is None:
            data["assets"].append(updated)
        else:
            data["assets"][chosen_account] = updated
        if save(data):
            st.rerun()
if chosen_account is not None and st.button("Remove selected account"):
    data["assets"].pop(chosen_account)
    if save(data):
        st.rerun()
st.caption("EPF, PPF, NPS, property, and tax lots may need additional details below. Review the notices before relying on a result.")

with st.expander("Advanced account and glide-path settings"):
    st.caption("Use account details when access dates, scheme rules, or tax basis affect spendable cash. The glide path changes the planned equity share by age; contribution timing sets when deposits enter the projection.")
    st.caption("Amounts are ₹. Rates and shares in these tables are decimal fractions. Account IDs must be unique.")
    st.caption("For earlier NPS Tier I withdrawals, enter the count, last date and total amount withdrawn in the NPS account details. Confirm whether a housing withdrawal has been used.")
    st.caption('For government NPS or an uncertain exit before 60, enter exit_route as "normal", "premature" or "defer" in NPS details after confirming eligibility. Use all_citizen only for the standard non-employment-linked account. The model uses the owner’s retirement month for an exit.')
    st.caption("For an ordinary covered gratuity estimate, enter statutory monthly wages in last_basic_da and qualifying service. For government, fixed-term or employer-specific benefits, enter the confirmed expected_amount and tax details.")
    st.caption("For capital gains, enter each purchase lot as a separate account with its acquisition date and cost. Use capital_gains in account details for the tax treatment and any eligible January 2018 value. Enter future contributions separately.")
    st.caption("For a scheduled property sale, enter any applicable stamp-duty value and indexed cost in property details. Use leave_encashment for the employer's qualifying leave value and ten-month average, or its government retirement classification.")
    columns = ["id", "name", "kind", "current_balance", "contribution", "contribution_frequency", "contribution_growth", "expected_return", "asset_class", "liquidity", "tax_category", "cost_basis", "owner"]
    frame = editor("Accounts", data["assets"], columns, key="assets_editor")
    glide = editor("Glide path", data["glide_path"], ["age", "equity_share"], key="glide_editor",
                   help="Equity share is a fraction from 0 to 1. Ages must increase.")
    data["contribution_timing"] = st.selectbox("Contribution timing", ["end", "start"],
                                               index=["end", "start"].index(plan.contribution_timing))
    data["assets"] = json_detail("Account scheme details (advanced JSON)", data["assets"], key="asset_json")
    if st.button("Save advanced accounts and glide path"):
        simple = clean_rows(frame)
        full = {row["id"]: row for row in data["assets"] if "id" in row}
        data["assets"] = [{**full.get(row.get("id"), {}), **row} for row in simple]
        data["glide_path"] = clean_rows(glide)
        if save(data):
            st.rerun()
notices()
