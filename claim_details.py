"""Conservative Cigna matching and mapping into the existing Waystar schema."""
import re
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin, urlsplit
from cigna_output_rules import claim_output, empty_output, group_claim_outputs
from diagnostics import register_claim


SEARCH_URL = "https://cignaforhcp.cigna.com/app/claim/search"


class ClaimDataError(RuntimeError):
    pass


def clean(value):
    return " ".join(str(value if value is not None else "").split())


def identifier(value):
    text = clean(value)
    if not text:
        return ""
    if re.fullmatch(r"\d+(?:\.0+)?(?:[eE]\+?\d+)?", text):
        number = Decimal(text)
        if number == number.to_integral_value():
            return format(number, "f").split(".")[0] if ("." in text or "e" in text.lower()) else text
    return re.sub(r"\s+", "", text).upper()


def money(value):
    if value is None or clean(value) in ("", "--", "-"):
        return None
    text = clean(value).replace("$", "").replace(",", "")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        result = Decimal(text)
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def normalized_name(value):
    value = clean(value).replace("View Coverage", "").strip()
    if "," in value:
        last, first = value.split(",", 1)
        value = first + " " + last
    return clean(value).casefold()


def date_range(value):
    dates = re.findall(r"\b\d{1,2}/\d{1,2}/\d{4}\b", clean(value))
    if not dates:
        return None, None
    try:
        parsed = [datetime.strptime(item, "%m/%d/%Y").date() for item in dates]
        return min(parsed), max(parsed)
    except ValueError:
        return None, None


@dataclass(frozen=True)
class ClaimCandidate:
    claim_id: str
    href: str
    patient_name: str
    member_number: str
    start_date: object
    end_date: object
    billed: Decimal | None
    account_number: str = ""
    dob: str = ""
    status: str = ""
    page_number: int = 1


def _patient_identity(value):
    # Cigna displays the subscriber ID and dependent suffix separated by a space.
    text = clean(value)
    match = re.search(r"\s+([A-Za-z]?\d{6,}(?:\s+\d{1,2})?)$", text)
    if not match:
        return text, ""
    return text[:match.start()].strip(), identifier(match.group(1))


def candidate_from_record(record, href):
    name, member = _patient_identity(record.get("patient", ""))
    start, end = date_range(record.get("dates of service", ""))
    return ClaimCandidate(identifier(record.get("claim number")), href, name, member,
        start, end, money(record.get("amount billed")),
        identifier(record.get("provider-assigned account number")),
        clean(record.get("date of birth")), clean(record.get("claim status")))


def matching_candidates(visit, candidates):
    """Match the AlayaCare invoice account, member, patient and exact DOS."""
    billed = money(visit.source.get("billed"))
    local_claim = clean(visit.source.get("claim #"))
    local_account = re.sub(r"\s*-\s*\d+$", "", local_claim).strip()
    if not local_account:
        return []
    matches = {}
    for candidate in candidates:
        if candidate.member_number != identifier(visit.member_number):
            continue
        if normalized_name(candidate.patient_name) != normalized_name(visit.client_name):
            continue
        if (candidate.start_date, candidate.end_date) != (visit.service_date_from, visit.service_date_to):
            continue
        if not candidate.account_number or identifier(local_account) != candidate.account_number:
            continue
        if billed is not None and candidate.billed != billed:
            continue
        matches[(candidate.claim_id, candidate.href)] = candidate
    return list(matches.values())


def table_records(table):
    headers = [clean(value).casefold() for value in table.get_by_role("columnheader").all_inner_texts()]
    records = []
    if not headers:
        return records
    for row in table.get_by_role("row").all():
        if row.get_by_role("columnheader").count():
            continue
        values = []
        for cell in row.locator("th, td").all():
            text = clean(cell.inner_text())
            span = int(cell.get_attribute("colspan") or "1")
            values.extend([text] + [""] * (span - 1))
        if any(values):
            records.append(dict(zip(headers, values)))
    return records


def _settle(page):
    # Wait for SPA requests after Search/Apply/page changes before reading rows.
    # A timeout is an error; never interpret an unfinished request as Not Found.
    page.wait_for_load_state("networkidle", timeout=30000)


def collect_candidates(page, cancellation):
    candidates = []
    seen_pages = set()
    for page_index in range(1, 101):
        cancellation.raise_if_cancelled()
        _settle(page)
        main = page.get_by_role("main")
        # Cigna can finish its requests before Angular renders the empty state.
        # Wait for a real results header or its explicit no-results message.
        main.get_by_role("columnheader", name="Claim number", exact=True).or_(
            main.get_by_text("There are no results for the parameters chosen", exact=True)
        ).first.wait_for(state="visible", timeout=30000)
        tables = main.get_by_role("table").all()
        table = next((item for item in tables if "claim number" in
                     [clean(x).casefold() for x in item.get_by_role("columnheader").all_inner_texts()]), None)
        if table is None:
            if main.get_by_text("There are no results for the parameters chosen", exact=True).is_visible():
                return candidates
            raise ClaimDataError("The claim results table has not loaded")
        records = table_records(table)
        links = []
        for row in table.get_by_role("row").all():
            link = row.locator('a[href*="/app/claim/detail/"]')
            if link.count():
                links.append(urljoin(SEARCH_URL, link.first.get_attribute("href")))
        if len(records) != len(links):
            raise ClaimDataError("Unexpected claim results row structure")
        signature = tuple(links)
        if signature in seen_pages:
            raise ClaimDataError("Pagination did not advance")
        seen_pages.add(signature)
        candidates.extend(replace(candidate_from_record(row, href), page_number=page_index) for row, href in zip(records, links))
        next_page = main.get_by_role("button", name="Next page", exact=True)
        if not next_page.count() or not next_page.first.is_enabled():
            return candidates
        indicator = main.get_by_text(re.compile(r"^Page \d+ of \d+$")).first
        old_page = indicator.inner_text()
        next_page.first.click(timeout=10000)
        main.get_by_text(old_page, exact=True).first.wait_for(state="hidden", timeout=30000)
    raise ClaimDataError("The claim result page limit was reached")


