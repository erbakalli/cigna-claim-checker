import unittest
from datetime import date
from decimal import Decimal
from dataclasses import replace
from unittest.mock import MagicMock, patch
from alayacare_input import PatientSearch
from claim_details import ClaimCandidate, ClaimDataError, candidate_from_record, matching_candidates, extract_details, process_visit, collect_candidates
from kantime_engine.cancellation import CancellationToken


class ClaimDetailsTests(unittest.TestCase):
    def test_empty_results_wait_for_explicit_portal_state(self):
        page = MagicMock()
        main = page.get_by_role.return_value
        main.get_by_role.return_value.all.return_value = []
        main.get_by_text.return_value.is_visible.return_value = True
        self.assertEqual(collect_candidates(page, CancellationToken()), [])
        main.get_by_role.return_value.or_.return_value.first.wait_for.assert_called_once_with(
            state="visible", timeout=30000)

    def setUp(self):
        self.visit = PatientSearch("Test Person", "Test", "Person", "U00000101", 2,
            service_date_from=date(2026, 2, 19), service_date_to=date(2026, 2, 19),
            source={"claim #": "00123 - 0", "billed": Decimal("300"), "paid": 999})
        self.candidate = candidate_from_record({
            "claim number": "000456", "patient": "Person, Test U000001 01",
            "dates of service": "02/19/2026-02/19/2026", "amount billed": "$300.00",
            "provider-assigned account number": "00123", "date of birth": "01/01/1970",
            "claim status": "PROCESSED",
        }, "https://cignaforhcp.cigna.com/app/claim/detail/000456")

    def test_match_requires_invoice_member_exact_dates_and_available_amount(self):
        self.assertEqual(matching_candidates(self.visit, [self.candidate]), [self.candidate])
        for changes in ({"account_number": "OTHER"}, {"member_number": "OTHER"},
                        {"start_date": date(2026, 2, 18)}, {"billed": Decimal("301")},
                        {"patient_name": "Another Person"}):
            with self.subTest(changes=changes):
                self.assertEqual(matching_candidates(self.visit, [replace(self.candidate, **changes)]), [])
        # Internal Control # is not silently used instead of the verified account rule.
        self.visit.source["internal control #"] = "DIFFERENT"
        self.assertEqual(matching_candidates(self.visit, [self.candidate]), [self.candidate])

    def label_table(self, values):
        table = MagicMock()
        rows = []
        for label, value in values.items():
            row = MagicMock()
            header, cell = MagicMock(), MagicMock()
            header.count.return_value = cell.count.return_value = 1
            header.inner_text.return_value, cell.inner_text.return_value = label, value
            row.get_by_role.side_effect = lambda role, h=header, c=cell: h if role == "rowheader" else c
            rows.append(row)
        table.get_by_role.return_value.all.return_value = rows
        return table

    def detail_fixture(self, claim_id="000456"):
        page, main = MagicMock(), MagicMock()
        page.get_by_role.return_value = main
        info = self.label_table({"Claim/Reference Number:": claim_id,
            "Patient Name:": "Test Person View Coverage",
            "Provider Generated Patient Account Number:": "00123",
            "Date Received:": "02/21/2026", "Date Processed:": "02/25/2026", "Claim Status:": "PROCESSED"})
        payment_info = self.label_table({"Claim amount paid:": "$250.00", "Total provider payment": "$9,999.00"})
        payments, procedures = MagicMock(), MagicMock()
        payments.get_by_role.return_value.all.return_value = []
        procedures.get_by_role.return_value.all.return_value = []
        main.get_by_role.return_value.all.return_value = [info, payment_info, payments, procedures]
        records = {info: [], payment_info: [],
            payments: [{"payment issued": "02/25/2026", "remittance tracking number": "0000789"}],
            procedures: [{"procedure code": "S0001", "amount charged": "$100.00"},
                         {"procedure code": "S0002", "amount charged": "$200.00"},
                         {"procedure code": "Totals", "amount charged": "$300.00"}]}
        return page, records

    def test_detail_mapping_uses_claim_payment_not_bulk_provider_payment(self):
        page, records = self.detail_fixture()
        with patch("claim_details.table_records", side_effect=records.__getitem__):
            row = extract_details(page, self.candidate, self.visit, 0)
        self.assertEqual(row["Billed Amount"], Decimal("300"))
        self.assertEqual(row["Paid amount"], Decimal("250"))
        self.assertEqual(row["PaidAmount"], Decimal("250"))
        self.assertEqual(row["Balance"], Decimal("50"))
        self.assertEqual(row["TRN"], "000456")
        self.assertEqual(row["Payment/Check Number"], "0000789")
        self.assertEqual(row["AutomationStatus"], "Done")
        self.assertIsNone(row["Denial Reason"])

    def test_wrong_detail_claim_is_never_exported_as_done(self):
        page, records = self.detail_fixture(claim_id="999999")
        with patch("claim_details.table_records", side_effect=records.__getitem__), self.assertRaises(ClaimDataError):
            extract_details(page, self.candidate, self.visit, 0)

    def test_all_fully_matching_claims_are_preserved_in_one_invoice_row(self):
        second = replace(self.candidate, claim_id="000457", href=self.candidate.href + "7")
        with patch("claim_details.collect_candidates", return_value=[self.candidate, second]), \
             patch("claim_details._open_candidate", side_effect=[
                 {"Sr #": 1, "Claim ID / TRN": "000456", "Paid amount": Decimal("250"), "AutomationStatus": "Done"},
                 {"Sr #": 1, "Claim ID / TRN": "000457", "Paid amount": None, "AutomationStatus": "Done"}]) as read:
            row = process_visit(MagicMock(), self.visit, 0, CancellationToken())
        self.assertEqual(read.call_count, 2)
        self.assertEqual(row["Claim ID / TRN"], "1. 000456\n2. 000457")
        self.assertEqual(row["Paid amount"], "1. $250.00\n2. ")
