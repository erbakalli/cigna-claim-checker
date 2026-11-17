import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import load_workbook

from output_writer import CLAIM_OUTPUT_COLUMNS, write_claims_workbook


class ClaimsWorkbookTests(unittest.TestCase):
    def test_grouped_payment_cells_keep_numbering_blanks_dates_and_currency(self):
        from datetime import date
        with tempfile.TemporaryDirectory() as directory:
            path = write_claims_workbook(Path(directory) / "input.xlsx", rows=[{
                "Paid amount": [80, None, 0],
                "Payment/Check Date": [date(2026, 6, 10), None, date(2026, 6, 11)],
                "Claim status": "1. Paid\n2. PENDING\n3. Denied",
                "AutomationStatus": "Done",
            }])
            book = load_workbook(path)
            sheet = book["Claims"]
            row = dict(zip(CLAIM_OUTPUT_COLUMNS, list(sheet.iter_rows(min_row=2, values_only=True))[0]))
            self.assertEqual(row["Paid amount"], "1. $80.00\n2. \n3. $0.00")
            self.assertEqual(row["Payment/Check Date"], "1. 06/10/2026\n2. \n3. 06/11/2026")
            self.assertEqual(sheet["Y2"].number_format, "@")
            self.assertEqual(len(sheet.conditional_formatting), 1)
            self.assertGreaterEqual(sheet.row_dimensions[2].height, 60)
            book.close()

    def test_default_output_matches_standard_claims_schema(self) -> None:
        self.assertEqual(len(CLAIM_OUTPUT_COLUMNS), 34)
        self.assertEqual(CLAIM_OUTPUT_COLUMNS[0], "Sr #")
        self.assertEqual(CLAIM_OUTPUT_COLUMNS[-2:], ("AutomationStatus", "LastError"))

        with tempfile.TemporaryDirectory() as temporary_directory:
            result_path = write_claims_workbook(
                Path(temporary_directory) / "input.xlsx",
                rows=[
                    {
                        "Sr #": 1,
                        "PatientName": "Patient",
                        "InvoiceNumber": "INV-001",
                        "Amount": "($125.50)",
                        "Invoice Date": "2026-01-31",
                        "AutomationStatus": "Completed",
                    }
                ],
            )
            workbook = load_workbook(result_path, data_only=False)
            sheet = workbook["Claims"]
            self.assertEqual(
                tuple(cell.value for cell in sheet[1]), CLAIM_OUTPUT_COLUMNS
            )
            self.assertEqual(sheet["J2"].value, -125.5)
            self.assertEqual(sheet["H2"].value.strftime("%Y-%m-%d"), "2026-01-31")
            self.assertEqual(sheet["A1"].fill.fgColor.rgb, "003D5A73")
            self.assertEqual(sheet.freeze_panes, "A2")
            self.assertEqual(sheet.column_dimensions["S"].width, 60)
            self.assertEqual(sheet.column_dimensions["AA"].width, 60)
            workbook.close()

    def test_writes_claims_sheet_and_numbered_claim_values(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "receivables.xlsx"
            columns = [
                "Invoice Number",
                "Claim ID",
                "Claim Status",
                "AutomationStatus",
                "LastError",
            ]
            rows = [
                {
                    "Invoice Number": "INV-001",
                    "Claim ID": ["C-1", "C-2"],
                    "Claim Status": "Processed",
                    "AutomationStatus": "Completed",
                    "LastError": None,
                }
            ]

            result_path = write_claims_workbook(input_path, columns, rows)

            workbook = load_workbook(result_path, data_only=False)
            sheet = workbook["Claims"]
            self.assertEqual(
                [
                    sheet.cell(row=1, column=index).value
                    for index in range(1, len(columns) + 1)
                ],
                columns,
            )
            self.assertEqual(sheet.max_row, 2)
            self.assertEqual(sheet["A2"].value, "INV-001")
            self.assertEqual(sheet["B2"].value, "1. C-1\n2. C-2")
            self.assertEqual(sheet["D2"].value, "Completed")
            self.assertIsNone(sheet["E2"].value)
            self.assertEqual(sheet.freeze_panes, "A2")
            self.assertTrue(result_path.exists())
            workbook.close()

    def test_formula_like_text_is_written_as_text(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "input.xlsx"
            result_path = write_claims_workbook(
                input_path,
                ["Notes", "AutomationStatus", "LastError"],
                [{"Notes": "=1+1"}],
            )

            workbook = load_workbook(result_path, data_only=False)
            cell = workbook["Claims"]["A2"]
            self.assertEqual(cell.value, "=1+1")
            self.assertEqual(cell.data_type, "s")
            workbook.close()

    def test_requires_unique_columns(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaisesRegex(ValueError, "unique"):
                write_claims_workbook(
                    Path(temporary_directory) / "input.xlsx",
                    ["Claim ID", "Claim ID", "AutomationStatus", "LastError"],
                    [],
                )

    def test_requires_waystar_status_columns(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            with self.assertRaisesRegex(ValueError, "AutomationStatus"):
                write_claims_workbook(
                    Path(temporary_directory) / "input.xlsx", ["Invoice"], []
                )

    def test_locked_output_uses_updated_filename(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "input.xlsx"
            original_replace = Path.replace
            replace_calls = 0

            def replace_with_lock_on_first_call(path: Path, target: Path) -> Path:
                nonlocal replace_calls
                replace_calls += 1
                if replace_calls == 1:
                    raise PermissionError("output is in use")
                return original_replace(path, target)

            with patch.object(
                Path, "replace", autospec=True, side_effect=replace_with_lock_on_first_call
            ):
                result_path = write_claims_workbook(
                    input_path,
                    ["Invoice", "AutomationStatus", "LastError"],
                    [],
                )

            self.assertEqual(result_path.name, "input - Claims Updated.xlsx")
            self.assertTrue(result_path.exists())

    def test_writes_ten_thousand_invoice_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "large-input.xlsx"
            rows = (
                {
                    "Invoice": f"INV-{index}",
                    "AutomationStatus": "Processed",
                    "LastError": None,
                }
                for index in range(10_000)
            )

            result_path = write_claims_workbook(
                input_path,
                ["Invoice", "AutomationStatus", "LastError"],
                rows,
            )

            workbook = load_workbook(result_path, read_only=True)
            sheet = workbook["Claims"]
            self.assertEqual(sheet.max_row, 10_001)
            self.assertEqual(sheet["A10001"].value, "INV-9999")
            workbook.close()


if __name__ == "__main__":
    unittest.main()
