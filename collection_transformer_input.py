"""Read Collection Transformer v4 outputs without altering the input workbook.

Transformer search windows are padded; claim matching always uses actual DOS.
Raw EMR and portal result columns may differ only by case and must coexist.
"""
import csv
import re
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.datetime import WINDOWS_EPOCH

from alayacare_input import AlayaCareReport, PatientSearch, _identity, _service_date, _text, _validate_billed
from kantime_engine.spreadsheet_source import _csv_settings, normalize_header


ALIASES = {
    "first": ("Client First Name", "First Name", "Patient First Name"),
    "last": ("Client Last Name", "Last Name", "Patient Last Name"),
    "name": ("PatientName", "Patient Name", "Client Name", "Full Name"),
    "member": ("ID_for_Portal", "Insurance ID", "MBI", "Member Number", "Member ID", "AltPatientID"),
    "invoice": ("Invoice Number", "Invoice No.", "Invoice #", "InvoiceNumber"),
    "dos": ("Date of Service", "VisitDate", "Visit Date", "Service Date", "DOS", "Date"),
    "period": ("Statement Period", "Service Date Range"),
    "start": ("Statement Period Start Date", "Service Date From", "Start Date"),
    "end": ("Statement Period End Date", "Service Date To", "Service End Date", "Thru Date", "End Date"),
    "dob": ("DOB", "Date of Birth", "Client DOB", "Birth Date", "Birthday"),
    "billed": ("Total Billed", "Invoice Amount", "Amount", "Billed"),
    "office": ("Branch Name", "Office", "Agency", "Location"),
    "payor": ("Payor", "Payer", "Payer Source", "Payer Name", "Contract"),
    "invoice date": ("Invoice Date",),
    "balance": ("Closing Balance", "Balance Amount", "Balance"),
    "units": ("Billing Units Sent", "Units Sent", "Units", "Billed Units"),
    "comment": ("Comments", "Comment", "Note(s)/ Follow Up"),
    "invoice notes": ("Invoice Notes",),
    "last action taken": ("Last Action Taken", "Last Action", "LAT"),
    "recheck": ("Recheck",),
}


def _columns(headers):
    normalized = [normalize_header(value) for value in headers]
    padded_windows = _family(headers) != "Kantime"
    result = {}
    for key, aliases in ALIASES.items():
        # Alias priority separates e.g. ID_for_Portal from an internal AltPatientID.
        for alias in aliases:
            # Start Date normalizes to StartDate: in HHA/Alaya those are padded
            # CT search windows, whereas KanTime preserves its actual bounds.
            if padded_windows and key in {"start", "end"} and normalize_header(alias) in {"startdate", "enddate"}:
                continue
            found = [i for i, header in enumerate(normalized) if header == normalize_header(alias)]
            if len(found) > 1:
                raise ValueError(f"Collection Transformer contains ambiguous columns for {key}.")
            if found:
                result[key] = found[0]
                break
    return result


def _is_collection(headers):
    columns = _columns(headers)
    return ("invoice" in columns
            and ("name" in columns or {"first", "last"} <= columns.keys())
            and bool({"dos", "period", "start"} & columns.keys()))


def _required_identity(value, row, label):
    if _text(value).casefold() in {"not found", "nan", "none", "null", "n/a", "<na>"}:
        raise ValueError(f"Row {row}: {label} is missing or unresolved. Complete it in the collection file.")
    text = _identity(value, row, label)
    if isinstance(value, (int, float)) and len(text.lstrip("-")) > 15:
        raise ValueError(f"Row {row}: {label} exceeds Excel numeric precision. Restore the original identifier and save it as text.")
    return text


def _range(value, epoch, row, label):
    if isinstance(value, str):
        parts = re.split(r"\s+(?:[-–—]|to)\s+", value.strip(), flags=re.IGNORECASE)
        if len(parts) == 1:
            # Also accept slash-formatted dates separated by an unspaced hyphen.
            parts = re.split(r"(?<=\d)-(?=\d{1,2}/)", value.strip())
        if len(parts) == 2:
            return tuple(_service_date(part, epoch, row, label) for part in parts)
        if len(parts) > 2:
            raise ValueError(f"Row {row}: {label} must contain one date or one date range.")
    day = _service_date(value, epoch, row, label)
    return day, day


