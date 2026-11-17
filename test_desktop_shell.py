import tempfile
import unittest
import time
import gc
from datetime import date
from pathlib import Path
from unittest.mock import patch
from openpyxl import load_workbook
from main import APP_NAME, ClaimCheckerApp
from output_writer import CLAIM_OUTPUT_COLUMNS
from alayacare_input import AlayaCareReport, PatientSearch
from portal_config import BROWSER_MODES
from unittest.mock import MagicMock


class DesktopShellTests(unittest.TestCase):
    def setUp(self):
        # Dispose old Tk objects on their owning thread before any worker runs.
        gc.collect()
        self.app = ClaimCheckerApp()
        self.app.withdraw()
        self.addCleanup(self.app.destroy)

    def test_successful_search_advances_patient_and_detaches_on_worker_thread(self):
        self.app.report = AlayaCareReport((
            PatientSearch("Test Person", "Test", "Person", "U00000101", 2, service_date_from=date(2026, 1, 1), service_date_to=date(2026, 1, 1)),
            PatientSearch("Sample Patient", "Sample", "Patient", "U00000201", 3, service_date_from=date(2026, 1, 2), service_date_to=date(2026, 1, 2)),
        ), 2, "Claims")
        self.app._show_next_patient()
        self.app.browser_mode.set(BROWSER_MODES[0])
        self.app.browser_session = MagicMock()
        self.app.search_pause_seconds = 0
        def output(page, visit, index, cancel):
            return {"Sr #": index + 1, "AutomationStatus": "Done"}
        with patch("cigna_search.submit_patient_search") as submit, patch("cigna_search.process_visit", side_effect=output):
            self.app._start()
            self.app._start()  # Repeated Start must not submit twice.
            deadline = time.monotonic() + 5
            while self.app._search_running and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.assertFalse(self.app._search_running)
            self.assertEqual(submit.call_count, 2)
            self.app.browser_session.detach.assert_called_once()
            self.assertEqual(self.app.patient_index, 2)
            self.assertEqual(self.app.first_name.get(), "Sample")
            self.assertEqual(self.app.progress["value"], 100)
            self.assertIsNone(self.app.output_path)

    def test_failed_search_does_not_advance_and_restores_start(self):
        self.app.report = AlayaCareReport((
            PatientSearch("Test Middle Person", "Test", "Middle Person", "U00000101", 2, True, date(2026, 1, 1), date(2026, 1, 1)),
        ), 1, "Claims")
        self.app._show_next_patient()
        self.app.browser_mode.set(BROWSER_MODES[0])
        self.app.browser_session = MagicMock()
        with patch("search_ui.messagebox.showerror") as error, patch("cigna_search.submit_patient_search", side_effect=RuntimeError()) as submit:
            self.app._start()
            deadline = time.monotonic() + 5
            while self.app._search_running and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.assertFalse(self.app._search_running)
            error.assert_called_once()
            self.assertEqual(self.app.patient_index, 0)
            self.assertEqual(str(self.app.start_button["state"]), "normal")
            self.app.browser_session.detach.assert_called_once()

    def test_input_selection_does_not_enable_unconfigured_search(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "different-input.csv"
            path.write_text("unmapped,input\n", encoding="utf-8")
            self.app.select_input(path)
            self.assertEqual(self.app.title(), APP_NAME)
            self.assertEqual(str(self.app.start_button["state"]), "disabled")
            self.assertEqual(str(self.app.stop_button["state"]), "disabled")
            self.assertEqual(self.app.progress["value"], 0)
            self.assertIsNone(self.app.output_path)
            with patch("main.messagebox.showinfo") as info:
                self.app._start()
                info.assert_called_once()
            self.assertEqual(path.read_text(encoding="utf-8"), "unmapped,input\n")

    def test_open_browser_saves_settings_and_opens_search(self):
        self.app.batch_size.set("25")
        with patch("main.save_settings") as save, patch("main.open_portal") as launch:
            self.app._open_browser()
            deadline = time.monotonic() + 5
            while self.app._browser_opening and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.assertFalse(self.app._browser_opening)
            self.assertEqual(save.call_args.args[0].batch_size, 25)
            self.assertEqual(launch.call_args.args[0], save.call_args.args[0])
            self.assertFalse(launch.call_args.kwargs["dashboard"])
            self.assertEqual(str(self.app.start_button["state"]), "disabled")

    def test_browser_failure_restores_button_and_reports_error(self):
        from kantime_engine.browser import BrowserSessionError
        with patch("main.save_settings"), \
                patch("main.open_portal", side_effect=BrowserSessionError("Edge unavailable")), \
                patch("main.messagebox.showerror") as error:
            self.app._open_browser()
            deadline = time.monotonic() + 5
            while self.app._browser_opening and time.monotonic() < deadline:
                self.app.update()
                time.sleep(0.01)
            self.assertFalse(self.app._browser_opening)
            self.assertEqual(str(self.app.open_button["state"]), "normal")
            error.assert_called_once()

    def test_invalid_batch_prevents_browser_launch(self):
        self.app.batch_size.set("abc")
        with patch("main.open_portal") as launch, patch("main.messagebox.showerror") as error:
            self.app._open_browser()
            launch.assert_not_called()
            error.assert_called_once()

    def test_export_and_switching_input_updates_output_shortcuts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.csv"
            path.write_text("source", encoding="utf-8")
            self.app.select_input(path)
            output = self.app.export_results([{"PatientName": "Synthetic", "AutomationStatus": "Done"}])
            workbook = load_workbook(output)
            self.assertEqual(tuple(c.value for c in workbook["Claims"][1]), CLAIM_OUTPUT_COLUMNS)
            workbook.close()
            self.assertEqual(str(self.app.output_file_button["state"]), "normal")
            with patch("main.os.startfile") as open_file:
                self.app._open_output_file()
                open_file.assert_called_once_with(str(output))
            self.app.select_input(path)
            self.assertEqual(str(self.app.output_file_button["state"]), "disabled")
            self.assertIsNone(self.app.output_path)
            self.assertEqual(path.read_text(encoding="utf-8"), "source")


if __name__ == "__main__":
    unittest.main()
