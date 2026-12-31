"""Readable model notes and rule provenance in the app."""

import streamlit as st

from retirein.app.ui import init, notices
from retirein.engine.rules_loader import load_rules

init()
st.title("Methods, formulas and rules")
st.write("The monthly engine stores balances and cash flows in nominal rupees. Real values divide nominal amounts by the price index for the same month.")
st.subheader("Monthly return and inflation")
st.latex(r"r_m = (1+r_a)^{1/12} - 1")
st.latex(r"\mathrm{real\ value}_t = \frac{\mathrm{nominal\ value}_t}{\mathrm{price\ index}_t}")
st.subheader("Accumulation")
st.latex(r"B_{t+1} = B_t(1+r_m)+C_t \quad \text{(end-of-month deposit)}")
st.latex(r"B_{t+1} = (B_t+C_t)(1+r_m) \quad \text{(start-of-month deposit)}")
st.subheader("Required retirement corpus")
st.latex(r"\mathrm{need}_t = \max(0,\mathrm{spending}_t-\mathrm{modeled\ net\ income}_t)")
st.latex(r"\mathrm{required\ corpus} = \sum_{t=R}^{H} \frac{\mathrm{need}_t}{(1+r_m)^{t-R}}")
st.write("Funded ratio compares projected corpus with required corpus. The monthly cash check follows account access and the selected spending strategy. A funded plan can still show a cash gap.")
st.write("Quick Start excludes investment tax. Advanced tax and benefits remain estimates. Enter confirmed benefits and account access terms, especially for EPF, NPS, gratuity, fixed-income products and property. The risk simulation and withdrawal-rate grid use pooled assets.")
st.subheader("Rule catalogue")
rules = load_rules()
st.caption(f"Version: {rules.version}")
for entry in rules.entries:
    with st.expander(f"{entry.key} · {entry.status}"):
        st.write(f"Effective from {entry.effective_from}; verified {entry.last_verified or 'not verified'}. {entry.note}")
        if entry.source_url and entry.source_url.startswith("https://"):
            st.link_button("Source", entry.source_url)
        elif entry.source_url:
            st.caption(f"Repository source: {entry.source_url}")
notices()
