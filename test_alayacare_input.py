import tempfile
import unittest
from datetime import date
from pathlib import Path
from openpyxl import Workbook
from alayacare_input import read_alayacare


class AlayaCareInputTests(unittest.TestCase):
    def write_report(self, directory, rows):
        path = Path(directory) / "report.xlsx"
        workbook = Workbook()
        sheet = workbook.create_sheet("Claims")
        sheet.append(["Claim #", "Client Name", "Member Number", "Service Date From", "Service Date To"])
        for row in rows:
            sheet.append(row)
        workbook.save(path)
        workbook.close()
        return path

    def test_finds_claim_sheet_and_keeps_each_visit_with_its_dates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_report(directory, [
                ["1", "Test Person", "U00000101", "2026-01-01", "2026-01-01"],
                ["2", "Test Person", "U00000101", "2026-01-02", "2026-01-02"],
                ["3", "Other, Sample", "000123", "02/19/2026", "02/20/2026"],
                ["4", "Sample Middle Person", "U00000201", date(2026, 3, 1), date(2026, 3, 1)],
            ])
            original = path.read_bytes()
            report = read_alayacare(path)
            self.assertEqual(report.claim_count, 4)
            self.assertEqual(len(report.patients), 4)
            self.assertEqual(report.sheet_name, "Claims")
            self.assertEqual(report.patients[2].first_name, "Sample")
            self.assertEqual(report.patients[2].last_name, "Other")
            self.assertEqual(report.patients[2].member_number, "000123")
            self.assertTrue(report.patients[3].needs_name_review)
            self.assertEqual(report.patients[0].service_date_from, date(2026, 1, 1))
            self.assertEqual(report.patients[1].service_date_from, date(2026, 1, 2))
            self.assertEqual(report.patients[2].service_date_to, date(2026, 2, 20))
            self.assertEqual(path.read_bytes(), original)

    def test_missing_invalid_or_reversed_dates_reject_input(self):
        for start, end in ((None, "01/01/2026"), ("invalid", "01/01/2026"), ("02/20/2026", "02/19/2026")):
            with self.subTest(start=start, end=end), tempfile.TemporaryDirectory() as directory:
                path = self.write_report(directory, [["1", "Test Person", "U00000101", start, end]])
                with self.assertRaisesRegex(ValueError, "Row 2"):
                    read_alayacare(path)

    def test_missing_member_rejects_input_before_any_search(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self.write_report(directory, [["1", "Test Person", None, None, None]])
            with self.assertRaisesRegex(ValueError, "Row 2"):
                read_alayacare(path)

    def test_csv_is_not_misidentified_as_alayacare(self):
        with self.assertRaisesRegex(ValueError, "Kantime"):
            read_alayacare("Kantime.csv")
