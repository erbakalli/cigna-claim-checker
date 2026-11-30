"""Row failures go to staff review without contaminating other claim results."""
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from openpyxl import load_workbook
import test_cigna_recovery as fixtures
from cigna_search import run_patient_searches, SearchStepError
from cigna_run_state import prepare_run
from claim_details import ClaimDataError
from portal_loading import PortalLoadError
from kantime_engine.cancellation import CancellationToken


class WorkerReviewTests(unittest.TestCase):
    def test_row_errors_save_notes_continue_and_do_not_repeat_on_resume(self):
        errors = [ClaimDataError('The detail page claim number does not match the selected claim'),
                  ClaimDataError('Patient identity mismatch'),
                  ClaimDataError('Pagination did not advance'),
                  PortalLoadError('A procedure remark code is missing from the explanations'),
                  TimeoutError(), SearchStepError('Cigna did not accept service date From')]
        for error in errors:
            with self.subTest(error=str(error)), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / 'input.xlsx'
                source.write_bytes(b'synthetic input')
                report = fixtures.RecoveryTests().report()
                run_id, _, _ = prepare_run(source, report, root)
                session = MagicMock()
                session.attach.return_value.url = 'https://cignaforhcp.cigna.com/app/claim/search'
                events = queue.Queue()
                calls = []
                def read(page, visit, index, token, **kwargs):
                    calls.append(index)
                    if index == 0:
                        raise error
                    return {'Sr #': 2, 'Claim ID / TRN': 'VERIFIED-2', 'AutomationStatus': 'Done'}
                with patch('cigna_search.submit_patient_search'), patch('cigna_search.process_visit', side_effect=read):
                    run_patient_searches(session, report.patients, 0, CancellationToken(), events,
                                         0, source, (), run_id, root, retry_delay=0)
                self.assertEqual(list(events.queue)[-1], ('finished', None, None))
                _, next_index, rows = prepare_run(source, report, root)
                self.assertEqual(next_index, 2)
                self.assertEqual(rows[1]['AutomationStatus'], 'Manual review')
                self.assertIn('MANUAL REVIEW REQUIRED', rows[1]['Note(s)/ Follow Up'])
                for key in ('Claim ID / TRN', 'Paid amount', 'Billed Amount', 'Denial Reason', 'Payment/Check Number'):
                    self.assertIsNone(rows[1].get(key))
                self.assertEqual(rows[2]['Claim ID / TRN'], 'VERIFIED-2')
                self.assertEqual(calls[-1], 1)
                path = [payload for event, _, payload in events.queue if event == 'output'][-1]
                book = load_workbook(path)
                try:
                    data = list(book['Claims'].values)
                    self.assertEqual(len(data), 3)
                    self.assertEqual(data[1][data[0].index('AutomationStatus')], 'Manual review')
                    self.assertIn('MANUAL REVIEW REQUIRED', data[1][data[0].index('Note(s)/ Follow Up')])
                finally:
                    book.close()

    def test_connection_failure_still_pauses_without_marking_all_rows_reviewed(self):
        events = queue.Queue()
        session = MagicMock()
        session.attach.side_effect = ConnectionError()
        with patch('cigna_search.submit_patient_search') as submit:
            run_patient_searches(session, fixtures.RecoveryTests().report().patients, 0,
                                 CancellationToken(), events, 0, retry_delay=0)
        submit.assert_not_called()
        self.assertEqual(list(events.queue)[-1][0], 'error')
        records = [payload for event, _, payload in events.queue if event == 'record']
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['AutomationStatus'], 'Retry later')
