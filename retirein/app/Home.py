"""RetireIN application entry point."""

import sys
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import streamlit as st

st.set_page_config(page_title="RetireIN", page_icon=":material/account_balance:", layout="wide")

pages = [
    st.Page(str(Path(__file__).parent / "app_pages" / "overview.py"), title="Overview", icon=":material/dashboard:", default=True, help="Review the projected retirement outcome and quick-start assumptions."),
    st.Page(str(Path(__file__).parent / "pages" / "1_Profile_Income.py"), title="Profile and income", icon=":material/person:", help="Set ages, earnings, pensions, and other income."),
    st.Page(str(Path(__file__).parent / "pages" / "2_Expenses_Goals.py"), title="Expenses and goals", icon=":material/flag:", help="Model essential spending and one-time goals."),
    st.Page(str(Path(__file__).parent / "pages" / "3_Assets_Glide.py"), title="Assets and glide path", icon=":material/account_balance_wallet:", help="Enter accounts, contributions, and allocation changes."),
    st.Page(str(Path(__file__).parent / "pages" / "4_Assumptions_Tax.py"), title="Assumptions and tax", icon=":material/tune:", help="Review macroeconomic and tax assumptions."),
    st.Page(str(Path(__file__).parent / "pages" / "5_Accumulation.py"), title="Accumulation", icon=":material/trending_up:", help="Inspect the projected path to retirement."),
    st.Page(str(Path(__file__).parent / "pages" / "6_Retirement_Income.py"), title="Retirement income", icon=":material/payments:", help="Review retirement cash flows and taxes."),
    st.Page(str(Path(__file__).parent / "pages" / "7_Emergency.py"), title="Emergency", icon=":material/health_and_safety:", help="Test emergency funding and liquidity."),
    st.Page(str(Path(__file__).parent / "pages" / "8_Risk.py"), title="Risk", icon=":material/analytics:", help="Run Monte Carlo and sensitivity analysis."),
    st.Page(str(Path(__file__).parent / "pages" / "9_Report.py"), title="Report", icon=":material/description:", help="Download a summary report of the current plan."),
    st.Page(str(Path(__file__).parent / "pages" / "10_Methods.py"), title="Methods", url_path="Methods", icon=":material/menu_book:", help="Read formulas, assumptions, and rule provenance."),
]

st.navigation({"Plan": pages[:5], "Analysis": pages[5:10], "Reference": pages[10:]}).run()
