"""Waystar Claims output rules, adapted only for the Cigna field names.

Reference: waystar_claim_checker/application.py claim_output,
fill_rejected_amounts and not_found_output; Kantime reporting grouping rules.
"""
from datetime import date, datetime
from decimal import Decimal


CURRENCY_COLUMNS = {"Visit/Supply/Expense", "Amount", "PaidAmount", "Adj.", "Balance", "Billed Amount", "Paid amount"}
DATE_COLUMNS = {"Invoice Date", "DOB", "StartDate", "EndDate", "Finalized Date", "Payment/Check Date"}
GROUPED_COLUMNS = {"Claim ID / TRN", "Billed Amount", "Paid amount", "Claim status",
                   "Current Reason for Non - Payment", "Note(s)/ Follow Up", "Denial Reason",
                   "Finalized Date", "Payment/Check Number", "Payment/Check Date"}
COMPLETED_STATUSES = {'Done', 'Manual review'}


def manual_review_output(visit, index, detail):
    """Finish this source row without publishing unverified portal data."""
    row = base_output(visit, index)
    notes = [str(visit.source['comment'])] if visit.source.get('comment') else []
    notes.append('MANUAL REVIEW REQUIRED: ' + detail +
                 '. Employee must verify this invoice and service dates in Cigna. '
                 'Unverified claim data was not exported.')
    row.update({'AutomationStatus': 'Manual review', 'LastError': detail,
                'Note(s)/ Follow Up': '\n'.join(notes), 'Claim status': ''})
    return row


def base_output(visit, index):
    source = visit.source
    start, end = visit.service_date_from, visit.service_date_to
    dates = f"{start:%m/%d/%Y} - {end:%m/%d/%Y}" if start and end else ""
    return {"Sr #": index + 1, "PatientName": visit.client_name,
            "Office": source.get("office") or source.get("agency") or source.get("branch name"),
            "Payor": source.get("payor"), "VisitDate": dates,
            "InvoiceNumber": source.get("claim #"), "Invoice Date": source.get("invoice date"),
            "Units": source.get("units"), "Amount": source.get("billed"),
            "AltPatientID": visit.member_number, "DOB": source.get("dob"),
            "StartDate": start, "EndDate": end,
            "Last Action Taken": source.get("last action taken") or source.get("lat"),
            "Recheck": source.get("recheck")}


def claim_output(visit, candidate, values, index):
    row = base_output(visit, index)
    billed, paid = values.get("billed"), values.get("paid")
    status = values.get("status", "").strip()
    if status.casefold() == "suspense":
        status = "PENDING"
    difference = billed - paid if billed is not None and paid is not None else None
    amount = visit.source.get("billed")
    if amount is None or not str(amount).strip():
        amount = billed
    reason = values.get("denial_reason")
    check_number = values.get("check_number") or ("--" if paid == 0 else None)
    row.update({
        "PatientName": values.get("patient_name") or visit.client_name,
        "InvoiceNumber": candidate.account_number,
        "Invoice Date": values.get("received_date") or row.get("Invoice Date"),
        "Visit/Supply/Expense": billed, "Amount": amount,
        "PaidAmount": paid, "Adj.": difference, "Balance": difference,
        "Pay. Status": status, "TRN": candidate.claim_id,
        "Note(s)/ Follow Up": values.get("notes"), "DOB": candidate.dob or row.get("DOB"),
        "Claim ID / TRN": candidate.claim_id, "Billed Amount": billed, "Paid amount": paid,
        "Claim status": status, "Current Reason for Non - Payment": reason,
        "Denial Reason": reason, "Finalized Date": values.get("finalized_date"),
        "Payment/Check Number": check_number, "Payment/Check Date": values.get("check_date"),
        "AutomationStatus": "Done", "LastError": None,
    })
    # Exactly the Waystar exception: missing currency values become zero for
    # Rejected/Return to provider, not for every unpaid or denied claim.
    if status.casefold() in {"return to provider", "rejected"}:
        for key in CURRENCY_COLUMNS:
            if row.get(key) is None or row.get(key) == "":
                row[key] = 0
    return row


def empty_output(visit, index, status="Not Found", technical_status="Done", error=None):
    row = base_output(visit, index)
    amount = visit.source.get("billed")
    notes = []
    if status == "Not Found":
        notes.append("Not Found in Cigna. Patient and invoice data shown from input.")
    if visit.source.get("comment"):
        notes.append(str(visit.source["comment"]))
    row.update({"Visit/Supply/Expense": amount, "Billed Amount": amount,
                "Balance": visit.source.get("balance"), "Note(s)/ Follow Up": "\n".join(notes),
                "Claim status": status, "Pay. Status": status if status == "Not Found" else None,
                "AutomationStatus": technical_status, "LastError": error})
    return row


def group_claim_outputs(records):
    """One input row; aligned claim numbering, preserving blanks and zeroes."""
    if len(records) == 1:
        return dict(records[0])
    combined = {}
    for key in set().union(*(record.keys() for record in records)):
        values = [record.get(key) for record in records]
        if not any(value is not None and value != "" for value in values):
            continue
        if key not in GROUPED_COLUMNS and all(value == values[0] for value in values):
            combined[key] = values[0]
            continue
        lines = []
        for index, value in enumerate(values, 1):
            if isinstance(value, (list, tuple)):
                # Preserve payment positions within each numbered claim.
                # Reuse the writer's date/number formatting instead of a Python repr.
                from output_writer import _cell_value
                text = _cell_value(value, key).replace("\n", "\n   ")
            elif value is None or value == "":
                text = ""
            elif key in CURRENCY_COLUMNS:
                text = f"${Decimal(str(value)):,.2f}"
            elif key in DATE_COLUMNS:
                parsed = value
                if isinstance(value, str):
                    for pattern in ("%m/%d/%Y", "%Y-%m-%d"):
                        try:
                            parsed = datetime.strptime(value, pattern).date()
                            break
                        except ValueError:
                            pass
                text = parsed.strftime("%m/%d/%Y") if isinstance(parsed, (date, datetime)) else str(value)
            else:
                text = str(value)
            lines.append(f"{index}. {text}")
        combined[key] = "\n".join(lines)
    return combined
