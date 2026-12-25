"""Excel report for the admin."""
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _sheet(sheet, rows, widths):
    header = list(rows[0]) if rows else list(widths)
    sheet.append(header)
    for row in rows:
        sheet.append([None] * len(header))
        for cell, value in zip(sheet[sheet.max_row], row.values()):
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"  # a task named "=1+1" stays text, never a formula
            elif hasattr(value, "hour"):
                cell.number_format = "dd-mmm-yyyy hh:mm AM/PM"
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E8C")
    for i, name in enumerate(header, 1):
        sheet.column_dimensions[get_column_letter(i)].width = widths.get(name, 14)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions


def build(tasks, people):
    book = Workbook()
    book.active.title = "Tasks"
    _sheet(book.active, tasks, {
        "Task": 34, "Details": 36, "Assigned to": 20, "Assigned by": 20, "Update note": 34, "Added": 22,
        "Due": 22, "Last update": 22, "Expected finish": 22, "Completed": 22, "Result": 18})
    _sheet(book.create_sheet("People"), people, {"Name": 24, "Designation": 24, "Last update": 22})
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
