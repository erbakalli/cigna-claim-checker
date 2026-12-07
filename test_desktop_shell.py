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
    def test_output_folder_browse_exports_saved_rows_and_preserves_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "input.csv"
            source.write_text("synthetic", encoding="utf-8")
            selected = Path(directory) / "reports"
            selected.mkdir()
            self.app._select_input_shell(source)
            self.app.output_records = {1: {"Sr #": 1, "PatientName": "Test"}}
            with patch("main.filedialog.askdirectory", return_value=str(selected)):
                self.app._choose_output_folder()
            self.assertEqual(self.app.output_path.parent, selected)
            self.assertTrue(self.app.output_path.is_file())
            self.app._select_input_shell(source)
            self.assertEqual(self.app.output_folder_label.get(), str(selected))
            with patch("main.filedialog.askdirectory", return_value=""):
                self.app._choose_output_folder()
            self.assertEqual(self.app.output_dir, selected)

    def setUp(self):
        # Dispose old Tk objects on their owning thread before any worker runs.
        gc.collect()
        self.app = ClaimCheckerApp()
        self.app.withdraw()
        self.addCleanup(self.app.destroy)

    def test_portal_settings_only_offers_row_by_row(self):
        from tkinter import ttk
        with patch('main.save_settings') as save:
            self.app._configure_portal()
            dialog = next(widget for widget in self.app.winfo_children() if widget.winfo_class() == 'Toplevel')
            frame = dialog.winfo_children()[0]
            self.assertFalse(any(isinstance(widget, ttk.Combobox) for widget in frame.winfo_children()))
            self.assertFalse(any('By patient' in str(widget.cget('text'))
                                 for widget in frame.winfo_children() if isinstance(widget, ttk.Label)))
            next(widget for widget in frame.winfo_children()
                 if isinstance(widget, ttk.Button) and widget['text'] == 'Save Settings').invoke()
        self.assertEqual(save.call_args.args[0].processing_mode, 'Row by row')
        self.assertIn('Row by row', self.app.processing_hint.get())

    def test_start_uses_validated_report_instead_of_display_variables(self):
        self.app.batch_size.set("10")
        visit = PatientSearch("Test Person", "Test", "Person", "U00000101", 2,
                              service_date_from=date(2026, 1, 1), service_date_to=date(2026, 1, 1))
        self.app.report = AlayaCareReport((visit,), 1, "Claims")
        self.app._show_next_patient()
        self.app.first_name.set("")
        self.app.member_number.set("STALE DISPLAY")
        self.app.browser_session = MagicMock()
        with patch("search_ui.threading.Thread") as worker, patch("search_ui.messagebox.showerror") as error:
            self.app._start()
        self.app._search_running = False
        error.assert_not_called()
        self.assertEqual(worker.call_args.kwargs["args"][1], [visit])
        self.assertEqual(worker.call_args.kwargs["kwargs"], {"output_dir": self.app.output_dir, "batch_limit": 10})

    def test_blank_batch_means_all_and_batch_completion_allows_continue(self):
        self.app.batch_size.set("")
        self.assertIsNone(self.app._current_settings().batch_size)
        visit = PatientSearch("Test Person", "Test", "Person", "000123", 2)
        self.app.report = AlayaCareReport((visit, visit), 2, "Claims")
        self.app.patient_index = 1
        self.app._finish_search("finished", None)
        self.assertEqual(str(self.app.start_button["state"]), "normal")
        self.assertIn("next batch", self.app.progress_status.get())

    def test_invalid_new_report_clears_previous_patient_display(self):
        self.app.first_name.set("Previous patient")
        self.app.last_name.set("Previous last name")
        self.app.member_number.set("Previous ID")
        self.app.dob.set("01/01/1970")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.csv"
            path.write_text("unmapped,input\n", encoding="utf-8")
            self.app.select_input(path)
        self.assertEqual([variable.get() for variable in (self.app.first_name, self.app.last_name,
                                                         self.app.member_number, self.app.dob)], [""] * 4)

    def test_completed_report_shows_its_own_last_patient(self):
        visit = PatientSearch("Current Patient", "Current", "Patient", "CURRENT-ID", 2)
        self.app.report = AlayaCareReport((visit,), 1, "Claims")
        self.app.patient_index = 1
        self.app.first_name.set("Stale patient")
        self.app._show_next_patient()
        self.assertEqual(self.app.first_name.get(), "Current")
        self.assertEqual(self.app.member_number.get(), "CURRENT-ID")
        self.assertEqual(str(self.app.start_button["state"]), "disabled")

    def test_worker_activity_indicator_keeps_updating_while_waiting_for_portal(self):
        self.app._search_running = True
        self.app._worker_started = time.monotonic() - 70
        self.app._last_worker_update = time.monotonic() - 12
        self.app._search_thread = MagicMock()
        self.app._poll_search()
        self.assertIn('elapsed 1:10', self.app.activity_status.get())
        self.assertIn('last update 12s ago', self.app.activity_status.get())
        self.app._search_running = False

    def test_small_progress_shows_completed_count_instead_of_zero_percent(self):
        visit = PatientSearch('Test Person', 'Test', 'Person', 'U00000101', 2,
            service_date_from=date(2026, 1, 1), service_date_to=date(2026, 1, 1))
        self.app.report = AlayaCareReport((visit,) * 1000, 1000, 'Claims')
        self.app._search_results.put(('record', None, {'Sr #': 1, 'AutomationStatus': 'Done'}))
        self.app._search_results.put(('submitted', 0, visit))
        self.app._search_results.put(('stopped', None, None))
        self.app._poll_search()
        self.assertEqual(self.app.percent_label['text'], '0.1% (1/1000)')

    def test_manual_review_counts_as_processed_and_does_not_show_error_dialog(self):
        from test_patient_plan import PatientPlanTests
        self.app.report = AlayaCareReport(PatientPlanTests().visits(), 3, 'Claims')
        for index, visit in enumerate(self.app.report.patients):
            self.app._search_results.put(('record', None, {'Sr #': index + 1,
                'AutomationStatus': 'Manual review' if index == 0 else 'Done'}))
            self.app._search_results.put(('submitted', index, visit))
        self.app._search_results.put(('finished', None, None))
        with patch('search_ui.messagebox.showerror') as error:
            self.app._poll_search()
        error.assert_not_called()
        self.assertEqual(self.app.patient_index, 3)
        self.assertEqual(self.app.percent_label['text'], '100.0% (3/3)')
        self.assertIn('1 need manual review', self.app.progress_status.get())

    def test_auth_pause_shows_login_instructions_without_generic_error(self):
        self.app.report = AlayaCareReport((
            PatientSearch('Test Person', 'Test', 'Person', 'U00000101', 2,
                          service_date_from=date(2026, 1, 1), service_date_to=date(2026, 1, 1)),
        ), 1, 'Claims')
        with patch('search_ui.messagebox.showwarning') as warning, \
             patch('search_ui.messagebox.showerror') as error:
            self.app._finish_search('auth_required', 'Sign in again and click Start.')
        warning.assert_called_once()
        error.assert_not_called()
        self.assertEqual(self.app.patient_index, 0)
        self.assertEqual(str(self.app.start_button['state']), 'normal')
        self.assertIn('Progress saved', self.app.progress_status.get())

    def test_excel_analysis_is_visible_before_import_and_preserves_rows(self):
        from test_patient_plan import PatientPlanTests
        report = AlayaCareReport(PatientPlanTests().visits(), 3, 'Claims')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'input.xlsx'
            source.write_bytes(b'synthetic')
            self.app.state_root = Path(directory) / 'state'
            def read(path):
                self.assertIn('Analyzing Excel', self.app.progress_status.get())
                self.assertEqual(str(self.app.start_button['state']), 'disabled')
                return report
            with patch('search_ui.read_report', side_effect=read):
                self.app.select_input(source)
            self.assertEqual(self.app.report.patients, report.patients)
            self.assertIn('3 visits', self.app.rows_label['text'])
            self.assertIn('Row by row', self.app.rows_label['text'])

    def test_out_of_order_completion_does_not_skip_unfinished_rows(self):
        from test_patient_plan import PatientPlanTests
        self.app.report = AlayaCareReport(PatientPlanTests().visits(), 3, 'Claims')
        self.app._search_results.put(('record', None, {'Sr #': 3, 'AutomationStatus': 'Done'}))
        self.app._search_results.put(('submitted', 2, self.app.report.patients[2]))
        self.app._search_results.put(('stopped', None, None))
        self.app._poll_search()
        self.assertEqual(self.app.patient_index, 0)
        self.assertEqual(self.app.progress['value'], 33)
        self.assertEqual(str(self.app.start_button['state']), 'normal')

    def test_kantime_selection_start_and_saved_progress(self):
        from test_kantime_input import KantimeInputTests
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "kantime.csv"
            KantimeInputTests().write_csv(source)
            self.app.state_root = Path(directory) / "state"
            self.app.select_input(source)
            self.assertEqual(self.app.report.report_type, "Kantime")
            self.assertEqual(self.app.dob.get(), "01/02/1970")
            self.assertEqual(self.app.member_number.get(), "1AB2CD3EF45")
            self.assertEqual(str(self.app.start_button["state"]), "normal")
            self.app.browser_mode.set(BROWSER_MODES[0])
            self.app.browser_session = MagicMock()
            self.app.search_pause_seconds = 0
            with patch("cigna_search.submit_patient_search") as submit, patch("cigna_search.process_visit", return_value={
                    "Sr #": 1, "AutomationStatus": "Done"}):
                self.app._start()
                deadline = time.monotonic() + 5
                while self.app._search_running and time.monotonic() < deadline:
                    self.app.update()
                    time.sleep(0.01)
            self.assertFalse(self.app._search_running)
            self.assertEqual(submit.call_args.kwargs["dob"], date(1970, 1, 2))
            self.assertTrue(self.app.output_path.is_file())
            self.app.select_input(source)
            self.assertEqual(self.app.patient_index, 1)
            self.assertEqual(self.app.output_records[1]["AutomationStatus"], "Done")

    def test_successful_search_advances_patient_and_detaches_on_worker_thread(self):
        self.app.report = AlayaCareReport((
            PatientSearch("Test Person", "Test", "Person", "U00000101", 2, service_date_from=date(2026, 1, 1), service_date_to=date(2026, 1, 1)),
            PatientSearch("Sample Patient", "Sample", "Patient", "U00000201", 3, service_date_from=date(2026, 1, 2), service_date_to=date(2026, 1, 2)),
        ), 2, "Claims")
        self.app._show_next_patient()
        self.app.browser_mode.set(BROWSER_MODES[0])
        self.app.browser_session = MagicMock()
        self.app.search_pause_seconds = 0
        def output(page, visit, index, cancel, **kwargs):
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
