"""Synthetic fixtures mirror schemas from Collection Transformer v4.0.0."""
import csv
import tempfile
import unittest
import queue
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from openpyxl import Workbook

from kantime_input import read_report
from cigna_output_rules import base_output
from cigna_run_state import prepare_run, DurableRun
from claim_details import ClaimCandidate, matching_candidates
from cigna_search import run_patient_searches
from kantime_engine.cancellation import CancellationToken


class CollectionTransformerTests(unittest.TestCase):
    alaya_headers = ["Client First Name", "Client Last Name", "Client ID", "ID_for_Portal",
                     "DOB", "Invoice Number", "Claim Number", "Date of Service", "Total Billed",
                     "StartDate", "EndDate", "Claim Status", "Claim status", "Last Action Taken", "Recheck"]
    alaya_row = ["Test", "Person", "INTERNAL", "000987", "01/02/1970", "000123-2", "#99999 - 0",
                 "2026-05-10", "100.50", "05/03/2026", "05/17/2026", "Billed", "", "Follow up", "Yes"]
    kantime_headers = ["Client First Name", "Client Last Name", "Account Number", "DOB", "Insurance Id",
                       "Invoice No.", "Statement Period", "Payer Source", "Invoice Amount", "Last Action Taken", "Recheck"]
    kantime_row = ["Test", "Person", "INTERNAL", "01/02/1970", "000987", "000123",
                   "05/01/2026 - 05/31/2026", "Cigna", "100.50", "Follow up", "Yes"]
    hha_headers = ["PatientName", "Contract", "InvoiceNumber", "VisitDate", "Amount", "PaidAmount",
                   "AltPatientID", "DOB", "StartDate", "EndDate", "Units", "Office", "Recheck"]
    hha_row = ["Person, Test", "Cigna", "000123", "05/10/2026", 100.50, 0, "000987", "01/02/1970",
               "05/03/2026", "05/17/2026", 4, "Branch", "No"]

    def write(self, path, headers, rows, helper=True):
        if path.suffix == ".csv":
            with path.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.writer(stream)
                writer.writerow(headers)
                writer.writerows(rows)
            return
        book = Workbook()
        sheet = book.active
        sheet.title = "Transformed Collections"
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        if helper:
            book.create_sheet("_AvailityLists")
        book.save(path)
        book.close()

    def test_all_families_csv_and_xlsx_and_input_unchanged(self):
        for family, headers, row, invoice, end in (
                ("AlayaCare", self.alaya_headers, self.alaya_row, "000123-2", date(2026, 5, 10)),
                ("Kantime", self.kantime_headers, self.kantime_row, "000123", date(2026, 5, 31)),
                ("HHAeXchange / Availity", self.hha_headers, self.hha_row, "000123", date(2026, 5, 10))):
            for extension in (".csv", ".xlsx"):
                with self.subTest(family=family, extension=extension), tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / ("collections" + extension)
                    self.write(path, headers, [row, row])
                    before = path.read_bytes()
                    report = read_report(path)
                    self.assertEqual(report.report_type, family)
                    self.assertEqual(report.claim_count, 2)
                    patient = report.patients[0]
                    self.assertEqual((patient.first_name, patient.last_name), ("Test", "Person"))
                    self.assertEqual(patient.member_number, "000987")
                    self.assertEqual(patient.service_date_to, end)
                    self.assertEqual(patient.source["claim #"], invoice)
                    output = base_output(patient, 0)
                    self.assertEqual(output["InvoiceNumber"], invoice)
                    self.assertEqual(output["Recheck"], row[-1])
                    self.assertEqual(patient.source_row, 2)
                    self.assertEqual(path.read_bytes(), before)

    def test_alaya_actual_dates_and_account_match_not_padded_or_claim_number(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alaya.xlsx"
            self.write(path, self.alaya_headers, [self.alaya_row])
            visit = read_report(path).patients[0]
            self.assertEqual(visit.service_date_from, date(2026, 5, 10))
            candidate = ClaimCandidate("C1", "/claim", "Test Person", "000987", date(2026, 5, 10),
                                       date(2026, 5, 10), None, "000123-2", "01/02/1970", "Paid")
            self.assertEqual(matching_candidates(visit, [candidate]), [candidate])

    def test_statement_period_variants_and_reversed_dates(self):
        for period in ("05/01/2026 – 05/31/2026", "05/01/2026 to 05/31/2026", "05/01/2026-05/31/2026"):
            with self.subTest(period=period), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "kantime.csv"
                row = list(self.kantime_row)
                row[6] = period
                self.write(path, self.kantime_headers, [row])
                self.assertEqual(read_report(path).patients[0].service_date_to, date(2026, 5, 31))
                row[6] = "05/31/2026 - 05/01/2026"
                self.write(path, self.kantime_headers, [row])
                with self.assertRaisesRegex(ValueError, "Start Date"):
                    read_report(path)

    def test_kantime_aging_and_line_level_dates(self):
        for headers, row, expected in (
            (["First Name", "Last Name", "DOB", "Insurance ID", "Invoice No", "Statement Period Start Date",
              "Statement Period End Date", "Invoice Amount"],
             ["Test", "Person", "01/02/1970", "000987", "000123", "05/01/2026", "05/31/2026", "100"],
             date(2026, 5, 31)),
            (["First Name", "Last Name", "DOB", "Insurance ID", "Invoice No", "Service Date", "Invoice Amount"],
             ["Test", "Person", "01/02/1970", "000987", "000123", "05/10/2026", "100"], date(2026, 5, 10))):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "aging.xlsx"
                self.write(path, headers, [row])
                visit = read_report(path).patients[0]
                self.assertEqual(visit.service_date_to, expected)
                self.assertEqual(visit.search_mode, "dob_mbi")

    def test_optional_unresolved_dob_does_not_block_name_and_member_search(self):
        for headers, row, dob_index in ((self.alaya_headers, self.alaya_row, 4),
                                         (self.hha_headers, self.hha_row, 7)):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "collection.xlsx"
                values = list(row)
                values[dob_index] = "Not Found"
                self.write(path, headers, [values])
                visit = read_report(path).patients[0]
                self.assertEqual(visit.search_mode, "member")
                self.assertIsNone(visit.dob)

    def test_each_family_reaches_worker_and_exports_saved_output(self):
        for headers, row in ((self.alaya_headers, self.alaya_row), (self.hha_headers, self.hha_row),
                             (self.kantime_headers, self.kantime_row)):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "collection.xlsx"
                self.write(path, headers, [row])
                report = read_report(path)
                root = Path(directory) / "state"
                run_id, index, _ = prepare_run(path, report, root)
                session = MagicMock()
                session.attach.return_value.url = "https://cignaforhcp.cigna.com/app/claim/search"
                events = queue.Queue()
                with patch("cigna_search.submit_patient_search") as submit, patch(
                        "cigna_search.process_visit", side_effect=lambda page, visit, i, token, **kwargs:
                        dict(base_output(visit, i), AutomationStatus="Done")):
                    run_patient_searches(session, report.patients, index, CancellationToken(), events,
                                         0, path, (), run_id, root)
                self.assertEqual(list(events.queue)[-1][0], "finished")
                self.assertEqual(submit.call_args.args[3], "000987")
                self.assertEqual(submit.call_args.args[5:7],
                                 (report.patients[0].service_date_from, report.patients[0].service_date_to))
                self.assertEqual("dob" in submit.call_args.kwargs, report.report_type == "Kantime")
                output = next(payload for event, _, payload in events.queue if event == "output")
                self.assertTrue(Path(output).is_file())
                self.assertEqual(prepare_run(path, report, root)[1], 1)

    def test_missing_invalid_and_formula_values_are_rejected(self):
        for column, invalid in ((3, "Not Found"), (3, ""), (4, "bad DOB"), (5, ""),
                                (7, "02/30/2026"), (8, "NaN"), (3, "=1+1"), (7, "#VALUE!")):
            with self.subTest(column=column, invalid=invalid), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "alaya.xlsx"
                row = list(self.alaya_row)
                row[column] = invalid
                self.write(path, self.alaya_headers, [row])
                with self.assertRaisesRegex(ValueError, "Row 2"):
                    read_report(path)

    def test_padded_dates_alone_never_substitute_actual_dates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alaya.xlsx"
            self.write(path, self.alaya_headers[:7] + self.alaya_headers[8:],
                       [self.alaya_row[:7] + self.alaya_row[8:]])
            with self.assertRaisesRegex(ValueError, "actual service dates"):
                read_report(path)

    def test_multiple_data_sheets_and_duplicate_identity_columns_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alaya.xlsx"
            self.write(path, self.alaya_headers + ["ID_for_Portal"], [self.alaya_row + ["wrong"]])
            with self.assertRaisesRegex(ValueError, "ambiguous"):
                read_report(path)
            self.write(path, self.alaya_headers, [self.alaya_row])
            from openpyxl import load_workbook
            book = load_workbook(path)
            book.copy_worksheet(book.active)
            book.save(path)
            book.close()
            with self.assertRaisesRegex(ValueError, "one Collection Transformer"):
                read_report(path)

    def test_new_formats_round_trip_through_saved_run(self):
        for headers, row in ((self.alaya_headers, self.alaya_row), (self.hha_headers, self.hha_row),
                             (self.kantime_headers, self.kantime_row)):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "collection.xlsx"
                self.write(path, headers, [row])
                report = read_report(path)
                root = Path(directory) / "state"
                run_id, index, saved = prepare_run(path, report, root)
                self.assertEqual((index, saved), (0, {}))
                durable = DurableRun(run_id, path, root)
                try:
                    record, visit = durable.next_visit()
                    self.assertEqual(visit, report.patients[0])
                    durable.commit(record, dict(base_output(visit, 0), AutomationStatus="Done"))
                    durable.finish("finished")
                finally:
                    durable.close()
                restored_id, index, saved = prepare_run(path, report, root)
                self.assertEqual((restored_id, index), (run_id, 1))
                self.assertEqual(saved[1]["InvoiceNumber"], row[5] if headers != self.hha_headers else row[2])


if __name__ == "__main__":
    unittest.main()
