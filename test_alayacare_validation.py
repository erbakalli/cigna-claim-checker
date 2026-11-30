"""Boundary cases that must be rejected before sending a patient search."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904, to_excel
from alayacare_input import read_alayacare


HEADERS = ["Claim #", "Client Name", "Member Number", "Service Date From", "Service Date To", "Billed"]
VALID = ["00123 - 0", "Synthetic, Patient", "U00000101", "02/19/2026", "02/19/2026", 300]


class AlayaCareValidationTests(unittest.TestCase):
    def report(self, root, rows=None, headers=None, epoch=None, preamble=0, duplicate_sheet=False):
        book = Workbook()
        if epoch is not None:
            book.epoch = epoch
        sheet = book.active
        sheet.title = "Claims"
        for _ in range(preamble):
            sheet.append(["Report title"])
        sheet.append(headers or HEADERS)
        for row in rows if rows is not None else [VALID]:
            sheet.append(row)
        if duplicate_sheet:
            book.copy_worksheet(sheet)
        path = Path(root) / "input.xlsx"
        book.save(path)
        book.close()
        return path

    def test_missing_or_excel_error_identifiers_are_rejected(self):
        for column, values in [(0, [None, " ", "#N/A", "#VALUE!", True]),
                               (1, ["#N/A", "#VALUE!"]), (2, ["#N/A", "#VALUE!", True])]:
            for value in values:
                with self.subTest(column=column, value=value), tempfile.TemporaryDirectory() as root:
                    row = list(VALID)
                    row[column] = value
                    with self.assertRaisesRegex(ValueError, "Row 2"):
                        read_alayacare(self.report(root, [row]))

    def test_bad_billed_values_do_not_disable_amount_matching(self):
        for value in ["oops", "NaN", "Infinity", "#VALUE!", True, "=100+200"]:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as root:
                row = list(VALID)
                row[5] = value
                with self.assertRaisesRegex(ValueError, "Billed"):
                    read_alayacare(self.report(root, [row]))

    def test_blank_zero_currency_and_parenthesized_billed_are_preserved(self):
        for value in [None, 0, "0", "$1,200.50", "(25.00)"]:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as root:
                row = list(VALID)
                row[5] = value
                path = self.report(root, [row])
                before = path.read_bytes()
                report = read_alayacare(path)
                self.assertEqual(report.patients[0].source["billed"], value)
                self.assertEqual(path.read_bytes(), before)

    def test_numeric_identifiers_do_not_send_decimal_suffixes(self):
        with tempfile.TemporaryDirectory() as root:
            row = list(VALID)
            row[2] = 123456789.0
            report = read_alayacare(self.report(root, [row]))
            self.assertEqual(report.patients[0].member_number, "123456789")

    def test_1904_excel_epoch_blank_rows_and_preamble(self):
        with tempfile.TemporaryDirectory() as root:
            row = list(VALID)
            row[3] = row[4] = to_excel(date(2026, 2, 19), CALENDAR_MAC_1904)
            path = self.report(root, [row, [None] * len(HEADERS), row], epoch=CALENDAR_MAC_1904, preamble=2)
            report = read_alayacare(path)
            self.assertEqual(report.claim_count, 2)
            self.assertEqual([p.source_row for p in report.patients], [4, 6])
            self.assertTrue(all(p.service_date_from == date(2026, 2, 19) for p in report.patients))

    def test_duplicate_optional_headers_are_rejected_instead_of_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_alayacare(self.report(root, [VALID + [900]], HEADERS + [" BILLED "]))

    def test_ambiguous_sheets_and_empty_report_are_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, "one AlayaCare"):
                read_alayacare(self.report(root, duplicate_sheet=True))
            with self.assertRaisesRegex(ValueError, "no patients"):
                read_alayacare(self.report(root, []))

    def test_invalid_name_formats_are_rejected(self):
        for name in ["Single", "Last, First, Middle", "Last,", ",First"]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as root:
                row = list(VALID)
                row[1] = name
                with self.assertRaisesRegex(ValueError, "Row 2"):
                    read_alayacare(self.report(root, [row]))

    def test_non_dates_are_rejected(self):
        for value in [True, 0, -1, "02/30/2026", "#N/A"]:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as root:
                row = list(VALID)
                row[3] = value
                with self.assertRaisesRegex(ValueError, "Row 2"):
                    read_alayacare(self.report(root, [row]))
