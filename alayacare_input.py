"""Read AlayaCare claim lists without modifying the source workbook."""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel


@dataclass(frozen=True)
class PatientSearch:
    client_name: str
    first_name: str
    last_name: str
    member_number: str
    source_row: int
    needs_name_review: bool = False
    service_date_from: date | None = None
    service_date_to: date | None = None
    source: dict = field(default_factory=dict, repr=False, compare=False)
    dob: date | None = None
    search_mode: str = "member"


@dataclass(frozen=True)
class AlayaCareReport:
    patients: tuple[PatientSearch, ...]
    claim_count: int
    sheet_name: str
    report_type: str = "AlayaCare"
    variant_id: str = "alaya"


def _text(value):
    return " ".join(str(value if value is not None else "").split())


def _service_date(value, epoch, row_number, label):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 1:
        try:
            converted = from_excel(value, epoch)
            if isinstance(converted, datetime):
                return converted.date()
        except (ValueError, OverflowError):
            pass
    text = _text(value)
    for pattern in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d %H:%M:%S", "%m-%d-%Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            pass
    raise ValueError(f"Row {row_number}: {label} must contain a valid service date.")


def _identity(value, row_number, label):
    text = _text(value)
    if (not text or isinstance(value, bool) or text.startswith("=")
            or (text.startswith("#") and label != "Claim #")):
        raise ValueError(f"Row {row_number}: {label} is missing or invalid.")
    if text in {"#N/A", "#VALUE!", "#REF!", "#DIV/0!", "#NUM!", "#NAME?", "#NULL!"}:
        raise ValueError(f"Row {row_number}: {label} contains an Excel error.")
    if isinstance(value, (int, float)):
        number = Decimal(str(value))
        if not number.is_finite() or number != number.to_integral_value():
            raise ValueError(f"Row {row_number}: {label} must be a complete identifier.")
        text = format(number, "f").split(".")[0]
    return text


def _validate_billed(value, row_number):
    if value is None or not _text(value):
        return
    text = _text(value).replace("$", "").replace(",", "")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        valid = not isinstance(value, bool) and Decimal(text).is_finite()
    except InvalidOperation:
        valid = False
    if not valid:
        raise ValueError(f"Row {row_number}: Billed must contain a valid amount or be blank.")


def read_alayacare(path):
    if Path(path).suffix.lower() != ".xlsx":
        raise ValueError("Choose the AlayaCare .xlsx claim list with Client Name and Member Number. Kantime is not enabled yet.")
    required = {"claim #", "client name", "member number", "service date from", "service date to"}
    workbook = load_workbook(path, read_only=True, data_only=True)
    formulas = None
    try:
        matches = []
        for sheet in workbook:
            # Exported dimensions can be inaccurate; examine the actual XML rows.
            sheet.reset_dimensions()
            rows = sheet.iter_rows(values_only=True)
            for row_number, row in enumerate(rows, 1):
                if row_number > 10:
                    break
                headers = [_text(value).casefold() for value in row]
                if required.issubset(headers):
                    named = [header for header in headers if header]
                    if len(named) != len(set(named)):
                        raise ValueError("The AlayaCare report contains duplicate columns.")
                    matches.append((sheet.title, row_number, headers))
                    break
        if len(matches) != 1:
            raise ValueError("Expected one AlayaCare claim-list sheet with Client Name, Member Number and service dates.")
        title, header_row, headers = matches[0]
        # Cached values are safe only if critical formula cells have actually
        # been calculated in Excel. An uncached Billed formula is not a blank.
        formulas = load_workbook(path, read_only=True, data_only=False)
        formulas[title].reset_dimensions()
        formula_rows = formulas[title].iter_rows(min_row=header_row + 1, max_col=len(headers))
        patients, count = [], 0
        value_rows = workbook[title].iter_rows(min_row=header_row + 1, max_col=len(headers), values_only=True)
        for row_number, (row, formula_row) in enumerate(zip(value_rows, formula_rows), header_row + 1):
            for i, header in enumerate(headers):
                if header in required | {"billed"}:
                    cell = formula_row[i]
                    if cell.data_type == "e" or (cell.data_type == "f" and row[i] is None):
                        raise ValueError(f"Row {row_number}: {header.title()} contains an Excel error or an uncalculated formula. Recalculate and save the input in Excel.")
            if not any(value is not None and _text(value) for value in row):
                continue
            def raw_field(name):
                index = headers.index(name)
                return row[index] if index < len(row) else None
            _identity(raw_field("claim #"), row_number, "Claim #")
            name = _identity(raw_field("client name"), row_number, "Client Name")
            member = _identity(raw_field("member number"), row_number, "Member Number")
            if "billed" in headers:
                _validate_billed(raw_field("billed"), row_number)
            start = _service_date(raw_field("service date from"), workbook.epoch, row_number, "Service Date From")
            end = _service_date(raw_field("service date to"), workbook.epoch, row_number, "Service Date To")
            if start > end:
                raise ValueError(f"Row {row_number}: Service Date From must not be after Service Date To.")
            if not name or not member:
                raise ValueError(f"Row {row_number}: Client Name and Member Number are required.")
            if "," in name:
                parts = name.split(",")
                if len(parts) != 2:
                    raise ValueError(f"Row {row_number}: review the Client Name format.")
                last, first = (part.strip() for part in parts)
                review = len(first.split()) > 1
            else:
                parts = name.split()
                if len(parts) < 2:
                    raise ValueError(f"Row {row_number}: a first and last name are required.")
                first, last = parts[0], " ".join(parts[1:])
                review = len(parts) > 2
            if not first or not last:
                raise ValueError(f"Row {row_number}: a first and last name are required.")
            # Keep every visit, including repeated patients with different dates.
            patients.append(PatientSearch(name, first, last, member, row_number, review, start, end,
                                          dict(zip(headers, row))))
            count += 1
        if not patients:
            raise ValueError("The AlayaCare report contains no patients.")
        return AlayaCareReport(tuple(patients), count, title)
    finally:
        if formulas is not None:
            formulas.close()
        workbook.close()
