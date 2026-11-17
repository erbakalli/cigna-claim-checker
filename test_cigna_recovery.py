import queue
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch
from alayacare_input import PatientSearch, AlayaCareReport
from cigna_run_state import prepare_run, DurableRun, app_paths
from cigna_search import run_patient_searches
from claim_details import ClaimDataError
from diagnostics import new_logger, register_visit, log_exception
from kantime_engine.cancellation import CancellationToken


class RecoveryTests(unittest.TestCase):
    def report(self):
        return AlayaCareReport(tuple(PatientSearch("PRIVATE PATIENT ALPHA", "PRIVATE", "PATIENT ALPHA",
            "SECRET-MEMBER-001", index + 2, service_date_from=date(2026, 1, index + 1),
            service_date_to=date(2026, 1, index + 1), source={"claim #": str(index + 1), "billed": 100})
            for index in range(2)), 2, "Claims")

    def test_crash_reopens_at_unfinished_row_and_state_is_encrypted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.xlsx"
            source.write_bytes(b"source snapshot identity")
            report = self.report()
            run_id, index, records = prepare_run(source, report, root)
            self.assertEqual(index, 0)
            state = DurableRun(run_id, source, root)
            record, visit = state.next_visit()
            state.commit(record, {"Sr #": 1, "Claim ID / TRN": "SECRET-CLAIM-001", "AutomationStatus": "Done"})
            pending, _ = state.next_visit()  # IN_PROGRESS at process death.
            self.assertEqual(pending.index, 1)
            state.close()
            resumed, index, records = prepare_run(source, report, root)
            self.assertEqual(resumed, run_id)
            self.assertEqual(index, 1)
            self.assertEqual(records[1]["AutomationStatus"], "Done")
            state = DurableRun(run_id, source, root)
            self.assertEqual(state.next_visit()[0].index, 1)
            state.finish("stopped")
            state.close()
            data = app_paths(root).database.read_bytes()
            self.assertNotIn(b"SECRET-MEMBER-001", data)
            self.assertNotIn(b"PRIVATE PATIENT ALPHA", data)
            self.assertNotIn(b"SECRET-CLAIM-001", data)
            source.write_bytes(b"changed input")
            with self.assertRaises(ValueError):
                DurableRun(run_id, source, root)

    def test_transient_error_retries_without_duplicate_completed_rows(self):
        report = self.report()
        session = MagicMock()
        session.attach.return_value.url = "https://cignaforhcp.cigna.com/app/claim/search"
        events = queue.Queue()
        with patch("cigna_search.submit_patient_search"), patch("cigna_search.process_visit", side_effect=[
            TimeoutError(), {"Sr #": 1, "AutomationStatus": "Done"}]) as process:
            run_patient_searches(session, report.patients[:1], 0, CancellationToken(), events,
                                 pause_seconds=0, retry_delay=0)
        self.assertEqual(process.call_count, 2)
        self.assertEqual(sum(event[0] == "submitted" for event in events.queue), 1)
        self.assertTrue(any(event[0] == "retry" for event in events.queue))
        self.assertEqual(list(events.queue)[-1][0], "finished")

    def test_identity_mismatch_is_not_retried(self):
        session = MagicMock()
        session.attach.return_value.url = "https://cignaforhcp.cigna.com/app/claim/search"
        events = queue.Queue()
        with patch("cigna_search.submit_patient_search"), patch("cigna_search.process_visit", side_effect=ClaimDataError("Identity mismatch")) as process:
            run_patient_searches(session, self.report().patients[:1], 0, CancellationToken(), events, 0, retry_delay=0)
        self.assertEqual(process.call_count, 1)
        self.assertEqual(list(events.queue)[-1][0], "error")

    def test_logger_preserves_stack_without_patient_values(self):
        with tempfile.TemporaryDirectory() as directory:
            logger = new_logger(root=directory)
            register_visit(logger, self.report().patients[0], 0)
            logger.info("test", "PRIVATE PATIENT ALPHA SECRET-MEMBER-001")
            try:
                raise ValueError("PRIVATE PATIENT ALPHA SECRET-MEMBER-001")
            except ValueError as error:
                log_exception(logger, "test.error", error)
            logger.close()
            data = logger.path.read_text(encoding="utf-8")
            self.assertNotIn("SECRET-MEMBER-001", data)
            self.assertNotIn("PRIVATE PATIENT ALPHA", data)
            self.assertIn("test_logger_preserves_stack_without_patient_values", data)
            self.assertIn("ValueError", data)

    def test_excel_export_failure_does_not_requery_committed_claim_on_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.xlsx"
            source.write_bytes(b"source identity")
            report = self.report()
            run_id, _, _ = prepare_run(source, report, root)
            session = MagicMock()
            session.attach.return_value.url = "https://cignaforhcp.cigna.com/app/claim/search"
            with patch("cigna_search.submit_patient_search"), patch("cigna_search.process_visit", return_value={
                "Sr #": 1, "AutomationStatus": "Done"}), patch("cigna_search.write_claims_workbook", side_effect=OSError()):
                run_patient_searches(session, report.patients, 0, CancellationToken(), queue.Queue(),
                    0, source, (), run_id, root)
            _, index, records = prepare_run(source, report, root)
            self.assertEqual(index, 1)
            self.assertEqual(records[1]["AutomationStatus"], "Done")
            with patch("cigna_search.submit_patient_search"), patch("cigna_search.process_visit", return_value={
                "Sr #": 2, "AutomationStatus": "Done"}) as process:
                run_patient_searches(session, report.patients[1:], 1, CancellationToken(), queue.Queue(),
                    0, source, (), run_id, root)
            self.assertEqual(process.call_count, 1)
            _, index, records = prepare_run(source, report, root)
            self.assertEqual(index, 2)
            self.assertEqual(len(records), 2)
