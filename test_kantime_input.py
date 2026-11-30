"""Synthetic input checks; no real patient values or Cigna calls."""
import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from alayacare_input import read_alayacare
from kantime_input import read_kantime, read_report


class KantimeInputTests(unittest.TestCase):
    headers = ["Client First Name", "Client Last Name", "Client ID", "DOB",
               "Claim Number", "Invoice Number", "Date of Service", "Total Billed",
               "Last Action Taken", "Recheck", "Insurance ID"]
    values = ["Test", "Person", "INTERNAL0001", "01/02/1970", "#99999 - 0",
              "000123", "05/01/2026", "100.50", "Prior follow-up", "YES", "1AB2CD3EF45"]

    def write_csv(self, path, headers=None, rows=None):
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(self.headers if headers is None else headers)
            writer.writerows([self.values] if rows is None else rows)

    def test_csv_preserves_invoice_zeros_and_uses_dob_not_client_id(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.csv"
            self.write_csv(path)
            before = path.read_bytes()
            report = read_report(path)
            patient = report.patients[0]
            self.assertEqual((report.report_type, report.variant_id), ("Kantime", "kantime"))
            self.assertEqual(patient.dob, date(1970, 1, 2))
            self.assertEqual(patient.search_mode, "dob_mbi")
            self.assertEqual(patient.member_number, "1AB2CD3EF45")
            self.assertEqual(patient.source["claim #"], "000123")
            self.assertEqual(patient.source["claim number"], "#99999 - 0")
            self.assertEqual(patient.service_date_from, patient.service_date_to)
            self.assertEqual(patient.source["last action taken"], "Prior follow-up")
            self.assertEqual(patient.source["recheck"], "YES")
            self.assertEqual(path.read_bytes(), before)

    def test_missing_dob_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.csv"
            self.write_csv(path, self.headers[:3] + self.headers[4:], [self.values[:3] + self.values[4:]])
            with self.assertRaisesRegex(ValueError, "dob"):
                read_kantime(path)

    def test_invalid_dates_amounts_and_empty_identifiers_are_rejected(self):
        for index, invalid in ((3, "bad DOB"), (3, "01/01/2030"), (5, ""), (6, "02/30/2026"), (7, "NaN"), (0, ""), (10, "")):
            with self.subTest(index=index, invalid=invalid), tempfile.TemporaryDirectory() as directory:
                values = list(self.values)
                values[index] = invalid
                path = Path(directory) / "collection.csv"
                self.write_csv(path, rows=[values])
                with self.assertRaises(ValueError):
                    read_kantime(path)

    def test_duplicate_columns_and_extra_values_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.csv"
            self.write_csv(path, self.headers + ["DOB"], [self.values + ["01/02/1970"]])
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_kantime(path)
            self.write_csv(path, rows=[self.values + ["unexpected"]])
            with self.assertRaisesRegex(ValueError, "more values"):
                read_kantime(path)

    def test_xlsx_statement_period_and_formula_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collection.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.append(["First Name", "Last Name", "DOB", "Invoice No", "Statement Period Start Date", "Statement Period End Date", "Invoice Amount", "Insurance ID", "Comments", "Invoice Notes"])
            sheet.append(["Test", "Person", date(1970, 1, 2), "000123", date(2026, 5, 1), date(2026, 5, 31), 0, "1AB2CD3EF45", "Comment", "Invoice note"])
            book.save(path)
            patient = read_report(path).patients[0]
            self.assertEqual(patient.service_date_to, date(2026, 5, 31))
            self.assertEqual(patient.source["billed"], 0)
            self.assertEqual(patient.source["comment"], "Comment")
            self.assertEqual(patient.source["invoice notes"], "Invoice note")
            sheet["C2"] = "=DATE(1970,1,2)"
            book.save(path)
            book.close()
            with self.assertRaisesRegex(ValueError, "uncalculated formula"):
                read_kantime(path)

    def test_alayacare_routing_remains_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alaya.xlsx"
            book = Workbook()
            sheet = book.active
            sheet.append(["Claim #", "Client Name", "Member Number", "Service Date From", "Service Date To"])
            sheet.append(["000123 - 0", "Test Person", "000987", "05/01/2026", "05/01/2026"])
            book.save(path)
            book.close()
            self.assertEqual(read_report(path), read_alayacare(path))
            self.assertEqual(read_report(path).patients[0].search_mode, "member")


if __name__ == "__main__":
    unittest.main()
