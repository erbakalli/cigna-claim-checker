"""Conservative Cigna matching and mapping into the existing Waystar schema."""
import re
from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin, urlsplit
from cigna_output_rules import claim_output, empty_output, group_claim_outputs
from diagnostics import register_claim
from portal_loading import ClaimRequests, PortalLoadError, track_claim_requests, perform_search_action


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


def checked_money(value, label, *, allow_missing=True):
    amount = money(value)
    missing = value is None or clean(value) in ("", "--", "-")
    if isinstance(value, bool) or amount is None and (not missing or not allow_missing):
        raise ClaimDataError(f"{label} is missing or not a valid amount")
    return amount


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
        if len(parsed) not in (1, 2) or parsed[0] > parsed[-1]:
            return None, None
        return parsed[0], parsed[-1]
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
    match = re.search(r"\s+((?=[A-Za-z0-9]*\d)[A-Za-z0-9]{6,}(?:\s+\d{1,2})?)$", text)
    if not match:
        return text, ""
    return text[:match.start()].strip(), identifier(match.group(1))


def candidate_from_record(record, href):
    name, member = _patient_identity(record.get("patient", ""))
    start, end = date_range(record.get("dates of service", ""))
    claim_id = identifier(record.get("claim number"))
    if not claim_id or not name or not member or start is None or end is None:
        raise ClaimDataError("A claim result is missing its claim number, patient identity or service dates")
    return ClaimCandidate(claim_id, href, name, member,
        start, end, checked_money(record.get("amount billed"), "Claim billed amount"),
        identifier(record.get("provider-assigned account number")),
        clean(record.get("date of birth")), clean(record.get("claim status")))


def matching_candidates(visit, candidates):
    """Match identity, invoice account and exact DOS; Kantime also checks amount."""
    billed = checked_money(visit.source.get("billed"), "Input Billed")
    local_claim = clean(visit.source.get("claim #"))
    local_account = (visit.source.get("_account_number") or (local_claim if visit.search_mode == "dob_mbi" else
                     re.sub(r"\s*-\s*\d+$", "", local_claim).strip()))
    if not local_account:
        raise ClaimDataError("The input Claim # is missing")
    if visit.search_mode == "dob_mbi" and visit.dob is None:
        raise ClaimDataError("The input DOB is missing")
    matches = {}
    for candidate in candidates:
        if candidate.member_number != identifier(visit.member_number):
            continue
        if visit.search_mode == "dob_mbi":
            candidate_dob = date_range(candidate.dob)[0]
            if candidate_dob is None:
                raise ClaimDataError("The claim result DOB is missing or unreadable")
            if candidate_dob != visit.dob:
                continue
        elif normalized_name(candidate.patient_name) != normalized_name(visit.client_name):
            continue
        if (candidate.start_date, candidate.end_date) != (visit.service_date_from, visit.service_date_to):
            continue
        if not candidate.account_number or identifier(local_account) != candidate.account_number:
            continue
        # AlayaCare AR balances/revisions can carry a different amount from
        # Cigna's original submission. That difference must not hide a claim
        # with the verified patient, invoice and service dates.
        if visit.search_mode == "dob_mbi" and billed is not None and candidate.billed != billed:
            continue
        matches[(candidate.claim_id, candidate.href)] = candidate
    return list(matches.values())


def table_records(table):
    headers = [clean(value).casefold() for value in table.get_by_role("columnheader").all_inner_texts()]
    if not headers:
        return []
    values = table.get_by_role('row').evaluate_all(r'''rows => rows.filter(row =>
        !row.querySelector('th:not([scope="row"]), [role="columnheader"]')
    ).map(row => Array.from(row.querySelectorAll('th,td')).flatMap(cell =>
        [cell.innerText, ...Array(Math.max(0, (cell.colSpan || 1) - 1)).fill('')]
    ))''')
    return [dict(zip(headers, cleaned)) for row in values
            if any(cleaned := [clean(value) for value in row])]


