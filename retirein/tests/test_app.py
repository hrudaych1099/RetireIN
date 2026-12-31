"""Smoke test the default browser pages and preserve editor input values."""

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from retirein.app.ui import clean_rows

APP = Path(__file__).resolve().parents[1] / "app"
PAGES = (APP / "Home.py", *sorted((APP / "pages").glob("*.py")))


@pytest.mark.parametrize("page", PAGES, ids=lambda path: path.name)
def test_page_renders(page: Path) -> None:
    # Catches: A registered page raises during navigation or silently loads the overview instead.
    app = AppTest.from_file(str(APP / "Home.py")).run(timeout=120)
    if page.name != "Home.py":
        app.switch_page(page.relative_to(APP).as_posix()).run(timeout=120)
    assert not app.exception, [str(issue.message) for issue in app.exception]
    assert not app.error, [issue.value for issue in app.error]
    assert app.title[0].value == "RetireIN" if page.name == "Home.py" else app.title[0].value != "RetireIN"


def test_array_like_editor_cells_survive_cleanup() -> None:
    # Catches: Editor cleanup treats a list of permitted withdrawal sources as a scalar missing value.
    rows = clean_rows(pd.DataFrame([{"name": "Medical", "allowed_sources": ["reserve", "cash"]}]))
    assert rows == [{"name": "Medical", "allowed_sources": ["reserve", "cash"]}]