def source_output(visit, index):
    return empty_output(visit, index, status="", technical_status="Retry later")


def extract_details(page, candidate, visit, index):
    main = page.get_by_role("main")
    main.get_by_role("heading", name=f"Claim {candidate.claim_id}", exact=True).wait_for(state="visible", timeout=30000)
    _settle(page)
    fields, payments, procedures = {}, [], []
    for table in main.get_by_role("table").all():
        for row in table.get_by_role("row").all():
            labels = row.get_by_role("rowheader")
            cells = row.get_by_role("cell")
            if labels.count() == 1 and cells.count() == 1:
                key = clean(labels.inner_text()).rstrip(":").casefold()
                fields[key] = clean(cells.inner_text())
        records = table_records(table)
        if records and "payment issued" in records[0]:
            payments.extend(records)
        if records and "procedure code" in records[0]:
            procedures.extend(records)
    if identifier(fields.get("claim/reference number")) != candidate.claim_id:
        raise ClaimDataError("The detail page claim number does not match the selected claim")
    if normalized_name(fields.get("patient name")) != normalized_name(visit.client_name):
        raise ClaimDataError("The detail page patient does not match the input")
    actual_account = identifier(fields.get("provider generated patient account number"))
    if candidate.account_number and actual_account != candidate.account_number:
        raise ClaimDataError("The detail page account number does not match the selected claim")
    billed_lines = [money(item.get("amount charged")) for item in procedures
                    if not any(clean(value).casefold() == "totals" for value in item.values())]
    billed = sum(billed_lines, Decimal("0")) if billed_lines and all(x is not None for x in billed_lines) else candidate.billed
    if billed is not None and candidate.billed is not None and billed != candidate.billed:
        raise ClaimDataError("Procedure totals do not match the selected claim billed amount")
    if not fields.get("claim status"):
        raise ClaimDataError("The claim status did not load")
    values = {
        "patient_name": fields.get("patient name", "").replace("View Coverage", "").strip(),
        "billed": billed, "paid": money(fields.get("claim amount paid")),
        "status": fields.get("claim status"), "finalized_date": fields.get("date processed"),
        "received_date": fields.get("date received"),
        "denial_reason": fields.get("denial reason") or fields.get("reason for non-payment"),
        "notes": fields.get("notes"),
        "check_number": [item.get("remittance tracking number") or None for item in payments],
        "check_date": [item.get("payment issued") or None for item in payments],
    }
    # A single payment date remains a real date cell in the existing writer.
    for key in ("check_number", "check_date"):
        if not any(values[key]):
            values[key] = None
        elif len(values[key]) == 1:
            values[key] = values[key][0]
    return claim_output(visit, candidate, values, index)


def process_visit(page, visit, index, cancellation):
    candidates = collect_candidates(page, cancellation)
    matches = matching_candidates(visit, candidates)
    if not matches:
        return empty_output(visit, index)
    # Waystar keeps every fully matched claim of the invoice, rather than
    # arbitrarily selecting the first. Read each and align its numbered fields.
    records = [_open_candidate(page, candidate, visit, index, cancellation) for candidate in matches]
    return group_claim_outputs(records)


def _open_candidate(page, candidate, visit, index, cancellation):
    register_claim(candidate.claim_id, index)
    parsed = urlsplit(candidate.href)
    if parsed.scheme != "https" or parsed.hostname != "cignaforhcp.cigna.com" or parsed.port not in (None, 443) or not parsed.path.startswith("/app/claim/detail/"):
        raise ClaimDataError("The selected claim link is outside Cigna")
    cancellation.raise_if_cancelled()
    # Pagination may have moved past the match. Return to the exact results page
    # containing its link, then click the actual claim-number link.
    main = page.get_by_role("main")
    def change_page(button):
        cancellation.raise_if_cancelled()
        old = main.get_by_text(re.compile(r"^Page \d+ of \d+$")).first.inner_text()
        button.first.click(timeout=10000)
        main.get_by_text(old, exact=True).first.wait_for(state="hidden", timeout=30000)
        _settle(page)
    first = main.get_by_role("button", name="First page", exact=True)
    if first.count() and first.first.is_enabled():
        change_page(first)
    for _ in range(candidate.page_number - 1):
        change_page(main.get_by_role("button", name="Next page", exact=True))
    links = [link for link in page.locator('a[href*="/app/claim/detail/"]').all()
             if urljoin(SEARCH_URL, link.get_attribute("href")) == candidate.href]
    if len(links) != 1:
        raise ClaimDataError("The unique claim link is no longer available")
    # Ctrl-click the actual claim number. Its details get a temporary tab while
    # the filtered/paginated search stays intact for other matching claims.
    with page.context.expect_page(timeout=10000) as opened:
        links[0].click(modifiers=["Control"], timeout=10000)
    detail = opened.value
    try:
        cancellation.raise_if_cancelled()
        return extract_details(detail, candidate, visit, index)
    finally:
        detail.close()
