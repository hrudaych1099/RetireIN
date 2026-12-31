"""In-memory PDF and Excel builds for the report page."""

from collections.abc import Mapping, Sequence
from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.styles import Font, PatternFill
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DISCLAIMER = "Educational tool, not investment, tax, or legal advice."
HEADERS = ("Month from plan start", "Nominal corpus (INR)", "Real corpus (INR)")


def _literal(value: str) -> str:
    return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def _record(sheet, rows: Sequence[Sequence[float | int | str]]) -> None:
    for row in rows:
        sheet.append([_literal(value) if isinstance(value, str) else value for value in row])
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="176951")
    sheet.freeze_panes = "A2"


def excel_report(
    summary: Mapping[str, str | int | float],
    path: Sequence[tuple[int, float, float]],
    snapshot_json: str,
    warnings: Sequence[str],
) -> bytes:
    book = Workbook()
    overview = book.active
    overview.title = "Summary"
    _record(overview, [("Metric", "Value"), *summary.items(), ("Disclaimer", DISCLAIMER)])
    overview.column_dimensions["A"].width = 35
    overview.column_dimensions["B"].width = 88
    balances = book.create_sheet("Corpus path")
    _record(balances, [HEADERS, *path])
    for column in ("A", "B", "C"):
        balances.column_dimensions[column].width = 26
    if path:
        chart = LineChart()
        chart.title = "Retirement corpus"
        chart.y_axis.title = "INR"
        chart.x_axis.title = "Month from plan start"
        chart.add_data(Reference(balances, min_col=2, max_col=3, min_row=1, max_row=len(path) + 1),
                       titles_from_data=True)
        chart.set_categories(Reference(balances, min_col=1, min_row=2, max_row=len(path) + 1))
        balances.add_chart(chart, "E2")
    assumptions = book.create_sheet("Assumptions JSON")
    chunks = [snapshot_json[i:i + 20_000] for i in range(0, len(snapshot_json), 20_000)]
    _record(assumptions, [("Sequence", "JSON chunk"), *enumerate(chunks, start=1)])
    notices = book.create_sheet("Verification")
    _record(notices, [("Rule and model notices",), *((warning,) for warning in warnings)])
    notices.column_dimensions["A"].width = 110
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def pdf_report(
    summary: Mapping[str, str | int | float],
    path: Sequence[tuple[int, float, float]],
    assumptions: Mapping[str, str | int | float],
    warnings: Sequence[str],
) -> bytes:
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(buffer, pagesize=A4, title="RetireIN plan", author="RetireIN")

    def paragraph(value: str | float) -> Paragraph:
        return Paragraph(escape(str(value).replace("₹", "INR ")), styles["BodyText"])

    def table(items: Mapping[str, str | int | float]) -> Table:
        data = [[paragraph(key), paragraph(value)] for key, value in items.items()]
        layout = Table(data, colWidths=[145, 300], hAlign="LEFT")
        layout.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 0), (-1, -1), [HexColor("#EFF4EE"), HexColor("#FBFCFA")]),
        ]))
        return layout

    content = [Paragraph("RetireIN plan", styles["Title"]), paragraph(DISCLAIMER), Spacer(1, 14)]
    if summary:
        content.append(table(summary))
    if len(path) > 1:
        content.append(Paragraph("Retirement corpus in crore INR", styles["Heading2"]))
        content.append(paragraph("Green shows nominal value. Blue shows today's rupees. The x-axis is months from the plan start."))
        chart = LinePlot()
        chart.x, chart.y, chart.width, chart.height = 56, 28, 375, 140
        chart.data = [
            [(month, nominal / 10_000_000) for month, nominal, _ in path],
            [(month, real / 10_000_000) for month, _, real in path],
        ]
        chart.lines[0].strokeColor = HexColor("#176951")
        chart.lines[1].strokeColor = HexColor("#355F8A")
        drawing = Drawing(448, 180)
        drawing.add(chart)
        content.append(drawing)
    if assumptions:
        content.extend([Paragraph("Assumptions", styles["Heading2"]), table(assumptions)])
    if warnings:
        content.append(Paragraph("Verification notes", styles["Heading2"]))
        content.extend(paragraph(warning) for warning in warnings)
    doc.build(content)
    return buffer.getvalue()
