"""Malformed portal data must never become a completed/Not Found result."""
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch
import unittest
import test_claim_details as fixtures
from claim_details import ClaimDataError, candidate_from_record, extract_details, matching_candidates
from cigna_output_rules import claim_output, group_claim_outputs
from output_writer import write_claims_workbook, CLAIM_OUTPUT_COLUMNS
from openpyxl import load_workbook
import tempfile
from pathlib import Path
from datetime import date


class ClaimValidationTests(unittest.TestCase):
    setUp = fixtures.ClaimDetailsTests.setUp
    label_table = fixtures.ClaimDetailsTests.label_table
    detail_fixture = fixtures.ClaimDetailsTests.detail_fixture

    def test_kantime_matches_dob_mbi_and_exact_invoice_dos_amount(self):
        visit = replace(self.visit, search_mode="dob_mbi", dob=date(1970, 1, 1),
                        member_number="1AB2CD3EF45", source={"claim #": "00123-2", "billed": 300})
        candidate = replace(self.candidate, account_number="00123-2", member_number="1AB2CD3EF45",
                            dob="01/01/1970", patient_name="Test Middle Person")
        self.assertEqual(matching_candidates(visit, [candidate]), [candidate])
        for changes in ({"dob": "01/02/1970"}, {"member_number": "9ZZ9ZZ9ZZ99"},
                        {"start_date": date(2026, 2, 18)}, {"account_number": "00123"},
                        {"billed": Decimal("301")}):
            with self.subTest(changes=changes):
                self.assertEqual(matching_candidates(visit, [replace(candidate, **changes)]), [])
        with self.assertRaisesRegex(ClaimDataError, 'DOB'):
            matching_candidates(visit, [replace(candidate, dob="")])
    def test_malformed_candidate_fields_raise_instead_of_not_found(self):
        valid = {"claim number": "000456", "patient": "Person, Test U000001 01",
                 "dates of service": "02/19/2026-02/19/2026", "amount billed": "$300.00",
                 "provider-assigned account number": "00123", "claim status": "PROCESSED"}
        for key, value in [("claim number", ""), ("patient", "Test Person"),
                           ("dates of service", "bad date"), ("amount billed", "not loaded"),
                           ("amount billed", "NaN")]:
            with self.subTest(key=key, value=value), self.assertRaises(ClaimDataError):
                candidate_from_record(dict(valid, **{key: value}), self.candidate.href)

    def test_invalid_input_billed_is_an_error_even_if_no_candidates(self):
        visit = replace(self.visit, source={"claim #": "00123 - 0", "billed": "bad amount"})
        with self.assertRaises(ClaimDataError):
            matching_candidates(visit, [])

    def test_unreadable_procedure_amount_is_not_replaced_by_search_amount(self):
        page, records = self.detail_fixture()
        procedure_rows = next(rows for rows in records.values() if rows and "procedure code" in rows[0])
        procedure_rows[0]["amount charged"] = "unreadable"
        with patch("claim_details.table_records", side_effect=records.__getitem__), self.assertRaises(ClaimDataError):
            extract_details(page, self.candidate, self.visit, 0)

    def test_unreadable_claim_paid_is_not_exported_as_done(self):
        page, records = self.detail_fixture()
        payment_info = self.label_table({"Claim amount paid:": "invalid"})
        page.get_by_role.return_value.get_by_role.return_value.all.return_value.append(payment_info)
        records[payment_info] = []
        with patch("claim_details.table_records", side_effect=records.__getitem__), self.assertRaises(ClaimDataError):
            extract_details(page, self.candidate, self.visit, 0)

    def test_detail_member_mismatch_is_rejected_when_available(self):
        page, records = self.detail_fixture()
        identity = self.label_table({"Member Number:": "U99999901"})
        page.get_by_role.return_value.get_by_role.return_value.all.return_value.append(identity)
        records[identity] = []
        with patch("claim_details.table_records", side_effect=records.__getitem__), self.assertRaises(ClaimDataError):
            extract_details(page, self.candidate, self.visit, 0)

    def test_detail_dates_mismatch_is_rejected_when_available(self):
        page, records = self.detail_fixture()
        dates = self.label_table({"Dates of Service:": "02/18/2026-02/18/2026"})
        page.get_by_role.return_value.get_by_role.return_value.all.return_value.append(dates)
        records[dates] = []
        with patch("claim_details.table_records", side_effect=records.__getitem__), self.assertRaises(ClaimDataError):
            extract_details(page, self.candidate, self.visit, 0)

    def test_grouped_claims_keep_multiple_payment_dates_and_numbers_readable(self):
        values = {"billed": Decimal("300"), "paid": Decimal("250"), "status": "Paid",
                  "check_date": ["02/25/2026", None], "check_number": ["0001", None]}
        first = claim_output(self.visit, self.candidate, values, 0)
        second = claim_output(self.visit, replace(self.candidate, claim_id="000457"),
                              dict(values, check_date=[None, "02/27/2026"], check_number=[None, "0002"]), 0)
        row = group_claim_outputs([first, second])
        with tempfile.TemporaryDirectory() as root:
            output = write_claims_workbook(Path(root) / "input.xlsx", rows=[row])
            book = load_workbook(output)
            try:
                sheet = book["Claims"]
                dates = sheet.cell(2, CLAIM_OUTPUT_COLUMNS.index("Payment/Check Date") + 1).value
                numbers = sheet.cell(2, CLAIM_OUTPUT_COLUMNS.index("Payment/Check Number") + 1).value
                self.assertEqual(dates, "1. 1. 02/25/2026\n   2. \n2. 1. \n   2. 02/27/2026")
                self.assertEqual(numbers, "1. 1. 0001\n   2. \n2. 1. \n   2. 0002")
            finally:
                book.close()
