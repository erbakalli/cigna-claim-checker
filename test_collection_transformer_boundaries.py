"""Regression checks for import ambiguity, silent data loss, and exact matching."""
import csv
import json
import random
import tempfile
import unittest
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, to_excel

from kantime_input import read_report
from claim_details import ClaimCandidate, matching_candidates
from cigna_run_state import prepare_run


HEADERS = ["Client First Name", "Client Last Name", "ID_for_Portal", "Invoice Number", "Date of Service", "Total Billed"]
ROW = ["Test", "Person", "000987", "00123-2", "05/10/2026", "300"]


def write_book(path, headers, rows, *, epoch=None):
    book = Workbook()
    if epoch:
        book.epoch = epoch
    book.active.append(headers)
    for row in rows:
        book.active.append(row)
    book.save(path)
    book.close()


class TransformerBoundaryTests(unittest.TestCase):
    def test_actual_dos_takes_precedence_over_statement_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            write_book(path, HEADERS + ["Statement Period Start Date", "Statement Period End Date", "Statement Period"],
                       [ROW + ["05/01/2026", "05/31/2026", "05/01/2026 - 05/31/2026"]])
            visit = read_report(path).patients[0]
            self.assertEqual((visit.service_date_from, visit.service_date_to), (date(2026, 5, 10),) * 2)

    def test_uncalculated_formula_only_row_is_not_silently_dropped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            write_book(path, HEADERS, [["=1"] * len(HEADERS), ROW])
            with self.assertRaisesRegex(ValueError, "Row 2.*uncalculated formula"):
                read_report(path)

    def test_blank_identity_rows_with_notes_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            write_book(path, HEADERS + ["Notes"], [ROW + [""], [None] * len(HEADERS) + ["Do not silently drop"]])
            with self.assertRaisesRegex(ValueError, "Row 3"):
                read_report(path)

    def test_numeric_identifiers_past_excel_precision_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            for index in (2, 3):
                with self.subTest(index=index):
                    row = list(ROW)
                    row[index] = 12345678901234567
                    write_book(path, HEADERS, [row])
                    with self.assertRaisesRegex(ValueError, "precision|text"):
                        read_report(path)

    def test_long_text_identifiers_and_unicode_names_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            row = ["Zoë", "O’Neill-Smith", "0001234567890123456789", "0001234567890123456789-2", "05/10/2026", "0"]
            write_book(path, HEADERS, [row])
            visit = read_report(path).patients[0]
            self.assertEqual((visit.first_name, visit.last_name, visit.member_number, visit.source["claim #"]), tuple(row[:4]))

    def test_1904_epoch_leading_blank_rows_and_excel_dates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            row = list(ROW)
            row[4] = to_excel(date(2026, 5, 10), CALENDAR_MAC_1904)
            write_book(path, HEADERS, [[None] * len(HEADERS), row], epoch=CALENDAR_MAC_1904)
            visit = read_report(path).patients[0]
            self.assertEqual((visit.service_date_from, visit.source_row), (date(2026, 5, 10), 3))

    def test_permuted_columns_csv_delimiters_and_encodings(self):
        rng = random.Random(20261130)
        for encoding in ("utf-8-sig", "cp1252"):
            for delimiter in (",", ";", "\t", "|"):
                for _ in range(3):
                    order = list(range(len(HEADERS)))
                    rng.shuffle(order)
                    row = list(ROW)
                    row[0] = "Zoë"
                    with self.subTest(encoding=encoding, delimiter=delimiter, order=order), tempfile.TemporaryDirectory() as directory:
                        path = Path(directory) / "collection.csv"
                        with path.open("w", encoding=encoding, newline="") as stream:
                            writer = csv.writer(stream, delimiter=delimiter)
                            writer.writerow([HEADERS[i] for i in order])
                            writer.writerow([row[i] for i in order])
                        before = path.read_bytes()
                        visit = read_report(path).patients[0]
                        self.assertEqual((visit.first_name, visit.member_number, visit.source["claim #"]), ("Zoë", "000987", "00123-2"))
                        self.assertEqual(path.read_bytes(), before)

    def test_only_exact_account_member_name_dates_can_match(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            write_book(path, HEADERS, [ROW])
            visit = read_report(path).patients[0]
            candidate = ClaimCandidate("C1", "/claim", "Test Person", "000987", date(2026, 5, 10),
                                       date(2026, 5, 10), Decimal("300"), "00123-2", "01/01/1970", "Paid")
            for changes in ({"account_number": "00123"}, {"member_number": "987"}, {"patient_name": "Other Person"},
                            {"start_date": date(2026, 5, 3)}, {"end_date": date(2026, 5, 17)}):
                wrong = replace(candidate, **changes)
                with self.subTest(changes=changes):
                    self.assertEqual(matching_candidates(visit, [wrong, candidate]), [candidate])

    def test_saved_snapshots_from_actual_transformer_outputs(self):
        fixture = Path(__file__).parent / "reference" / "collection_transformer_v4_contract.json"
        contract = json.loads(fixture.read_text(encoding="utf-8"))
        self.assertEqual(len(contract["zip_sha256"]), 64)
        for case in contract["cases"]:
            with self.subTest(case=case["name"]), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "actual_transformer_snapshot.xlsx"
                write_book(path, case["headers"], case["rows"])
                report = read_report(path)
                self.assertEqual(report.claim_count, 2)
                self.assertEqual([p.member_number for p in report.patients], ["U00000101"] * 2)
                self.assertEqual([p.source["claim #"] for p in report.patients], ["00123"] * 2)
                self.assertEqual([p.service_date_from for p in report.patients], [date(2026, 2, 19), date(2026, 2, 20)])

    def test_previous_parser_run_cannot_resume_after_schema_change(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            write_book(path, HEADERS, [ROW])
            report = read_report(path)
            state = Path(directory) / "state"
            with patch("cigna_run_state.TRANSFORMER_SCHEMA", "old-parser"):
                old_run, _, _ = prepare_run(path, report, state)
            new_run, index, records = prepare_run(path, report, state)
            self.assertNotEqual(new_run, old_run)
            self.assertEqual((index, records), (0, {}))

    def test_ten_thousand_rows_preserve_order_ids_and_row_numbers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "large_collection.xlsx"
            book = Workbook(write_only=True)
            sheet = book.create_sheet("Collections")
            sheet.append(HEADERS)
            expected = []
            for index in range(10_000):
                row = list(ROW)
                row[3] = f"{index:010d}"
                expected.append(row[3])
                sheet.append(row)
            book.save(path)
            book.close()
            before = path.read_bytes()
            report = read_report(path)
            self.assertEqual(report.claim_count, 10_000)
            self.assertEqual([visit.source["claim #"] for visit in report.patients], expected)
            self.assertEqual(report.patients[-1].source_row, 10_001)
            self.assertEqual(path.read_bytes(), before)

    def test_failed_import_releases_workbook_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid_collection.xlsx"
            row = list(ROW)
            row[4] = "invalid date"
            write_book(path, HEADERS, [row])
            with self.assertRaises(ValueError):
                read_report(path)
            renamed = path.with_name("unlocked.xlsx")
            path.rename(renamed)
            self.assertTrue(renamed.is_file())