def _settle(page):
    page.wait_for_load_state("domcontentloaded", timeout=30000)
    tracker = getattr(page, "_cigna_claim_requests", None)
    if isinstance(tracker, ClaimRequests):
        tracker.wait()
    else:
        page.wait_for_load_state("networkidle", timeout=30000)


def collect_candidates(page, cancellation, *, progress=None):
    candidates = []
    seen_pages = set()
    for page_index in range(1, 101):
        cancellation.raise_if_cancelled()
        if progress:
            progress(f'Reading results page {page_index}')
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
                if page_index > 1:
                    raise ClaimDataError("A later results page unexpectedly became empty")
                return candidates
            raise ClaimDataError("The claim results table has not loaded")
        records = table_records(table)
        required = {"claim number", "patient", "dates of service", "amount billed", "provider-assigned account number"}
        headers = [clean(x).casefold() for x in table.get_by_role("columnheader").all_inner_texts()]
        if not required.issubset(headers) or len(headers) != len(set(headers)):
            raise ClaimDataError("The claim results columns changed or are duplicated")
        if not records:
            if page_index == 1 and main.get_by_text("There are no results for the parameters chosen", exact=True).is_visible():
                return []
            raise ClaimDataError("The claim results table is empty without a confirmed no-results message")
        links = table.locator('a[href*="/app/claim/detail/"]').evaluate_all('links => links.map(link => link.href)')
        if len(records) != len(links):
            raise ClaimDataError("Unexpected claim results row structure")
        signature = tuple(links)
        if signature in seen_pages:
            raise ClaimDataError("Pagination did not advance")
        seen_pages.add(signature)
        candidates.extend(replace(candidate_from_record(row, href), page_number=page_index) for row, href in zip(records, links))
        next_page = main.get_by_role("button", name=re.compile(r'^Next page$', re.I))
        if not next_page.count() or not next_page.first.is_enabled():
            return candidates
        indicator = main.get_by_text(re.compile(r"^(?:Page )?\d+ of \d+$", re.I)).first
        old_page = indicator.inner_text()
        perform_search_action(page, lambda: next_page.first.click(timeout=10000))
        main.get_by_text(old_page, exact=True).first.wait_for(state="hidden", timeout=30000)
    raise ClaimDataError("The claim result page limit was reached")


def source_output(visit, index):
    return empty_output(visit, index, status="", technical_status="Retry later")


def payment_values(payments, remittances, paid, *, notes=None):
    """Pair claim payments with remittances without relying on table order."""
    warnings = []

    def review(message):
        if message not in warnings:
            warnings.append(message)

    def reference(value):
        text = clean(value)
        return None if text.casefold() in {'', '-', '--', 'n/a'} else text

    def payment_date(value):
        text = reference(value)
        if text is None:
            return None
        start, end = date_range(text)
        if start is None or start != end:
            review('Payment/Check Date is unreadable')
            return None
        return start.strftime('%m/%d/%Y')

    reports = list(dict.fromkeys((reference(row.get('remittance tracking number')),
                                 payment_date(row.get('payment date'))) for row in remittances))
    pairs = []
    for row in payments:
        number = reference(row.get('remittance tracking number'))
        issued = payment_date(row.get('payment issued'))
        cleared = payment_date(row.get('payment cleared'))
        if not number or not issued:
            if number:
                matches = [report for report in reports if report[0] == number]
            else:
                match_date = cleared or issued
                matches = [report for report in reports if match_date and report[1] == match_date]
                if not matches and not match_date and len(payments) == 1 and len(reports) == 1:
                    matches = reports
            if len(matches) > 1:
                review('Multiple remittances match a payment; Payment/Check details could not be uniquely identified')
                matches = []
            if matches:
                number = number or matches[0][0]
                issued = issued or matches[0][1]
        if not number or not issued:
            review('Payment/Check Number or Payment/Check Date is missing')
        if number or issued:
            pairs.append((number, issued))
    if not payments:
        pairs = reports
    if any(not n or not d for n, d in pairs) or (paid is not None and paid > 0 and not pairs):
        review('Payment/Check Number or Payment/Check Date is missing')
    if warnings and notes is not None:
        notes.append('MANUAL REVIEW REQUIRED: ' + '; '.join(warnings) +
                     '. Employee must verify Payment Details and Remittance Reports in Cigna. '
                     'Unverified fields were left blank.')
    return {
        key: (values[0] if len(values) == 1 else values or None)
        for key, values in (
            ('check_number', [number for number, _ in pairs]),
            ('check_date', [issued for _, issued in pairs]),
        )
    }


