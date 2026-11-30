import unittest
from dataclasses import replace
from unittest.mock import MagicMock, patch

from claim_details import process_visit, ClaimDataError
from kantime_engine.cancellation import CancellationToken, CancellationRequested
import test_claim_details as fixtures


class ClaimTabBatchTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.ClaimDetailsTests()
        fixture.setUp()
        self.visit, self.candidate = fixture.visit, fixture.candidate

    def candidates(self, count):
        return [replace(self.candidate, claim_id=f'{i:06d}', href=self.candidate.href + str(i))
                for i in range(1, count + 1)]

    def test_batches_never_exceed_three_and_preserve_claim_order(self):
        for count in (1, 2, 3, 4, 7):
            with self.subTest(count=count):
                live, reads, opened = set(), [], []
                def open_tab(page, candidate, index, token):
                    tab = MagicMock()
                    live.add(tab)
                    opened.append(tab)
                    tab.close.side_effect = lambda t=tab: live.remove(t)
                    return tab
                def read(tab, candidate, visit, index):
                    reads.append(len(live))
                    return {'Sr #': 1, 'Claim ID / TRN': candidate.claim_id, 'AutomationStatus': 'Done'}
                with patch('claim_details.collect_candidates', return_value=self.candidates(count)), \
                     patch('claim_details._open_candidate_tab', side_effect=open_tab), \
                     patch('claim_details.extract_details', side_effect=read):
                    row = process_visit(MagicMock(), self.visit, 0, CancellationToken())
                self.assertEqual(reads, [min(3, count - (i // 3) * 3) for i in range(count)])
                self.assertFalse(live)
                for tab in opened:
                    tab.close.assert_called_once()
                expected = '\n'.join(f'{i}. {i:06d}' for i in range(1, count + 1)) if count > 1 else '000001'
                self.assertEqual(row['Claim ID / TRN'], expected)

    def test_read_failure_closes_every_tab_in_current_batch(self):
        tabs = [MagicMock() for _ in range(3)]
        with patch('claim_details.collect_candidates', return_value=self.candidates(7)), \
             patch('claim_details._open_candidate_tab', side_effect=tabs) as opened, \
             patch('claim_details.extract_details', side_effect=ClaimDataError('Wrong identity')):
            with self.assertRaises(ClaimDataError):
                process_visit(MagicMock(), self.visit, 0, CancellationToken())
        self.assertEqual(opened.call_count, 3)
        for tab in tabs:
            tab.close.assert_called_once()

    def test_stop_closes_tabs_without_opening_next_batch(self):
        token = CancellationToken()
        tabs = [MagicMock() for _ in range(3)]
        def read(*args):
            token.cancel()
            return {'Sr #': 1, 'AutomationStatus': 'Done'}
        with patch('claim_details.collect_candidates', return_value=self.candidates(7)), \
             patch('claim_details._open_candidate_tab', side_effect=tabs) as opened, \
             patch('claim_details.extract_details', side_effect=read):
            with self.assertRaises(CancellationRequested):
                process_visit(MagicMock(), self.visit, 0, token)
        self.assertEqual(opened.call_count, 3)
        for tab in tabs:
            tab.close.assert_called_once()

    def test_open_failure_closes_already_opened_tabs(self):
        tab = MagicMock()
        with patch('claim_details.collect_candidates', return_value=self.candidates(3)), \
             patch('claim_details._open_candidate_tab', side_effect=[tab, TimeoutError()]), \
             patch('claim_details.extract_details') as read:
            with self.assertRaises(TimeoutError):
                process_visit(MagicMock(), self.visit, 0, CancellationToken())
        tab.close.assert_called_once()
        read.assert_not_called()
