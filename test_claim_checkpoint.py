import queue
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch
from openpyxl import load_workbook
from alayacare_input import PatientSearch
from cigna_search import run_patient_searches
from claim_details import ClaimDataError
from kantime_engine.cancellation import CancellationToken


class ClaimCheckpointTests(unittest.TestCase):
    def test_batch_limit_and_blank_all(self):
        visits = [PatientSearch("Test Person", "Test", "Person", "000123", index + 2,
            service_date_from=date(2026, 1, index + 1), service_date_to=date(2026, 1, index + 1))
            for index in range(3)]
        for limit, expected in ((1, 1), (None, 3)):
            with self.subTest(limit=limit):
                session = MagicMock()
                session.attach.return_value.url = "https://cignaforhcp.cigna.com/app/claim/search"
                events = queue.Queue()
                with patch("cigna_search.submit_patient_search"), patch("cigna_search.process_visit",
                    side_effect=lambda page, patient, index, cancel, **kwargs:
                        {"Sr #": index + 1, "AutomationStatus": "Done"}) as process:
                    run_patient_searches(session, visits, 0, CancellationToken(), events,
                                         pause_seconds=0, batch_limit=limit)
                self.assertEqual(process.call_count, expected)
                self.assertEqual(sum(e[0] == "submitted" for e in events.queue), expected)
                self.assertEqual(list(events.queue)[-1][0], "finished")

    def test_failure_saves_partial_output_and_retry_replaces_error_row(self):
        visits = [PatientSearch("Test Person", "Test", "Person", "000123", index + 2,
            service_date_from=date(2026, 1, index + 1), service_date_to=date(2026, 1, index + 1),
            source={"claim #": str(index + 1), "billed": 100}) for index in range(2)]
        session = MagicMock()
        session.attach.return_value.url = "https://cignaforhcp.cigna.com/app/claim/search"
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.xlsx"
            source.write_bytes(b"original input is never rewritten")
            events = queue.Queue()
            with patch("cigna_search.submit_patient_search"), patch("cigna_search.process_visit", side_effect=[
                {"Sr #": 1, "Claim ID / TRN": "000456", "AutomationStatus": "Done"},
                ClaimDataError("Detail identity mismatch")]):
                run_patient_searches(session, visits, 0, CancellationToken(), events, 0, source)
            emitted = list(events.queue)
            prior = [event[2] for event in emitted if event[0] == "record"]
            path = [event[2] for event in emitted if event[0] == "output"][-1]
            self.assertEqual(prior[0]["AutomationStatus"], "Done")
            self.assertEqual(prior[1]["AutomationStatus"], "Manual review")
            self.assertIn('MANUAL REVIEW REQUIRED', prior[1]['Note(s)/ Follow Up'])
            self.assertEqual(emitted[-1][0], 'finished')
            retry_events = queue.Queue()
            with patch("cigna_search.submit_patient_search"), patch("cigna_search.process_visit", return_value={
                "Sr #": 2, "Claim ID / TRN": "000457", "AutomationStatus": "Done"}):
                run_patient_searches(session, visits[1:], 1, CancellationToken(), retry_events, 0, source, prior)
            book = load_workbook(path)
            data = list(book["Claims"].iter_rows(values_only=True))
            book.close()
            self.assertEqual(len(data), 3)
            self.assertEqual(data[2][data[0].index("Claim ID / TRN")], "000457")
            self.assertEqual(data[2][data[0].index("AutomationStatus")], "Done")
            self.assertEqual(source.read_bytes(), b"original input is never rewritten")