def extract_remark_codes(main, expected_codes=None):
    """Read the explanation section on every claim, including paid claims."""
    heading = main.get_by_text(re.compile(r"^\s*Explanation of Remark Codes\s*:?\s*$", re.I)).first
    # Some fully paid claims have an empty Remark Codes procedure column and
    # omit the explanation section entirely. The loaded procedure data is the
    # evidence of absence; a missing heading alone is never enough.
    if expected_codes == [] and (not heading.count() or not heading.is_visible()):
        return None
    heading.wait_for(state="visible", timeout=30000)
    lines = heading.evaluate(r"""heading => {
        const root = heading.closest('main, [role="main"]');
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        const lines = [];
        let node;
        while ((node = walker.nextNode())) {
            if (heading.contains(node) ||
                !(heading.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
            const text = node.textContent.replace(/\s+/g, ' ').trim();
            const parent = node.parentElement;
            if (!text || parent.closest('script, style, [hidden], [aria-hidden="true"]') ||
                !parent.getClientRects().length) continue;
            if (/^This information reflects our data/i.test(text)) break;
            // A subsequent section ends the explanation; short code headings
            // inside the explanation are still part of the remark data.
            if (parent.closest('h1,h2,h3,h4,h5,h6,[role="heading"]') &&
                !/^[A-Z0-9][A-Z0-9.-]{1,9}:?$/.test(text)) break;
            lines.push(text);
        }
        return lines;
    }""")
    lines = [clean(line) for line in lines if clean(line)]
    if not lines:
        raise PortalLoadError("The remark code explanations did not load. No result was accepted.")
    if len(lines) == 1 and re.fullmatch(r"no remark codes?(?: available| found| to display| apply)?\.?", lines[0], re.I):
        if expected_codes:
            raise PortalLoadError('Procedure remark codes are present but their explanations did not load.')
        return None
    explanation = '\n'.join(lines)
    for expected in expected_codes or ():
        if not re.search(r'(?<![A-Z0-9])' + re.escape(expected) + r'(?![A-Z0-9])', explanation, re.I):
            raise PortalLoadError('A procedure remark code is missing from the explanations. No result was accepted.')
    code = re.compile(r"[A-Z0-9][A-Z0-9.-]{1,9}:?")
    for index, line in enumerate(lines):
        if code.fullmatch(line) and (index + 1 == len(lines) or code.fullmatch(lines[index + 1])):
            raise PortalLoadError("A remark code explanation did not load. No result was accepted.")
    # Keep every code and its complete explanation, in the portal's order.
    # Do not infer a denial from payment amounts or discard discount remarks.
    return explanation


