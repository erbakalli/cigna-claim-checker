"""Search AlayaCare visits, read matching Cigna claims and save the output."""
from urllib.parse import urlsplit
from datetime import date, datetime
import re
from kantime_engine.cancellation import CancellationRequested
from claim_details import process_visit, source_output, ClaimDataError, SEARCH_URL
from cigna_output_rules import manual_review_output
from output_writer import ClaimsOutputError, write_claims_workbook
from diagnostics import ACTIVE_LOGGER, new_logger, log_exception, register_visit
from cigna_run_state import DurableRun
from portal_loading import PortalAuthError, PortalLoadError, track_claim_requests, perform_search_action
import time


class SearchStepError(RuntimeError):
    """A useful error without patient values or Playwright call logs."""

    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def _step(label, action):
    logger = ACTIVE_LOGGER.get()
    started = time.monotonic()
    if logger:
        logger.info("step.started", label)
    try:
        return action()
    except (CancellationRequested, PortalAuthError):
        raise
    except Exception as error:
        if logger:
            log_exception(logger, "step.failed", error, label)
        detail = str(error) if isinstance(error, (PortalLoadError, SearchStepError)) else type(error).__name__
        raise SearchStepError(f"{label}: {detail}", retryable=_retryable(error)) from None
    finally:
        if logger:
            logger.info("step.ended", label, duration_ms=int((time.monotonic() - started) * 1000))


def _retryable(error):
    return getattr(error, "retryable", False) or type(error).__name__ in {
        "TimeoutError", "TargetClosedError", "ConnectionError", "ConnectionResetError", "BrowserSessionError"}


SEARCH_HOST = "cignaforhcp.cigna.com"
SEARCH_PATH = "/app/claim/search"


def is_search_page(page):
    url = urlsplit(str(page.url))
    return url.scheme == "https" and url.hostname == SEARCH_HOST and url.port in (None, 443) and url.path.rstrip("/") == SEARCH_PATH


def _read_date(field):
    value = field.input_value().strip()
    for pattern in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            pass
    return None


def apply_service_dates(page, start, end, cancellation):
    if not isinstance(start, date) or not isinstance(end, date) or start > end:
        raise ValueError("A valid Service Date From/To range is required for each visit.")
    if not is_search_page(page):
        raise ValueError("Open Cigna Claims search before setting dates.")
    main = page.get_by_role("main")
    cancellation.raise_if_cancelled()
    combo = main.get_by_role("combobox")
    if not combo.is_visible():
        _step("Opening Claim details", lambda: main.get_by_role("button", name="Claim details", exact=True).click(timeout=10000))
    cancellation.raise_if_cancelled()
    def choose_service():
        if not page.locator("#service").is_checked():
            main.get_by_text("of Service", exact=True).click(timeout=10000)
        if not page.locator("#service").is_checked():
            raise ValueError("Date of service mode was not selected")
    _step("Selecting dates of service", choose_service)
    _step("Selecting Custom date range", lambda: combo.select_option(label="Custom date range", timeout=10000))
    fields = (page.locator("#dateFilterFrom"), page.locator("#dateFilterTo"))
    unchanged = tuple(_read_date(field) for field in fields) == (start, end)
    for field, value, label in zip(fields, (start, end), ("From", "To")):
        cancellation.raise_if_cancelled()
        formatted = value.isoformat() if field.get_attribute("type") == "date" else value.strftime("%m/%d/%Y")
        _step(f"Filling service date {label}", lambda: field.fill(formatted, timeout=10000))
        _step(f"Confirming service date {label}", lambda: field.press("Tab", timeout=10000))
        if _read_date(field) != value or field.get_attribute("aria-invalid") == "true":
            raise SearchStepError(f"Cigna did not accept service date {label}")
    cancellation.raise_if_cancelled()
    apply = main.get_by_role("button", name="Apply", exact=True)
    if apply.is_enabled():
        _step("Applying service dates", lambda: perform_search_action(page, lambda: apply.click(timeout=10000)))
    elif unchanged:
        # Consecutive visits may use the same interval. Close an unchanged filter.
        _step("Closing unchanged date filter", lambda: main.get_by_role("button", name="Cancel", exact=True).click(timeout=10000))
    else:
        raise SearchStepError("The date filter Apply button is disabled")


