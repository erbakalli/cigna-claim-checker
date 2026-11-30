"""Reproducible QA against an explicitly supplied Collection Transformer ZIP.

Only synthetic patients and a localhost portal are used. Production dependencies
are unchanged; optional pandas/numpy live in .local/qa/ct-deps.
"""
import argparse
import csv
import hashlib
import json
import queue
import sys
import unittest
import zipfile
from pathlib import Path

from openpyxl import Workbook, load_workbook


def write_table(path, headers, rows):
    if path.suffix == ".csv":
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            writer.writerows(rows)
    else:
        book = Workbook()
        book.active.title = "Detail Data"
        book.active.append(headers)
        for row in rows:
            book.active.append(row)
        book.save(path)
        book.close()


def generate_cases(archive, root):
    source = root / "transformer-source"
    source.mkdir(parents=True, exist_ok=True)
    modules = ("transform_common.py", "emr_alayacare.py", "emr_hha.py", "emr_kantime.py", "transform_logic.py")
    hashes = {}
    with zipfile.ZipFile(archive) as zipped:
        for name in modules:
            data = zipped.read(name)
            hashes[name] = hashlib.sha256(data).hexdigest()
            (source / name).write_bytes(data)
    sys.path.insert(0, str(source))
    sys.path.insert(0, str(Path(__file__).parent / ".local" / "qa" / "ct-deps"))
    from transform_logic import run_transform

    cases = []
    for kind in ("alaya", "alaya-no-dob", "kantime-invoice", "kantime-aging", "kantime-start-date",
                 "kantime-date", "hha", "hha-member", "availity"):
        folder = root / kind
        folder.mkdir(exist_ok=True)
        out = folder / "output"
        out.mkdir(exist_ok=True)
        roster = None
        if kind.startswith("alaya"):
            mode = "AlayaCare"
            raw = folder / "service_lines.csv"
            headers = ["Client First Name", "Client Last Name", "Client ID", "Invoice Number", "Claim Number",
                       "Date of Service", "Total Billed", "Service Line ID", "Billing Units Sent", "Payments",
                       "Claim Status", "Claim status", "Custom notes"]
            rows = [["Test", "Person", "INTERNAL", "00123", "#99999 - 0", f"2026-02-{day}",
                     "300", f"SL{day}", "4", "0", "Billed", "", "Keep this"] for day in (19, 20)]
            roster = folder / "roster.csv"
            roster_headers = ["first_name", "last_name", "guid", "id_for_portal"]
            roster_values = ["Test", "Person", "INTERNAL", "U00000101"]
            if kind != "alaya-no-dob":
                roster_headers.append("birthday")
                roster_values.append("01/01/1970")
            write_table(roster, roster_headers, [roster_values])
        elif kind.startswith("kantime"):
            mode = "KanTime"
            raw = folder / "invoices.csv"
            if kind == "kantime-invoice":
                headers = ["Client First Name", "Client Last Name", "Account Number", "DOB", "Insurance Id",
                           "Invoice No.", "Statement Period", "Payer Source", "Invoice Amount", "Comments"]
                rows = [["Test", "Person", "INTERNAL", "01/01/1970", "U00000101", "00123",
                         f"02/{day}/2026 - 02/{day}/2026", "Cigna", "300", "Keep this"] for day in (19, 20)]
                rows.append([""] * 8 + ["600", ""])
            else:
                headers = ["First Name", "Last Name", "Patient ID", "DOB", "Insurance ID", "Invoice No",
                           "Statement Period Start Date", "Statement Period End Date", "Invoice Amount"]
                if kind == "kantime-start-date":
                    headers[6:8] = ["Start Date", "End Date"]
                rows = [["Test", "Person", "INTERNAL", "01/01/1970", "U00000101", "00123",
                         f"02/{day}/2026", f"02/{day}/2026", "300"] for day in (19, 20)]
                rows.append(["Client Total"] + [""] * 7 + ["600"])
                if kind == "kantime-date":
                    headers[6:8] = ["Date"]
                    rows = [row[:7] + row[8:] for row in rows]
        else:
            mode = "Availity" if kind == "availity" else "HHAeXchange"
            raw = folder / ("availity.xlsx" if kind == "availity" else "hha.xlsx")
            headers = ["PatientName", "Contract", "InvoiceNumber", "VisitDate", "Amount", "PaidAmount",
                       "AltPatientID", "Units", "Visit/Supply/Expense", "Office", "Custom notes"]
            if kind == "availity":
                headers = ["Patient Name", "Contract", "Invoice #", "Visit Date", "Amount", "Paid Amount",
                           "Alt Patient ID", "Units", "Visit / Supply / Expense", "Office", "Custom notes"]
            if kind == "hha-member":
                headers[6] = "Member Number"
            rows = [["Person, Test", "Cigna", "00123", f"02/{day}/2026", "300", "0", "U00000101",
                     "4", "300", "QA Branch", "Keep this"] for day in (19, 20)]
            rows.append(["Grand Total", "", "Total", "", "600"])
        write_table(raw, headers, rows)
        before = hashlib.sha256(raw.read_bytes()).hexdigest()
        generated = run_transform(raw, roster, out, lambda *args: None, emr_mode=mode)
        assert hashlib.sha256(raw.read_bytes()).hexdigest() == before
        book = load_workbook(generated, read_only=True, data_only=True)
        try:
            sheet = book.worksheets[0]
            values = list(sheet.iter_rows(values_only=True))
            assert len(values) == 3, (kind, len(values))
            cases.append({"name": kind, "path": str(generated.resolve()), "sheet": sheet.title,
                          "headers": values[0], "rows": values[1:]})
        finally:
            book.close()
    manifest = {"zip_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(), "modules": hashes, "cases": cases}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    return manifest


def run_checks(manifest, root, browser):
    from datetime import date
    from decimal import Decimal
    from kantime_input import read_report
    from claim_details import ClaimCandidate, matching_candidates
    from cigna_output_rules import base_output
    from cigna_run_state import prepare_run, DurableRun

    class ContractCase(unittest.TestCase):
        def __init__(self, case):
            super().__init__("runTest")
            self.case = case

        def shortDescription(self):
            return "Actual CT output: " + self.case["name"]

        def runTest(self):
            path = Path(self.case["path"])
            before = path.read_bytes()
            report = read_report(path)
            self.assertEqual(report.claim_count, 2)
            for index, visit in enumerate(report.patients):
                self.assertEqual((visit.first_name, visit.last_name), ("Test", "Person"))
                self.assertEqual(visit.member_number, "U00000101")
                self.assertEqual(visit.source["claim #"], "00123")
                self.assertEqual((visit.service_date_from, visit.service_date_to), (date(2026, 2, 19 + index),) * 2)
                candidate = ClaimCandidate("000456", "/claim", "Test Person", "U00000101",
                                           visit.service_date_from, visit.service_date_to, Decimal("300"),
                                           "00123", "01/01/1970", "PROCESSED")
                self.assertEqual(matching_candidates(visit, [candidate]), [candidate])
            state = root / "state" / self.case["name"]
            run_id, _, _ = prepare_run(path, report, state, fresh=True)
            durable = DurableRun(run_id, path, state)
            try:
                for index in range(2):
                    record, visit = durable.next_visit()
                    durable.commit(record, dict(base_output(visit, index), AutomationStatus="Done"))
                durable.finish("finished")
            finally:
                durable.close()
            self.assertEqual(prepare_run(path, report, state)[1], 2)
            self.assertEqual(path.read_bytes(), before)

    suite = unittest.TestSuite(ContractCase(case) for case in manifest["cases"])
    if browser:
        from test_cigna_browser import CignaBrowserTests
        from cigna_search import run_patient_searches

        class BrowserCase(CignaBrowserTests):
            def __init__(self, case):
                super().__init__("runTest")
                self.case = case

            def shortDescription(self):
                return "Actual CT output through Edge/localhost: " + self.case["name"]

            def runTest(self):
                path = Path(self.case["path"])
                before = path.read_bytes()
                report = read_report(path)
                state = root / "browser-state" / self.case["name"]
                run_id, start, _ = prepare_run(path, report, state, fresh=True)
                test = self

                class Session:
                    def attach(self, matcher):
                        return test.page

                    def detach(self):
                        pass

                events = queue.Queue()
                run_patient_searches(Session(), report.patients, start, self.cancel, events,
                                     pause_seconds=0, input_path=path, run_id=run_id, state_root=state)
                self.assertEqual(list(events.queue)[-1], ("finished", None, None))
                _, next_index, records = prepare_run(path, report, state)
                self.assertEqual(next_index, 2)
                self.assertEqual(records[1]["Claim ID / TRN"], "1. 000456\n2. 000457")
                self.assertEqual(records[2]["Claim status"], "Not Found")
                output = [payload for event, _, payload in events.queue if event == "output"][-1]
                book = load_workbook(output)
                try:
                    self.assertEqual((book["Claims"].max_row, book["Claims"].max_column), (3, 34))
                finally:
                    book.close()
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(len(self.context.pages), 1)
                self.assertEqual(self.external_requests, [])

        suite.addTests(BrowserCase(case) for case in manifest["cases"])
    return unittest.TextTestRunner(verbosity=2).run(suite)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path(".local/qa/collection-transformer-v4"))
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = generate_cases(args.zip, args.output)
    result = run_checks(manifest, args.output, args.browser)
    summary = {"tests": result.testsRun, "failures": len(result.failures), "errors": len(result.errors),
               "zip_sha256": manifest["zip_sha256"], "browser": args.browser}
    (args.output / "result.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
