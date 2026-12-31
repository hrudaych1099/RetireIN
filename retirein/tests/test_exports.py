from io import BytesIO

from openpyxl import load_workbook

from retirein.app.components.exports import excel_report, pdf_report


def test_workbook_preserves_plan_data_and_literal_text():
    # Catches: Export treats user text as an Excel formula or drops real balances and assumptions.
    contents = excel_report(
        {"Funded ratio": 0.94, "User label": "=literal"},
        [(0, 700_000, 700_000), (1, 690_000, 688_000)],
        '{"rule_version":"test"}',
        ["NEEDS VERIFICATION: sample"],
    )
    workbook = load_workbook(BytesIO(contents))
    assert workbook["Summary"]["B3"].data_type == "s"
    assert workbook["Assumptions JSON"]["B2"].value == '{"rule_version":"test"}'
    assert workbook["Corpus path"]["C3"].value == 688_000


def test_pdf_serializes_a_zero_corpus_chart():
    # Catches: A flat zero-corpus series produces invalid chart bounds and prevents the PDF export.
    contents = pdf_report(
        {"Required corpus": "₹5,00,000"},
        [(120, 0, 0), (121, 0, 0)],
        {"Public rule version": "2026"},
        ["NEEDS VERIFICATION: sample"],
    )
    assert contents.startswith(b"%PDF-")
    assert contents.rstrip().endswith(b"%%EOF")
