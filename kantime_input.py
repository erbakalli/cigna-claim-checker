"""Read Kantime collections for DOB and MBI searches."""
import csv
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.datetime import WINDOWS_EPOCH
from alayacare_input import (
    AlayaCareReport, PatientSearch, _identity, _service_date, _text, _validate_billed,
)
from kantime_engine.spreadsheet_source import _csv_settings, normalize_header


ALIASES = {
    "first": ("Client First Name", "First Name"),
    "last": ("Client Last Name", "Last Name"),
    "member": ("Insurance ID", "MBI", "Member Number", "Member ID"),
    "invoice": ("Invoice Number", "Invoice No", "Invoice #"),
    "start": ("Date of Service", "Statement Period Start Date"),
    "end": ("Statement Period End Date",),
    "billed": ("Total Billed", "Invoice Amount"),
    "office": ("Branch Name", "Location"),
    "payor": ("Payor", "Payer"),
    "invoice date": ("Invoice Date",),
    "balance": ("Closing Balance", "Balance Amount"),
    "units": ("Billing Units Sent",),
    "dob": ("DOB", "Date of Birth", "Client DOB", "Birth Date"),
    "comment": ("Comments",),
    "invoice notes": ("Invoice Notes",),
    "last action taken": ("Last Action Taken", "LAT"),
    "recheck": ("Recheck",),
}
REQUIRED = {"first", "last", "dob", "member", "invoice", "start", "billed"}


def _columns(headers):
    normalized = [normalize_header(value) for value in headers]
    result = {}
    for key, aliases in ALIASES.items():
        found = [i for i, header in enumerate(normalized)
                 if header and header in {normalize_header(alias) for alias in aliases}]
        if len(found) > 1:
            raise ValueError(f"Kantime contains ambiguous columns for {key}.")
        if found:
            result[key] = found[0]
    return result


def _patients(rows, headers, epoch):
    named = [normalize_header(header) for header in headers if _text(header)]
    if len(named) != len(set(named)):
        raise ValueError("The Kantime report contains duplicate columns.")
    columns = _columns(headers)
    missing = REQUIRED - columns.keys()
    if missing:
        raise ValueError("Kantime is missing required fields: " + ", ".join(sorted(missing)))
    if normalize_header(headers[columns["start"]]) != normalize_header("Date of Service") and "end" not in columns:
        raise ValueError("Kantime requires Statement Period End Date.")
    patients = []
    for row_number, row, formula_row in rows:
        if not any(_text(value) for value in row):
            continue
        if len(row) > len(headers) and any(_text(value) for value in row[len(headers):]):
            raise ValueError(f"Row {row_number}: more values than Kantime headers.")
        def field(key):
            index = columns.get(key)
            return row[index] if index is not None and index < len(row) else None
        if formula_row is not None:
            for key in REQUIRED | {"end"}:
                if key not in columns:
                    continue
                cell = formula_row[columns[key]]
                if cell.data_type == "e" or (cell.data_type == "f" and field(key) is None):
                    raise ValueError(f"Row {row_number}: {key} contains an Excel error or an uncalculated formula. Recalculate and save in Excel.")
        first = _identity(field("first"), row_number, "First Name")
        last = _identity(field("last"), row_number, "Last Name")
        member = _identity(field("member"), row_number, "MBI / Insurance ID")
        invoice = _identity(field("invoice"), row_number, "Invoice Number")
        _validate_billed(field("billed"), row_number)
        start = _service_date(field("start"), epoch, row_number, "Date of Service / Start Date")
        end = _service_date(field("end"), epoch, row_number, "End Date") if "end" in columns else start
        dob = _service_date(field("dob"), epoch, row_number, "DOB")
        if start > end:
            raise ValueError(f"Row {row_number}: Start Date must not be after End Date.")
        if dob > start:
            raise ValueError(f"Row {row_number}: DOB must not be after the service date.")
        source = {_text(header).casefold(): value for header, value in zip(headers, row) if _text(header)}
        source.update({key: field(key) for key in ALIASES if key not in {"first", "last", "member", "invoice", "start", "end"}})
        # Match the invoice itself; Kantime Claim Number and ICN are separate IDs.
        source.update({"claim #": invoice, "dob": dob, "_report_type": "Kantime"})
        patients.append(PatientSearch(f"{first} {last}", first, last, member,
                                      row_number, False, start, end, source, dob, "dob_mbi"))
    if not patients:
        raise ValueError("The Kantime report contains no collection rows.")
    return tuple(patients)


def read_kantime(path):
    path = Path(path)
    if path.suffix.lower() == ".csv":
        encoding, delimiter = _csv_settings(path)
        with path.open(encoding=encoding, newline="") as stream:
            reader = csv.reader(stream, delimiter=delimiter)
            headers = next(reader, [])
            patients = _patients(((n, row, None) for n, row in enumerate(reader, 2)), headers, WINDOWS_EPOCH)
        return AlayaCareReport(patients, len(patients), "CSV", "Kantime", "kantime")
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Choose an AlayaCare .xlsx or Kantime .csv/.xlsx report.")
    workbook = load_workbook(path, read_only=True, data_only=True)
    formulas = None
    try:
        matches = []
        for sheet in workbook:
            sheet.reset_dimensions()
            for n, row in enumerate(sheet.iter_rows(values_only=True), 1):
                if n > 10:
                    break
                if REQUIRED <= _columns(row).keys():
                    matches.append((sheet.title, n, row))
                    break
        if len(matches) != 1:
            raise ValueError("Expected one Kantime collection sheet with patient, DOB, Insurance ID/MBI, invoice, dates and billed columns.")
        title, header_row, headers = matches[0]
        formulas = load_workbook(path, read_only=True, data_only=False)
        formulas[title].reset_dimensions()
        values = workbook[title].iter_rows(min_row=header_row + 1, max_col=len(headers), values_only=True)
        cells = formulas[title].iter_rows(min_row=header_row + 1, max_col=len(headers))
        patients = _patients(((n, row, formula) for n, (row, formula) in
                              enumerate(zip(values, cells), header_row + 1)), headers, workbook.epoch)
        return AlayaCareReport(patients, len(patients), title, "Kantime", "kantime")
    finally:
        if formulas is not None:
            formulas.close()
        workbook.close()


def read_report(path):
    if Path(path).suffix.lower() == ".xlsx":
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in workbook:
                sheet.reset_dimensions()
                for n, row in enumerate(sheet.iter_rows(values_only=True), 1):
                    if n > 10:
                        break
                    if {"client name", "member number", "service date from", "service date to", "claim #"} <= {_text(v).casefold() for v in row}:
                        from alayacare_input import read_alayacare
                        return read_alayacare(path)
        finally:
            workbook.close()
    from collection_transformer_input import read_collection_transformer
    return read_collection_transformer(path)