def submit_patient_search(page, first_name, last_name, member_number, cancellation,
                          service_date_from=None, service_date_to=None, *, dob=None):
    values = (first_name.strip(), last_name.strip(), member_number.strip())
    if dob is not None and (not isinstance(dob, date) or not values[2]):
        raise SearchStepError("A valid DOB and MBI are required for Kantime.")
    if dob is None and not all(values):
        raise ValueError("First name, last name and Member Number are required.")
    if not is_search_page(page):
        raise ValueError("Open the Cigna Claims search page and complete login/MFA before starting.")
    cancellation.raise_if_cancelled()
    track_claim_requests(page, reset=True)
    def select_mode():
        if dob is not None:
            radio = page.get_by_role("radio", name="Date of birth/Cigna patient ID", exact=True)
            if not radio.is_checked():
                radio.check(timeout=10000)
            if not radio.is_checked():
                raise SearchStepError("Date of birth/Cigna patient ID mode was not selected.")
            return
        if not page.locator("#idName").is_checked():
            page.get_by_text("Name/Cigna patient ID", exact=True).click(timeout=10000)
        if not page.locator("#idName").is_checked():
            raise ValueError("Patient search mode was not selected")
    mode_label = "Date of birth/Cigna patient ID" if dob is not None else "Name/Cigna patient ID"
    _step(f"Selecting {mode_label}", select_mode)
    if dob is not None:
        # Some portal versions remove name inputs when DOB/ID mode is selected.
        for selector in ("#firstName", "#lastName"):
            cancellation.raise_if_cancelled()
            field = page.locator(selector)
            if field.count() == 1 and field.is_visible():
                _step("Clearing previous name", lambda: field.fill("", timeout=10000))
        fields = (("#memberId", values[2]),)
    else:
        fields = zip(("#firstName", "#lastName", "#memberId"), values)
    for selector, value in fields:
        cancellation.raise_if_cancelled()
        field = page.locator(selector)
        # Retain verified form values across rows, but always submit a fresh search.
        if field.input_value() != value:
            _step(f"Filling {selector}", lambda: field.fill(value, timeout=10000))
        if field.input_value() != value:
            raise ValueError("Cigna did not retain a search field. Review the form and retry.")
    cancellation.raise_if_cancelled()
    if dob is not None:
        # DOB also appears in the radio labels. Match only the visible date/text input.
        dob_field = page.get_by_label(re.compile(r"date of birth|\bDOB\b", re.I)).and_(
            page.locator('input:not([type="radio"]):not([type="checkbox"]):visible'))
        def fill_dob():
            if dob_field.count() != 1:
                raise SearchStepError("The Cigna DOB input could not be uniquely identified. Review the search form.")
            formatted = dob.isoformat() if dob_field.get_attribute("type") == "date" else dob.strftime("%m/%d/%Y")
            if _read_date(dob_field) != dob:
                dob_field.fill(formatted, timeout=10000)
                dob_field.press("Tab", timeout=10000)
            if _read_date(dob_field) != dob or dob_field.get_attribute("aria-invalid") == "true":
                raise SearchStepError("Cigna did not accept DOB.")
        _step("Filling and confirming DOB", fill_dob)
    cancellation.raise_if_cancelled()
    if not is_search_page(page):
        raise ValueError("The browser left the Cigna search page. Sign in again before retrying.")
    # Scope to the claim form: the site header also has a Search button.
    _step("Clicking the claim Search button", lambda:
          perform_search_action(page, lambda:
              page.get_by_role("main").get_by_role("button", name="Search", exact=True).click(timeout=10000)))
    if service_date_from is not None or service_date_to is not None:
        cancellation.raise_if_cancelled()
        # The portal creates its filter controls only after the patient search.
        _step("Waiting for Claim details", lambda:
              page.get_by_role("main").get_by_role("button", name="Claim details", exact=True).wait_for(state="visible", timeout=30000))
        apply_service_dates(page, service_date_from, service_date_to, cancellation)


