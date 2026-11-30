"""Failure-injection checks for cancellation, retry, export and durable state."""
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from openpyxl import load_workbook
from kantime_engine.cancellation import CancellationToken
from cigna_run_state import prepare_run
from cigna_search import run_patient_searches
from output_writer import write_claims_workbook
import test_cigna_recovery as fixtures


class AlayaReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.report = fixtures.RecoveryTests().report()
        self.session = MagicMock()
        self.session.attach.return_value.url = 'https://cignaforhcp.cigna.com/app/claim/search'

    def test_exhausted_timeout_saves_manual_review_never_not_found(self):
        events = queue.Queue()
        with patch('cigna_search.submit_patient_search'), patch('cigna_search.process_visit', side_effect=TimeoutError()) as process:
            run_patient_searches(self.session, self.report.patients[:1], 0, CancellationToken(), events,
                                 pause_seconds=0, retry_delay=0)
        self.assertEqual(process.call_count, 3)
        record = next(payload for event, _, payload in events.queue if event == 'record')
        self.assertEqual(record['AutomationStatus'], 'Manual review')
        self.assertEqual(record['Claim status'], '')
        self.assertIn('TimeoutError', record['LastError'])
        self.assertEqual(list(events.queue)[-1][0], 'finished')
        self.session.detach.assert_called()

    def test_stop_after_read_does_not_mark_uncommitted_visit_done(self):
        token = CancellationToken()
        events = queue.Queue()
        def stop_during_read(*args, **kwargs):
            token.cancel()
            return {'Sr #': 1, 'AutomationStatus': 'Done'}
        with patch('cigna_search.submit_patient_search'), patch('cigna_search.process_visit', side_effect=stop_during_read):
            run_patient_searches(self.session, self.report.patients, 0, token, events, pause_seconds=0)
        self.assertFalse(any(event == 'record' for event, _, _ in events.queue))
        self.assertEqual(list(events.queue)[-1][0], 'stopped')

    def test_stop_after_committed_visit_resumes_only_remaining_visit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'input.xlsx'
            source.write_bytes(b'synthetic source identity')
            run_id, _, _ = prepare_run(source, self.report, root)
            token = CancellationToken()
            class Events(queue.Queue):
                def put(inner, item, *args, **kwargs):
                    super().put(item, *args, **kwargs)
                    if item[0] == 'submitted':
                        token.cancel()
            events = Events()
            with patch('cigna_search.submit_patient_search'), patch('cigna_search.process_visit', return_value={
                    'Sr #': 1, 'AutomationStatus': 'Done'}):
                run_patient_searches(self.session, self.report.patients, 0, token, events, 0, source, (), run_id, root)
            self.assertEqual(list(events.queue)[-1][0], 'stopped')
            resumed_id, next_index, rows = prepare_run(source, self.report, root)
            self.assertEqual(resumed_id, run_id)
            self.assertEqual(next_index, 1)
            self.assertEqual(len(rows), 1)
            with patch('cigna_search.submit_patient_search'), patch('cigna_search.process_visit', return_value={
                    'Sr #': 2, 'AutomationStatus': 'Done'}) as process:
                run_patient_searches(self.session, self.report.patients[1:], 1, CancellationToken(), queue.Queue(),
                                     0, source, (), run_id, root)
            self.assertEqual(process.call_count, 1)
            self.assertEqual(prepare_run(source, self.report, root)[1], 2)

    def test_failed_export_preserves_previous_workbook_and_removes_temp_file(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.xlsx'
            output = write_claims_workbook(source, rows=[{'Sr #': 1, 'AutomationStatus': 'Done'}])
            before = output.read_bytes()
            with patch('output_writer.Workbook.save', side_effect=OSError('Disk full')):
                with self.assertRaises(OSError):
                    write_claims_workbook(source, rows=[{'Sr #': 2, 'AutomationStatus': 'Done'}])
            self.assertEqual(output.read_bytes(), before)
            self.assertEqual(list(output.parent.glob('*.xlsx')), [output])

    def test_both_output_files_locked_reports_error_without_corrupting_old_output(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.xlsx'
            output = write_claims_workbook(source, rows=[{'Sr #': 1, 'AutomationStatus': 'Done'}])
            before = output.read_bytes()
            with patch('output_writer.Path.replace', side_effect=PermissionError('Locked')):
                with self.assertRaises(PermissionError):
                    write_claims_workbook(source, rows=[{'Sr #': 2, 'AutomationStatus': 'Done'}])
            self.assertEqual(output.read_bytes(), before)
            self.assertEqual(list(output.parent.glob('*.xlsx')), [output])

    def test_fresh_run_does_not_reuse_completed_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'input.xlsx'
            source.write_bytes(b'synthetic source identity')
            original, _, _ = prepare_run(source, self.report, root)
            new, index, rows = prepare_run(source, self.report, root, fresh=True)
            self.assertNotEqual(original, new)
            self.assertEqual(index, 0)
            self.assertEqual(rows, {})