def extract_details(page, candidate, visit, index):
    main = page.get_by_role("main")
    # Portal headings vary independently of the claim data (and may omit the
    # number). Wait for the identity field that we validate below instead.
    main.get_by_role("rowheader", name=re.compile(
        r"^\s*Claim\s*\/\s*Reference\s+Number\s*:?\s*$", re.I
    )).wait_for(state="visible", timeout=30000)
    _settle(page)
    fields, payments, remittances, procedures = {}, [], [], []
    for table in main.get_by_role("table").all():
        pairs = table.get_by_role('row').evaluate_all(r'''rows => rows.flatMap(row => {
            const labels = row.querySelectorAll('th,[role="rowheader"]');
            const cells = row.querySelectorAll('td,[role="cell"]');
            return labels.length === 1 && cells.length === 1
                ? [[labels[0].innerText, cells[0].innerText]] : [];
        })''')
        for label, value in pairs:
            fields[clean(label).rstrip(':').casefold()] = clean(value)
        records = table_records(table)
        if records and "payment issued" in records[0]:
            payments.extend(records)
        elif records and 'remittance tracking number' in records[0] and 'payment date' in records[0]:
            remittances.extend(records)
        if records and "procedure code" in records[0]:
            procedures.extend(records)
    if identifier(fields.get("claim/reference number")) != candidate.claim_id:
        raise ClaimDataError("The detail page claim number does not match the selected claim")
    expected_name = candidate.patient_name if visit.search_mode == "dob_mbi" else visit.client_name
    if normalized_name(fields.get("patient name")) != normalized_name(expected_name):
        raise ClaimDataError("The detail page patient does not match the input")
    if visit.search_mode == "dob_mbi":
        if date_range(candidate.dob)[0] != visit.dob:
            raise ClaimDataError("The selected claim DOB does not match the input")
        for label in ("date of birth", "dob", "patient date of birth"):
            if fields.get(label) and date_range(fields[label])[0] != visit.dob:
                raise ClaimDataError("The detail page DOB does not match the input")
    actual_account = identifier(fields.get("provider generated patient account number"))
    if candidate.account_number and actual_account != candidate.account_number:
        raise ClaimDataError("The detail page account number does not match the selected claim")
    for label in ("member number", "member id", "cigna patient id", "patient id"):
        if fields.get(label) and identifier(fields[label]) != identifier(visit.member_number):
            raise ClaimDataError("The detail page member does not match the input")
    for label in ("dates of service", "date of service"):
        if fields.get(label) and date_range(fields[label]) != (visit.service_date_from, visit.service_date_to):
            raise ClaimDataError("The detail page service dates do not match the input")
    procedure_items = [item for item in procedures
                       if not any(clean(value).casefold() == 'totals' for value in item.values())]
    billed_lines = [checked_money(item.get("amount charged"), "Procedure amount charged", allow_missing=False)
                    for item in procedure_items]
    billed = sum(billed_lines, Decimal("0")) if billed_lines and all(x is not None for x in billed_lines) else candidate.billed
    if billed is not None and candidate.billed is not None and billed != candidate.billed:
        raise ClaimDataError("Procedure totals do not match the selected claim billed amount")
    if not fields.get("claim status"):
        raise ClaimDataError("The claim status did not load")
    expected_codes = None
    if procedure_items and all('remark codes' in item for item in procedure_items):
        expected_codes = list(dict.fromkeys(code for item in procedure_items
            for code in re.split(r'[\s,;]+', clean(item['remark codes'])) if code not in ('', '-', '--')))
    elif procedure_items and not any('remark' in key for item in procedure_items for key in item):
        # Verified in Cigna: claims with no remarks omit the whole column as
        # well as the explanation section. Loaded, reconciled procedures are
        # required; a missing heading alone never proves absence.
        expected_codes = []
    remarks = extract_remark_codes(main, expected_codes)
    reasons = list(dict.fromkeys(reason for reason in (
        remarks, fields.get("denial reason"), fields.get("reason for non-payment")
    ) if reason))
    notes = [fields["notes"]] if fields.get("notes") else []
    input_billed = checked_money(visit.source.get("billed"), "Input Billed")
    if visit.search_mode == "member" and input_billed is not None and billed is not None and input_billed != billed:
        notes.append(f"Billed amount mismatch: input ${input_billed:,.2f}; Cigna ${billed:,.2f}.")
    paid = checked_money(fields.get("claim amount paid"), "Claim amount paid")
    values = {
        "patient_name": fields.get("patient name", "").replace("View Coverage", "").strip(),
        "billed": billed, "paid": paid,
        "status": fields.get("claim status"), "finalized_date": fields.get("date processed"),
        "received_date": fields.get("date received"),
        "denial_reason": "\n".join(reasons) or None,
    }
    values.update(payment_values(payments, remittances, paid, notes=notes))
    values['notes'] = '\n'.join(notes) or None
    return claim_output(visit, candidate, values, index)


