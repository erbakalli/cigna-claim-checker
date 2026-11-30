import unittest
from decimal import Decimal

from claim_details import payment_values


class PaymentDetailsTests(unittest.TestCase):
    def test_reports_are_matched_by_cleared_date_instead_of_row_order(self):
        values = payment_values([
            {'remittance tracking number': '--', 'payment issued': '09/12/2026', 'payment cleared': '09/16/2026'},
            {'remittance tracking number': '--', 'payment issued': '10/06/2026', 'payment cleared': '10/09/2026'},
        ], [
            {'remittance tracking number': '0000002', 'payment date': '10/09/2026'},
            {'remittance tracking number': '0000001', 'payment date': '09/16/2026'},
        ], Decimal('1792'))
        self.assertEqual(values['check_number'], ['0000001', '0000002'])
        self.assertEqual(values['check_date'], ['09/12/2026', '10/06/2026'])

    def test_direct_reference_and_issued_date_take_priority(self):
        self.assertEqual(payment_values([
            {'remittance tracking number': '0000789', 'payment issued': '02/25/2026'},
        ], [], Decimal('250')), {'check_number': '0000789', 'check_date': '02/25/2026'})

    def test_missing_issued_date_uses_report_for_the_same_reference(self):
        self.assertEqual(payment_values([
            {'remittance tracking number': '0000789', 'payment issued': '--'},
        ], [{'remittance tracking number': '0000789', 'payment date': '02/28/2026'}], Decimal('250')),
            {'check_number': '0000789', 'check_date': '02/28/2026'})

    def test_remittance_only_page_preserves_reference_and_date(self):
        self.assertEqual(payment_values([], [
            {'remittance tracking number': '0000789', 'payment date': '02/28/2026'},
        ], Decimal('250')), {'check_number': '0000789', 'check_date': '02/28/2026'})

    def test_ambiguous_reports_are_flagged_without_guessing(self):
        notes = []
        values = payment_values([
                {'remittance tracking number': '--', 'payment issued': '02/25/2026', 'payment cleared': '02/28/2026'},
            ], [
                {'remittance tracking number': '0001', 'payment date': '02/28/2026'},
                {'remittance tracking number': '0002', 'payment date': '02/28/2026'},
            ], Decimal('250'), notes=notes)
        self.assertIsNone(values['check_number'])
        self.assertEqual(values['check_date'], '02/25/2026')
        self.assertIn('Multiple remittances', notes[0])

    def test_paid_claim_missing_payment_data_requires_manual_review(self):
        for payments in ([], [{'remittance tracking number': '--', 'payment issued': '02/25/2026'}]):
            with self.subTest(payments=payments):
                notes = []
                values = payment_values(payments, [], Decimal('250'), notes=notes)
                self.assertIsNone(values['check_number'])
                self.assertEqual(values['check_date'], '02/25/2026' if payments else None)
                self.assertIn('MANUAL REVIEW REQUIRED', notes[0])

    def test_report_with_different_payment_date_is_not_assigned(self):
        notes = []
        values = payment_values([
                {'remittance tracking number': '--', 'payment issued': '02/25/2026', 'payment cleared': '02/28/2026'},
            ], [{'remittance tracking number': '0001', 'payment date': '03/04/2026'}], Decimal('250'), notes=notes)
        self.assertIsNone(values['check_number'])
        self.assertIn('MANUAL REVIEW REQUIRED', notes[0])

    def test_unpaid_claim_does_not_invent_payment_data(self):
        self.assertEqual(payment_values([], [], Decimal('0')), {'check_number': None, 'check_date': None})

    def test_invalid_payment_date_is_not_exported(self):
        notes = []
        values = payment_values([{'remittance tracking number': '0001', 'payment issued': 'bad date'}], [], Decimal('250'), notes=notes)
        self.assertEqual(values['check_number'], '0001')
        self.assertIsNone(values['check_date'])
        self.assertIn('unreadable', notes[0])