def _patients(rows, headers, epoch, family):
    columns = _columns(headers)
    missing = {"member", "invoice"} - columns.keys()
    if family == "Kantime" and "dob" not in columns:
        missing.add("dob")
    if family == "Kantime" and "billed" not in columns:
        missing.add("billed")
    if missing:
        raise ValueError("Collection Transformer is missing required fields: " + ", ".join(sorted(missing)))
    patients = []
    for number, values, formulas in rows:
        if any(_text(value) for value in values[len(headers):]):
            raise ValueError(f"Row {number}: more values than collection headers.")

        def field(key):
            index = columns.get(key)
            return values[index] if index is not None and index < len(values) else None

        # Only consumed fields are checked; padded StartDate/EndDate are ignored.
        if formulas is not None:
            for key, index in columns.items():
                cell = formulas[index]
                if cell.data_type == "e" or (cell.data_type == "f" and field(key) is None):
                    raise ValueError(f"Row {number}: {key} contains an Excel error or an uncalculated formula. Recalculate and save in Excel.")
        if not any(_text(value) for value in values):
            continue
        if {"first", "last"} <= columns.keys():
            first = _required_identity(field("first"), number, "First Name")
            last = _required_identity(field("last"), number, "Last Name")
            name, review = f"{first} {last}", False
        else:
            name = _required_identity(field("name"), number, "Patient Name")
            if "," in name:
                parts = name.split(",")
                if len(parts) != 2:
                    raise ValueError(f"Row {number}: review the Patient Name format.")
                last, first = (part.strip() for part in parts)
            else:
                parts = name.split()
                first, last = parts[0], " ".join(parts[1:])
            if not first or not last:
                raise ValueError(f"Row {number}: a first and last name are required.")
            review = len(first.split()) > 1 or len(last.split()) > 1
        member = _required_identity(field("member"), number, "Cigna Member Number / MBI")
        invoice = _required_identity(field("invoice"), number, "Invoice Number")
        _validate_billed(field("billed"), number)
        if "dos" in columns:
            start, end = _range(field("dos"), epoch, number, "Date of Service")
        elif "start" in columns:
            if "end" not in columns:
                raise ValueError("Collection Transformer requires a service/statement end date.")
            start = _service_date(field("start"), epoch, number, "Service Start Date")
            end = _service_date(field("end"), epoch, number, "Service End Date")
        elif "period" in columns:
            start, end = _range(field("period"), epoch, number, "Statement Period")
        if start > end:
            raise ValueError(f"Row {number}: Start Date must not be after End Date.")
        raw_dob = field("dob")
        if family != "Kantime" and _text(raw_dob).casefold() in {"not found", "n/a", "nan", "none", "null", "<na>"}:
            # Name + Cigna ID searches do not require roster DOB enrichment.
            raw_dob = None
        dob = None
        if _text(raw_dob) or family == "Kantime":
            dob = _service_date(raw_dob, epoch, number, "DOB")
            if dob > start:
                raise ValueError(f"Row {number}: DOB must not be after the service date.")
        source = {_text(header).casefold(): value for header, value in zip(headers, values) if _text(header)}
        source.update({key: field(key) for key in ALIASES
                       if key not in {"first", "last", "name", "member", "invoice", "dos", "period", "start", "end"}})
        source.update({"claim #": invoice, "_account_number": invoice,
                       "dob": dob, "_report_type": family})
        patients.append(PatientSearch(name, first, last, member, number, review,
                                      start, end, source, dob,
                                      "dob_mbi" if family == "Kantime" else "member"))
    if not patients:
        raise ValueError("The Collection Transformer report contains no collection rows.")
    return tuple(patients)


def _family(headers):
    names = {normalize_header(header) for header in headers}
    if "idforportal" in names:
        return "AlayaCare"
    if "patientname" in names and ("altpatientid" in names or "contract" in names):
        return "HHAeXchange / Availity"
    return "Kantime"


def read_collection_transformer(path):
    path = Path(path)
    if path.suffix.lower() == ".csv":
        encoding, delimiter = _csv_settings(path)
        with path.open(encoding=encoding, newline="") as stream:
            reader = csv.reader(stream, delimiter=delimiter)
            headers = next(reader, [])
            if not _is_collection(headers):
                raise ValueError("Expected a Collection Transformer report with patient, invoice and actual service dates.")
            family = _family(headers)
            patients = _patients(((n, row, None) for n, row in enumerate(reader, 2)), headers, WINDOWS_EPOCH, family)
        return AlayaCareReport(patients, len(patients), "CSV", family, _variant(family))
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Choose a Collection Transformer .xlsx output or a .csv collection report.")
    workbook = load_workbook(path, read_only=True, data_only=True)
    formulas = None
    try:
        matches = []
        for sheet in workbook:
            if sheet.title.startswith("_"):
                continue
            sheet.reset_dimensions()
            for number, row in enumerate(sheet.iter_rows(values_only=True), 1):
                if number > 10:
                    break
                if _is_collection(row):
                    matches.append((sheet.title, number, row))
                    break
        if len(matches) != 1:
            raise ValueError("Expected one Collection Transformer data sheet with patient, invoice and actual service dates.")
        title, header, headers = matches[0]
        family = _family(headers)
        formulas = load_workbook(path, read_only=True, data_only=False)
        formulas[title].reset_dimensions()
        values = workbook[title].iter_rows(min_row=header + 1, max_col=len(headers), values_only=True)
        cells = formulas[title].iter_rows(min_row=header + 1, max_col=len(headers))
        patients = _patients(((n, row, formula) for n, (row, formula) in enumerate(zip(values, cells), header + 1)),
                             headers, workbook.epoch, family)
        return AlayaCareReport(patients, len(patients), title, family, _variant(family))
    finally:
        if formulas is not None:
            formulas.close()
        workbook.close()


def _variant(family):
    return "kantime" if family == "Kantime" else "ct-v4-" + family.split()[0].lower()
