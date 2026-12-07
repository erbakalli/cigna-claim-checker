from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
import textwrap
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.formatting.rule import FormulaRule

CLAIM_OUTPUT_COLUMNS = (
    "Sr #",
    "PatientName",
    "Office",
    "Payor",
    "VisitDate",
    "Visit/Supply/Expense",
    "InvoiceNumber",
    "Invoice Date",
    "Units",
    "Amount",
    "PaidAmount",
    "Adj.",
    "Balance",
    "Pay. Status",
    "Current Reason for Non - Payment",
    "TRN",
    "Note(s)/ Follow Up",
    "AltPatientID",
    "Representative",
    "DOB",
    "StartDate",
    "EndDate",
    "Claim ID / TRN",
    "Billed Amount",
    "Paid amount",
    "Claim status",
    "Denial Reason",
    "Last Action Taken",
    "Finalized Date",
    "Payment/Check Number",
    "Payment/Check Date",
    "Recheck",
    "AutomationStatus",
    "LastError",
)

_COLUMN_WIDTHS = dict(
    zip(
        CLAIM_OUTPUT_COLUMNS,
        (
            8, 22, 15, 25, 26, 22, 15, 14, 8, 12, 13, 8, 12, 16, 34, 14, 20,
            14, 60, 12, 13, 13, 17, 15, 14, 19, 60, 19, 16, 21, 15, 9, 18, 11,
        ),
    )
)
_CURRENCY_COLUMNS = {
    "Visit/Supply/Expense",
    "Amount",
    "PaidAmount",
    "Adj.",
    "Balance",
    "Billed Amount",
    "Paid amount",
}
_DATE_COLUMNS = {
    "Invoice Date",
    "DOB",
    "StartDate",
    "EndDate",
    "Finalized Date",
    "Payment/Check Date",
}
_TEXT_COLUMNS = {
    "PatientName",
    "Office",
    "Payor",
    "VisitDate",
    "InvoiceNumber",
    "Units",
    "Pay. Status",
    "TRN",
    "AltPatientID",
    "Representative",
    "Claim ID / TRN",
    "Claim status",
    "Payment/Check Number",
    "Recheck",
    "AutomationStatus",
}
_LONG_TEXT_COLUMNS = {
    "Current Reason for Non - Payment",
    "Note(s)/ Follow Up",
    "Denial Reason",
    "Last Action Taken",
    "LastError",
}
_THIN_BORDER = Border(
    left=Side(style="thin", color="D1D5DB"),
    right=Side(style="thin", color="D1D5DB"),
    top=Side(style="thin", color="D1D5DB"),
    bottom=Side(style="thin", color="D1D5DB"),
)

REQUIRED_COLUMNS = ("AutomationStatus", "LastError")
_INVALID_XML_CHARACTERS = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
)


class ClaimsOutputError(ValueError):
    """Export error safe to display without including patient values."""


def _excel_text(value: str, row: int, column: int) -> str:
    value = _INVALID_XML_CHARACTERS.sub("", value)
    # openpyxl silently truncates longer strings; never discard claim details.
    if len(value) > 32767:
        raise ClaimsOutputError(
            f"Output cell at row {row}, column {column} exceeds Excel's "
            "32,767 character limit. Saved results must be reviewed before export."
        )
    return value


def _cell_value(
    value: Any, header: str = "",
) -> str | int | float | bool | date | datetime | None:
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool, date, datetime)):
        return value
    if isinstance(value, (list, tuple)):
        lines = []
        for index, item in enumerate(value, start=1):
            typed = _typed_value(header, item)
            if typed is None or typed == "":
                text = ""
            elif header in _CURRENCY_COLUMNS and isinstance(typed, (int, float, Decimal)):
                text = f"${typed:,.2f}"
            elif header in _DATE_COLUMNS and isinstance(typed, (date, datetime)):
                text = typed.strftime("%m/%d/%Y")
            else:
                text = str(typed)
            lines.append(f"{index}. {text}")
        return "\n".join(lines)
    return str(value)


def _typed_value(header: str, value: Any) -> Any:
    if value is None or value == "":
        return None
    if header in _CURRENCY_COLUMNS:
        if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            return float(value)
        text = str(value).strip().replace("$", "").replace(",", "")
        negative = text.startswith("(") and text.endswith(")")
        text = text[1:-1] if negative else text
        try:
            amount = Decimal(text)
        except (InvalidOperation, ValueError):
            return value
        if not amount.is_finite():
            return value
        return float(-amount if negative else amount)
    if header in _DATE_COLUMNS and isinstance(value, str):
        for date_format in (
            "%m/%d/%Y",
            "%Y-%m-%d",
            "%Y/%m/%d",
            "%m/%d/%y",
            "%m-%d-%Y",
            "%d/%m/%Y",
            "%d-%m-%Y",
        ):
            try:
                return datetime.strptime(value.strip(), date_format).date()
            except ValueError:
                continue
    if header in _TEXT_COLUMNS or header in _LONG_TEXT_COLUMNS:
        return str(value)
    return value