def run_patient_searches(session, patients, start_index, cancellation, events, pause_seconds=1,
                         input_path=None, prior_rows=(), run_id=None, state_root=None,
                         max_attempts=3, retry_delay=2, output_dir=None, batch_limit=None):
    """Recover durable rows; retry transient read failures; checkpoint every visit."""
    stage = "Preparing diagnostics and saved progress"
    rows = {}
    logger = durable = token = current_record = None
    current_visit, current_index = None, None
    terminal = ("error", None, "The worker stopped unexpectedly")

    def checkpoint(row):
        if durable is not None and current_record is not None:
            durable.commit(current_record, row)
        rows[row["Sr #"]] = row
        if input_path is not None:
            path = write_claims_workbook(input_path, rows=[rows[key] for key in sorted(rows)], output_dir=output_dir)
            events.put(("output", None, path))
        events.put(("record", None, row))

    try:
        variant = "kantime" if patients and patients[0].search_mode == "dob_mbi" else "alaya"
        logger = new_logger(input_path, variant_id=variant) if input_path is not None else None
        token = ACTIVE_LOGGER.set(logger)
        if logger:
            logger.bind_row({"file": str(input_path)}, 0)
            events.put(("log", None, logger.path))
        rows = {row["Sr #"]: dict(row) for row in prior_rows}
        if run_id:
            durable = DurableRun(run_id, input_path, state_root)
            rows = durable.records()
            if logger:
                logger.bind_run(run_id)
        for saved in rows.values():
            events.put(("record", None, saved))
        # Rebuild Excel from committed DB results after a crash during export.
        if rows and input_path is not None:
            stage = "Restoring the Claims output workbook"
            path = write_claims_workbook(input_path, rows=[rows[key] for key in sorted(rows)], output_dir=output_dir)
            events.put(("output", None, path))
        cancellation.raise_if_cancelled()
        stage = "Preparing Excel rows"
        events.put(('analyzing', None, 'Analyzing Excel: preparing remaining rows in source order...'))
        indexed = durable.pending_visits() if durable else list(enumerate(patients, start_index))
        if durable and patients:
            indexed = [(index, patients[0] if index == start_index else patient) for index, patient in indexed]
        entries = sorted(indexed, key=lambda item: item[0])
        if batch_limit is not None:
            if type(batch_limit) is not int or not 1 <= batch_limit <= 1000:
                raise ValueError("Claims per batch must be between 1 and 1000, or blank for all.")
            entries = entries[:batch_limit]
        events.put(('plan', None, len(entries)))
        sequence = iter(enumerate(entries))
        page = None
        while True:
            pair = next(sequence, None)
            if pair is None:
                break
            position, (index, patient) = pair
            if durable:
                current_record, _ = durable.next_visit(index)
                if current_record is None:
                    raise SearchStepError('A planned visit could not be claimed; reload the input to recover')
            current_visit, current_index = patient, index
            cancellation.raise_if_cancelled()
            if logger:
                logger.clear_row()
                register_visit(logger, patient, index)
            if patient.service_date_from is None or patient.service_date_to is None:
                raise SearchStepError("The visit is missing Service Date From/To")
            dates = (patient.service_date_from, patient.service_date_to)
            prefix = f'Row {index + 1} ({position + 1}/{len(entries)} remaining)'
            prefix += f' | {dates[0]:%m/%d/%Y}-{dates[1]:%m/%d/%Y}'
            def report_progress(message):
                events.put(('progress', index, f'{prefix} | {message}'))
            auth_refreshed = False
            for attempt in range(1, max_attempts + 1):
                cancellation.raise_if_cancelled()
                if logger:
                    logger.set_attempt(attempt)
                    logger.info("row.started", "Checking visit", durable=True)
                try:
                    stage = f"Connecting for visit {index + 1}"
                    if page is None:
                        page = session.attach(is_search_page)
                    if attempt > 1 or not is_search_page(page):
                        page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=30000)
                    if auth_refreshed and not is_search_page(page):
                        raise PortalAuthError()
                    stage = f"Searching visit {index + 1}"
                    events.put(("searching", index, patient))
                    search_options = {}
                    if patient.search_mode == "dob_mbi":
                        if not isinstance(patient.dob, date):
                            raise SearchStepError("The Kantime visit is missing a valid DOB.")
                        search_options["dob"] = patient.dob
                    elif patient.search_mode != "member":
                        raise SearchStepError("The patient search mode is unsupported. Reload the input.")
                    report_progress('Searching row and applying exact service dates')
                    submit_patient_search(page, patient.first_name, patient.last_name,
                                          patient.member_number, cancellation,
                                          *dates, **search_options)
                    stage = f"Reading the matching claim for visit {index + 1}"
                    events.put(("reading", index, patient))
                    row = process_visit(page, patient, index, cancellation, progress=report_progress)
                    break
                except CancellationRequested:
                    raise
                except Exception as error:
                    if logger:
                        log_exception(logger, "row.attempt_failed", error, stage)
                    refresh_auth = isinstance(error, PortalAuthError) and not auth_refreshed
                    if attempt >= max_attempts or (not refresh_auth and not _retryable(error)):
                        # A bad claim must not stop unrelated input rows. Keep
                        # auth, browser connection and persistence failures at
                        # run level; never publish a mismatched claim as valid.
                        row_failure = (stage.startswith(('Searching visit ', 'Reading the matching claim '))
                                       and not isinstance(error, PortalAuthError)
                                       and (isinstance(error, (ClaimDataError, SearchStepError, PortalLoadError))
                                            or _retryable(error)))
                        if row_failure:
                            detail = str(error) if isinstance(error, (ClaimDataError, SearchStepError, PortalLoadError)) else type(error).__name__
                            row = manual_review_output(patient, index, detail)
                            report_progress('Manual review required; saving note and continuing to next row')
                            try:
                                session.detach()
                            except Exception as cleanup_error:
                                if logger:
                                    log_exception(logger, 'browser.detach_failed', cleanup_error)
                            page = None
                            break
                        raise
                    if refresh_auth:
                        auth_refreshed = True
                        events.put(("retry", index, "Cigna returned HTTP 401. Refreshing the session once before retrying..."))
                    else:
                        events.put(("retry", index, f"Temporary portal error. Retrying visit {index + 1} ({attempt + 1}/{max_attempts})..."))
                    if logger:
                        logger.warning("row.retrying", "Restoring the Cigna search session", next_attempt=attempt + 1)
                    if not cancellation.wait(retry_delay * attempt):
                        raise CancellationRequested("Stopped")
                    try:
                        session.detach()
                    except Exception as cleanup_error:
                        if logger:
                            log_exception(logger, "browser.detach_failed", cleanup_error)
                    page = None
            cancellation.raise_if_cancelled()
            stage = "Saving the Claims output workbook"
            report_progress('Saving visit result and Excel output')
            checkpoint(row)
            if logger:
                logger.info("row.completed", "Visit result saved", durable=True,
                            disposition=row.get("AutomationStatus"))
            events.put(("submitted", index, patient))
            current_visit, current_index, current_record = None, None, None
            if position + 1 < len(entries) and not cancellation.wait(pause_seconds):
                raise CancellationRequested("Stopped")
        cancellation.raise_if_cancelled()
        terminal = ("finished", None, None)
    except CancellationRequested:
        terminal = ("stopped", None, None)
    except Exception as error:
        if logger:
            try:
                log_exception(logger, "run.failed", error, stage)
            except Exception:
                pass
        detail = str(error) if isinstance(error, (SearchStepError, ClaimDataError, PortalLoadError, ClaimsOutputError)) else f"{stage}: {type(error).__name__}"
        if current_visit is not None and stage not in {"Saving the Claims output workbook", "Restoring the Claims output workbook"}:
            try:
                row = source_output(current_visit, current_index)
                row.update(AutomationStatus="Retry later", LastError=detail)
                checkpoint(row)
            except Exception:
                detail += "; the partial output could not be saved"
        terminal = ("auth_required" if isinstance(error, PortalAuthError) else "error", None, detail)
    finally:
        try:
            session.detach()
        except Exception as error:
            if logger:
                try:
                    log_exception(logger, "browser.detach_failed", error)
                except Exception:
                    pass
        if durable:
            try:
                durable.finish(terminal[0])
            except Exception:
                terminal = ("error", None, "Saved run status could not be finalized; reload the input to recover")
            finally:
                try:
                    durable.close()
                except Exception:
                    terminal = ("error", None, "Saved run database could not be closed cleanly")
        if token is not None:
            ACTIVE_LOGGER.reset(token)
        if logger:
            try:
                logger.close(status=terminal[0])
            except Exception:
                terminal = ("error", None, "Execution log could not be finalized; check saved output")
        events.put(terminal)
