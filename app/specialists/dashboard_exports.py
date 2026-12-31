"""Render only the same typed, filtered summary and columns sent to the viewer."""

import csv
from io import BytesIO, StringIO
from xml.sax.saxutils import escape

from fastapi import Response

MIME = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


def spreadsheet(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def report_tables(report):
    scope = " | ".join(f"{k}: {v}" for k, v in report["filters"].items())
    heading = [report["title"] + " / SYNTHETIC / " + report["as_of"], scope, report["note"]]
    summary = [["Metric", "Value", "Unit", "Prior period"]]
    for m in report["metrics"]:
        summary.append([m["label"], m["value"], m["unit"], m.get("previous", "")])
    data = [list(report["columns"].values())]
    data.extend([row[k] for k in report["columns"]] for row in report["rows"])
    return heading, summary, data


def pdf_content(heading, summary, data):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    output = BytesIO()
    doc = SimpleDocTemplate(
        output,
        pagesize=landscape(A4),
        title=heading[0],
        leftMargin=32,
        rightMargin=32,
        topMargin=36,
        bottomMargin=36,
    )
    styles = getSampleStyleSheet()
    content = [
        Paragraph(escape(s), styles["Heading1" if i == 0 else "BodyText"]) for i, s in enumerate(heading)
    ]
    cell = ParagraphStyle("cell", fontSize=9, leading=12)
    header = ParagraphStyle("header", parent=cell, textColor=colors.white, fontName="Helvetica-Bold")
    for rows in (summary, data):
        values = [
            [
                Paragraph(escape(str(value) if value is not None else "Unknown"), cell if i else header)
                for value in row
            ]
            for i, row in enumerate(rows)
        ]
        content.extend(
            [
                Spacer(1, 16),
                Table(
                    values,
                    colWidths=[(doc.width - 12) / len(rows[0])] * len(rows[0]),
                    repeatRows=1,
                    style=[
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#191b1f")),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#eff0f1")]),
                        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ],
                ),
            ]
        )

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 9)
        canvas.drawString(38, 18, f"RetailOps    /    {heading[0]}    /    Page {doc.page}")

    doc.build(content, onFirstPage=footer, onLaterPages=footer)
    return output.getvalue()


def export_response(report, fmt):
    heading, summary, data = report_tables(report)
    if fmt == "pdf":
        content = pdf_content(heading, summary, data)
    elif fmt == "csv":
        buffer = StringIO(newline="")
        writer = csv.writer(buffer)
        for row in [[h] for h in heading] + [[]] + summary + [[]] + data:
            writer.writerow(map(spreadsheet, row))
        content = buffer.getvalue().encode("utf-8-sig")
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter

        book = Workbook()
        sheet = book.active
        sheet.title = "Report"
        for row in [[h] for h in heading] + [[]] + summary + [[]] + data:
            sheet.append(list(map(spreadsheet, row)))
        start = len(heading) + len(summary) + 3
        for index in (len(heading) + 2, start):
            for cell in sheet[index]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="202124")
        for col in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(col)].width = 30
        sheet.freeze_panes = "A" + str(start + 1)
        sheet.auto_filter.ref = f"A{start}:{get_column_letter(len(data[0]))}{start + len(data) - 1}"
        output = BytesIO()
        book.save(output)
        content = output.getvalue()
    filename = f"retailops-{report['filters']['section']}-{report['as_of']}.{fmt}"
    return Response(
        content,
        media_type=MIME[fmt],
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