def _write_workbook(
    destination: Path,
    columns: Sequence[str],
    rows: Iterable[Mapping[str, Any]],
) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Claims"
    sheet.freeze_panes = "A2"
    column_widths = [
        _COLUMN_WIDTHS.get(column, min(len(column) + 2, 50))
        for column in columns
    ]

    for column_index, column in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=column_index, value=column)
        cell.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="3D5A73")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _THIN_BORDER

    for row_index, record in enumerate(rows, start=2):
        sheet.row_dimensions[row_index].height = 60
        wrapped_lines = 1
        for column_index, column in enumerate(columns, start=1):
            value = _typed_value(column, _cell_value(record.get(column), column))
            if isinstance(value, str):
                value = _excel_text(value, row_index, column_index)
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            if isinstance(value, str) and value.startswith("="):
                cell.data_type = "s"
            cell.font = Font(name="Calibri", size=11, color="1F2937")
            cell.alignment = Alignment(
                horizontal="left",
                vertical="top", wrap_text=True,
            )
            cell.border = _THIN_BORDER
            if column in _CURRENCY_COLUMNS:
                cell.number_format = '"$"#,##0.00'
            elif column in _DATE_COLUMNS:
                cell.number_format = "mm/dd/yyyy"
            elif column in _TEXT_COLUMNS:
                cell.number_format = "@"
            if isinstance(value, str) and "\n" in value:
                cell.number_format = "@"
            if isinstance(value, str):
                usable = max(8, int(column_widths[column_index - 1]))
                wrapped_lines = max(wrapped_lines, sum(max(1, len(textwrap.wrap(line, width=usable))) for line in value.splitlines()))
            if column not in _COLUMN_WIDTHS:
                column_widths[column_index - 1] = max(
                    column_widths[column_index - 1],
                    min(max((len(line) for line in str(value or "").splitlines()), default=0), 48),
                )
        sheet.row_dimensions[row_index].height = max(60, min(409, wrapped_lines * 13 + 8))

    for column_index in range(1, len(columns) + 1):
        sheet.column_dimensions[_column_letter(column_index)].width = column_widths[column_index - 1]
    sheet.auto_filter.ref = (
        f"A1:{_column_letter(len(columns))}{max(sheet.max_row, 1)}"
    )

    if "Claim status" in columns and sheet.max_row > 1:
        letter = _column_letter(columns.index("Claim status") + 1)
        for keywords, color in ((("reject", "denied"), "FCE4D6"),
                                (("return to provider", "pending"), "FFF2CC"),
                                (("paid", "approved"), "E2F0D9")):
            terms = ",".join(f'ISNUMBER(SEARCH("{word}",{letter}2))' for word in keywords)
            sheet.conditional_formatting.add(f"{letter}2:{letter}{sheet.max_row}",
                FormulaRule(formula=[f"OR({terms})"], fill=PatternFill("solid", fgColor=color), stopIfTrue=True))

    try:
        workbook.save(destination)
    finally:
        workbook.close()


def _column_letter(column_index: int) -> str:
    letters = ""
    while column_index:
        column_index, remainder = divmod(column_index - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters


def write_claims_workbook(
    input_path: Path,
    columns: Sequence[str] = CLAIM_OUTPUT_COLUMNS,
    rows: Iterable[Mapping[str, Any]] = (),
    *,
    output_dir: Path | None = None,
) -> Path:
    """Write normalized invoice rows to a Claims workbook without changing input."""
    if not columns:
        raise ValueError("At least one output column is required.")
    if len(set(columns)) != len(columns):
        raise ValueError("Output column names must be unique.")
    missing_columns = set(REQUIRED_COLUMNS).difference(columns)
    if missing_columns:
        raise ValueError(
            "Output columns must include "
            + ", ".join(sorted(missing_columns))
            + "."
        )

    output_dir = (Path(output_dir) if output_dir is not None
                  else input_path.parent / f"{input_path.stem} - Claims Output")
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / f"{input_path.stem} - Claims.xlsx"
    temporary_path: Path | None = None

    try:
        with NamedTemporaryFile(
            dir=output_dir, suffix=".xlsx", delete=False
        ) as temporary_file:
            temporary_path = Path(temporary_file.name)
        _write_workbook(temporary_path, columns, rows)
        # Excel can lock both the primary output and an earlier fallback.
        # Reuse the first writable name so checkpoints do not create a file per row.
        for version in range(101):
            if version == 0:
                candidate = destination
            else:
                suffix = " Updated" if version == 1 else f" Updated {version}"
                candidate = output_dir / f"{input_path.stem} - Claims{suffix}.xlsx"
            try:
                temporary_path.replace(candidate)
            except PermissionError:
                if version == 100:
                    raise PermissionError(
                        "Claims output files are locked or the output folder is not writable. "
                        "Close the output workbooks and retry."
                    ) from None
            else:
                return candidate
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