@dataclass
class CandidateCache:
    candidates: list | None = None
    scope: tuple | None = None


def process_visit(page, visit, index, cancellation, *, cache=None, progress=None):
    scope = (visit.search_mode, identifier(visit.member_number), normalized_name(visit.client_name),
             visit.dob, visit.service_date_from, visit.service_date_to)
    if cache is None or cache.candidates is None or cache.scope != scope:
        candidates = collect_candidates(page, cancellation, progress=progress)
        if cache is not None:
            cache.candidates = candidates
            cache.scope = scope
    else:
        candidates = cache.candidates
    # Refilter for this row's Claim # even when patient/DOS results are cached.
    matches = matching_candidates(visit, candidates)
    if not matches:
        if progress:
            progress('No matching claim for this invoice and service dates')
        return empty_output(visit, index)
    # Waystar keeps every fully matched claim of the invoice, rather than
    # arbitrarily selecting the first. Read each and align its numbered fields.
    records = []
    if len(matches) == 1:
        if progress:
            progress('Reading claim 1/1: details, remark codes and payments')
        records.append(_open_candidate(page, matches[0], visit, index, cancellation))
    else:
        # Keep Playwright on its owning thread. Open up to three real claim
        # links before reading, so their pages load concurrently in tabs.
        for offset in range(0, len(matches), 3):
            with ExitStack() as cleanup:
                opened = []
                for number, candidate in enumerate(matches[offset:offset + 3], offset + 1):
                    cancellation.raise_if_cancelled()
                    if progress:
                        progress(f'Opening claim {number}/{len(matches)} (up to 3 tabs)')
                    detail = _open_candidate_tab(page, candidate, index, cancellation)
                    cleanup.callback(detail.close)
                    opened.append((number, candidate, detail))
                for number, candidate, detail in opened:
                    cancellation.raise_if_cancelled()
                    register_claim(candidate.claim_id, index)
                    if progress:
                        progress(f'Reading claim {number}/{len(matches)}: details, remark codes and payments')
                    records.append(extract_details(detail, candidate, visit, index))
    return group_claim_outputs(records)


def _open_candidate(page, candidate, visit, index, cancellation):
    detail = _open_candidate_tab(page, candidate, index, cancellation)
    try:
        return extract_details(detail, candidate, visit, index)
    finally:
        detail.close()


def _open_candidate_tab(page, candidate, index, cancellation):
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
        old = main.get_by_text(re.compile(r"^(?:Page )?\d+ of \d+$", re.I)).first.inner_text()
        perform_search_action(page, lambda: button.first.click(timeout=10000))
        main.get_by_text(old, exact=True).first.wait_for(state="hidden", timeout=30000)
        _settle(page)
    indicator = main.get_by_text(re.compile(r'^(?:Page )?\d+ of \d+$', re.I)).first
    current_page = int(re.search(r'\d+', indicator.inner_text()).group()) if indicator.count() else 1
    if current_page > candidate.page_number:
        first = main.get_by_role('button', name=re.compile(r'^First page$', re.I))
        if not first.count() or not first.first.is_enabled():
            raise ClaimDataError('Cannot return to the matching claim results page')
        change_page(first)
        current_page = 1
    for _ in range(candidate.page_number - current_page):
        change_page(main.get_by_role("button", name=re.compile(r'^Next page$', re.I)))
    links = page.locator('a[href*="/app/claim/detail/"]')
    addresses = links.evaluate_all('links => links.map(link => link.href)')
    positions = [index for index, address in enumerate(addresses) if address == candidate.href]
    if len(positions) != 1:
        raise ClaimDataError("The unique claim link is no longer available")
    # Ctrl-click the actual claim number. Its details get a temporary tab while
    # the filtered/paginated search stays intact for other matching claims.
    with page.context.expect_page(timeout=10000) as opened:
        links.nth(positions[0]).click(modifiers=["Control"], timeout=10000)
    detail = opened.value
    try:
        track_claim_requests(detail)
        cancellation.raise_if_cancelled()
        return detail
    except BaseException:
        detail.close()
        raise
