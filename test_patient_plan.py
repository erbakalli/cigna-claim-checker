import queue
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from alayacare_input import PatientSearch, AlayaCareReport
from cigna_run_state import prepare_run
from cigna_search import run_patient_searches
from claim_details import CandidateCache, process_visit
from kantime_engine.cancellation import CancellationToken
from openpyxl import load_workbook


class PatientPlanTests(unittest.TestCase):
    def visits(self):
        first = PatientSearch('Alpha Person', 'Alpha', 'Person', 'U00000101', 2,
            service_date_from=date(2026, 1, 10), service_date_to=date(2026, 1, 10), source={'claim #': '101', 'billed': 100})
        other = replace(first, client_name='Beta Person', first_name='Beta', member_number='U00000201',
                        source_row=3, source={'claim #': '102', 'billed': 100})
        repeated = replace(first, source_row=4, service_date_from=date(2026, 1, 3),
                           service_date_to=date(2026, 1, 3), source={'claim #': '103', 'billed': 100})
        return first, other, repeated

    def test_row_mode_searches_each_source_row_with_exact_dates_and_one_second_pause(self):
        session = MagicMock()
        session.attach.return_value.url = 'https://cignaforhcp.cigna.com/app/claim/search'
        events, token = queue.Queue(), CancellationToken()
        def output(page, visit, index, cancel, **kwargs):
            return {'Sr #': index + 1, 'AutomationStatus': 'Done'}
        with patch('cigna_search.submit_patient_search') as submit, \
             patch('cigna_search.process_visit', side_effect=output) as process, \
             patch.object(token, 'wait', return_value=True) as wait:
            run_patient_searches(session, self.visits(), 0, token, events)
        self.assertEqual([call.args[2] for call in process.call_args_list], [0, 1, 2])
        self.assertEqual(submit.call_count, 3)
        self.assertEqual([call.args[5:7] for call in submit.call_args_list],
                         [(v.service_date_from, v.service_date_to) for v in self.visits()])
        self.assertEqual([call.args for call in wait.call_args_list], [(1,), (1,)])
        self.assertEqual(list(events.queue)[-1][0], 'finished')

    def test_cached_candidates_are_discarded_when_service_dates_change(self):
        cache = CandidateCache()
        with patch('claim_details.collect_candidates', return_value=[]) as collect:
            for index, visit in enumerate(self.visits()[::2]):
                process_visit(MagicMock(), visit, index, CancellationToken(), cache=cache)
        self.assertEqual(collect.call_count, 2)

    def test_cached_candidates_are_collected_once_but_each_visit_is_matched_separately(self):
        cache = CandidateCache()
        cancellation = CancellationToken()
        with patch('claim_details.collect_candidates', return_value=[]) as collect:
            for index, visit in enumerate([self.visits()[0], replace(self.visits()[0], source={'claim #': 'OTHER'})]):
                self.assertEqual(process_visit(MagicMock(), visit, index, cancellation, cache=cache)['Claim status'], 'Not Found')
        collect.assert_called_once()

    def test_row_retry_submits_fresh_search_without_result_cache(self):
        session = MagicMock()
        session.attach.return_value.url = 'https://cignaforhcp.cigna.com/app/claim/search'
        events = queue.Queue()
        calls = []
        def output(page, visit, index, token, **kwargs):
            self.assertNotIn('cache', kwargs)
            calls.append(index)
            if len(calls) == 1:
                raise TimeoutError()
            return {'Sr #': index + 1, 'AutomationStatus': 'Done'}
        with patch('cigna_search.submit_patient_search') as submit, patch('cigna_search.process_visit', side_effect=output):
            run_patient_searches(session, self.visits()[::2], 0, CancellationToken(), events, 0, retry_delay=0)
        self.assertEqual(calls, [0, 0, 1])
        self.assertEqual(submit.call_count, 3)
        self.assertEqual(list(events.queue)[-1][0], 'finished')

    def test_each_row_searches_independently_and_output_keeps_source_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'input.xlsx'
            source.write_bytes(b'unchanged original')
            report = AlayaCareReport(self.visits(), 3, 'Claims')
            run_id, _, _ = prepare_run(source, report, root)
            session = MagicMock()
            session.attach.return_value.url = 'https://cignaforhcp.cigna.com/app/claim/search'
            events = queue.Queue()
            order = []
            def output(page, visit, index, token, **kwargs):
                order.append(index)
                return {'Sr #': index + 1, 'InvoiceNumber': visit.source['claim #'], 'AutomationStatus': 'Done'}
            with patch('cigna_search.submit_patient_search') as submit, patch('cigna_search.apply_service_dates') as dates, patch('cigna_search.process_visit', side_effect=output):
                run_patient_searches(session, report.patients, 0, CancellationToken(), events, 0, source, (), run_id, root)
            self.assertEqual(order, [0, 1, 2])
            self.assertEqual(submit.call_count, 3)
            self.assertEqual([call.args[5:7] for call in submit.call_args_list],
                             [(v.service_date_from, v.service_date_to) for v in report.patients])
            dates.assert_not_called()
            self.assertEqual(prepare_run(source, report, root)[1], 3)
            path = [payload for event, _, payload in events.queue if event == 'output'][-1]
            book = load_workbook(path)
            try:
                self.assertEqual([book['Claims'].cell(row, 1).value for row in range(2, 5)], [1, 2, 3])
                self.assertEqual([book['Claims'].cell(row, 7).value for row in range(2, 5)], ['101', '102', '103'])
            finally:
                book.close()

    def test_stop_after_first_row_resumes_only_unfinished_visits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'input.xlsx'
            source.write_bytes(b'original')
            report = AlayaCareReport(self.visits(), 3, 'Claims')
            run_id, _, _ = prepare_run(source, report, root)
            token = CancellationToken()
            class StopEvents(queue.Queue):
                def put(self, event):
                    super().put(event)
                    if event[0] == 'submitted':
                        token.cancel()
            events = StopEvents()
            session = MagicMock()
            session.attach.return_value.url = 'https://cignaforhcp.cigna.com/app/claim/search'
            def output(page, visit, index, cancel, **kwargs):
                return {'Sr #': index + 1, 'AutomationStatus': 'Done'}
            with patch('cigna_search.submit_patient_search'), patch('cigna_search.process_visit', side_effect=output):
                run_patient_searches(session, report.patients, 0, token, events, 0, source, (), run_id, root)
            self.assertEqual(list(events.queue)[-1][0], 'stopped')
            _, index, records = prepare_run(source, report, root)
            self.assertEqual(index, 1)
            self.assertEqual(set(records), {1})
            resumed = queue.Queue()
            with patch('cigna_search.submit_patient_search'), patch('cigna_search.process_visit', side_effect=output) as process:
                run_patient_searches(session, report.patients, index, CancellationToken(), resumed, 0, source, (), run_id, root)
            self.assertEqual([call.args[2] for call in process.call_args_list], [1, 2])
            self.assertEqual(list(resumed.queue)[-1][0], 'finished')
