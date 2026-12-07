"""Tk controls for automatic, sequential AlayaCare patient searches."""
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk, messagebox
from kantime_input import read_report
from cigna_search import run_patient_searches
from kantime_engine.cancellation import CancellationToken
from portal_config import BROWSER_MODES
from cigna_run_state import prepare_run
from cigna_output_rules import COMPLETED_STATUSES
from diagnostics import new_logger, log_exception


class SearchAutomationMixin:
    def _init_search_ui(self):
        self.report = None
        self.patient_index = 0
        self._search_running = False
        self._search_results = queue.Queue()
        self._search_cancel = None
        self._search_thread = None
        self.output_records = {}
        self.run_id = None
        self.state_root = None
        self.log_path = None
        self._app_logger = None
        self.search_pause_seconds = 1
        self.processing_hint = tk.StringVar()
        self._update_mode_hint()
        self.first_name = tk.StringVar()
        self.last_name = tk.StringVar()
        self.member_number = tk.StringVar()
        self.dob = tk.StringVar()
        self.search_preview = tk.StringVar()
        preview = tk.Frame(self.details_panel, bg=self.SURFACE,
                           highlightbackground=self.BORDER, highlightthickness=1, padx=12, pady=9)
        preview.grid(row=0, column=0, sticky="ew", pady=(2, 0))
        tk.Label(preview, text="Current Patient", bg=self.SURFACE, fg=self.TEXT,
                 font=("Segoe UI", 10, "bold")).grid(row=0, column=0, columnspan=4, sticky="w")
        tk.Label(preview, textvariable=self.search_preview, bg=self.SURFACE,
                 fg=self.MUTED, font=("Segoe UI", 9), wraplength=800,
                 anchor="w", justify="left").grid(row=1, column=0, columnspan=4, sticky="ew", pady=(3, 6))
        for column, (label, variable) in enumerate((("First name", self.first_name),
                ("Last name", self.last_name), ("Member Number / MBI", self.member_number),
                ("DOB (MM/DD/YYYY)", self.dob))):
            preview.columnconfigure(column, weight=1, uniform="patient")
            tk.Label(preview, text=label, bg=self.SURFACE, fg=self.MUTED,
                     font=("Segoe UI", 9), anchor="w").grid(row=2, column=column, sticky="ew")
            tk.Label(preview, textvariable=variable, bg=self.SURFACE, fg=self.TEXT,
                     font=("Segoe UI", 10), anchor="w").grid(row=3, column=column, sticky="ew", pady=(2, 0))
        self.protocol("WM_DELETE_WINDOW", self._close_search_ui)
        self.new_run_button = ttk.Button(self.rows_label.master, text="New run", command=self._new_run, state="disabled", style="Utility.TButton")
        self.new_run_button.pack(side="right", padx=6)
        self.logs_button = ttk.Button(self.rows_label.master, text="Open Logs", command=self._open_logs, style="Utility.TButton")
        self.logs_button.pack(side="right")

    def _update_mode_hint(self):
        self.processing_hint.set('Row by row: exact service dates; up to 3 claim tabs load together. Results saved after every row. End Automation stops the run.')

    def select_input(self, path, *, fresh=False):
        if self._search_running:
            raise ValueError("End the current search before changing the input.")
        self._select_input_shell(path)
        self.report = None
        self.output_records = {}
        self.patient_index = 0
        self.run_id = None
        self.progress["value"] = 0
        self.percent_label.configure(text="0%")
        self.progress_status.set('Analyzing Excel: validating rows and service dates...')
        self.current_claim_var.set('Analyzing Excel...')
        self.start_button.configure(state='disabled')
        self.update_idletasks()
        try:
            self.report = read_report(path)
            self.run_id, self.patient_index, self.output_records = prepare_run(path, self.report, self.state_root, fresh)
            if self.output_records:
                self.export_results([self.output_records[key] for key in sorted(self.output_records)])
        except Exception as error:
            self.report = None
            self.new_run_button.configure(state="disabled")
            self.rows_label.configure(text="Report: unsupported or invalid")
            self.current_claim_var.set("No search has run")
            self.progress_status.set(str(error))
        else:
            self.new_run_button.configure(state="normal")
            self.rows_label.configure(text=f"{self.report.report_type} | {self.report.claim_count} visits | Row by row")
            self.current_claim_var.set(f"{self.report.report_type} loaded - ready for automatic patient searches")
            self.progress_status.set(f"Saved progress restored: {len(self.output_records)} visits recorded. Start continues the remaining visits."
                                     if self.output_records else f"Analysis complete: {self.report.claim_count} visits. Row by row, in Excel order.")
            done = sum(row.get("AutomationStatus") in COMPLETED_STATUSES for row in self.output_records.values())
            percent = int(done / len(self.report.patients) * 100)
            self.progress["value"] = percent
            self.percent_label.configure(text=f'{done / len(self.report.patients) * 100:.1f}% ({done}/{len(self.report.patients)})')
        self._show_next_patient()

    def _new_run(self):
        if not self._search_running and self.input_path and self.report:
            self.select_input(self.input_path, fresh=True)

    def _open_logs(self):
        from diagnostics import LOCAL_ROOT
        self._open_path(self.log_path.parent if self.log_path else LOCAL_ROOT / "diagnostics" / "Logs")

    def report_callback_exception(self, exc_type, value, trace):
        try:
            if self._app_logger is None:
                self._app_logger = new_logger()
            self.log_path = self._app_logger.path
            log_exception(self._app_logger, "gui.callback_failed", value.with_traceback(trace), "GUI callback failed")
        finally:
            if self._search_running:
                self._stop()
            messagebox.showerror(self.title(), "An application error occurred. Details were recorded in Open Logs.", parent=self)

    def _display_patient(self, index, patient):
        self.first_name.set(patient.first_name)
        self.last_name.set(patient.last_name)
        self.member_number.set(patient.member_number)
        self.dob.set(patient.dob.strftime("%m/%d/%Y") if patient.dob else "")
        dob_mode = patient.search_mode == "dob_mbi"
        dates = (f" | {patient.service_date_from:%m/%d/%Y} - {patient.service_date_to:%m/%d/%Y}"
                 if patient.service_date_from and patient.service_date_to else "")
        mode = "DOB + MBI" if dob_mode else "Name + Member Number"
        self.search_preview.set(f"Visit {index + 1}/{len(self.report.patients)}: {patient.client_name}{dates} | {mode}")

    def _show_next_patient(self):
        patient = (self.report.patients[self.patient_index]
                   if self.report and self.patient_index < len(self.report.patients) else None)
        if patient:
            self._display_patient(self.patient_index, patient)
        else:
            if self.report:
                self._display_patient(len(self.report.patients) - 1, self.report.patients[-1])
            else:
                for variable in (self.first_name, self.last_name, self.member_number, self.dob):
                    variable.set("")
            self.search_preview.set("All patient searches submitted" if self.report else "")
        self.start_button.configure(state="normal" if patient and not self._search_running else "disabled")

    def _start(self):
        if self._search_running or self._browser_opening:
            return
        if not self.report or self.patient_index >= len(self.report.patients):
            messagebox.showinfo(self.title(), "Choose a valid Collection Transformer, AlayaCare or Kantime report first.", parent=self)
            return
        if self.browser_mode.get() != BROWSER_MODES[0] or self.browser_session is None:
            messagebox.showinfo(self.title(), "Click Open Browser and sign in to Cigna before Start.", parent=self)
            return
        patients = list(self.report.patients[self.patient_index:])
        try:
            batch_limit = self._current_settings().batch_size
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return
        self._search_cancel = CancellationToken()
        self._search_running = True
        self._worker_started = self._last_worker_update = time.monotonic()
        self.activity_status.set('Running | connecting to Cigna')
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        self.progress_status.set("Connecting to the automation browser...")
        self._search_thread = threading.Thread(target=run_patient_searches,
            args=(self.browser_session, patients, self.patient_index, self._search_cancel,
                  self._search_results, self.search_pause_seconds, self.input_path,
                  tuple(self.output_records.values()), self.run_id, self.state_root),
            kwargs={"output_dir": self.output_dir, "batch_limit": batch_limit},
            daemon=True)
        self._search_thread.start()
        self.after(100, self._poll_search)

    def _poll_search(self):
        terminal = None
        while True:
            try:
                event, index, payload = self._search_results.get_nowait()
            except queue.Empty:
                break
            self._last_worker_update = time.monotonic()
            if event == "searching":
                self._display_patient(index, payload)
                self.current_claim_var.set(f"Searching: {payload.client_name}")
                self.progress_status.set(f"Searching visit {index + 1}/{len(self.report.patients)} with service dates...")
            elif event == "reading":
                self.current_claim_var.set(f"Matching and reading claim: {payload.client_name}")
                self.progress_status.set(f"Checking claim details for visit {index + 1}/{len(self.report.patients)}...")
            elif event == "record":
                self.output_records[payload["Sr #"]] = payload
            elif event == "output":
                self.output_path = Path(payload)
                self._update_output_buttons()
            elif event == "log":
                self.log_path = Path(payload)
            elif event in {"retry", "analyzing", 'progress'}:
                self.progress_status.set(payload)
            elif event == 'plan':
                self.progress_status.set(f'Analyzed {payload} remaining rows. Processing in Excel order.')
            elif event == "submitted":
                done = {number - 1 for number, row in self.output_records.items() if row.get('AutomationStatus') in COMPLETED_STATUSES}
                self.patient_index = next((i for i in range(len(self.report.patients)) if i not in done), len(self.report.patients))
                percent = int(len(done) / len(self.report.patients) * 100)
                self.progress["value"] = percent
                self.percent_label.configure(text=f"{len(done) / len(self.report.patients) * 100:.1f}% ({len(done)}/{len(self.report.patients)})")
                status = self.output_records.get(index + 1, {}).get("AutomationStatus", "Completed")
                self.current_claim_var.set(f"{payload.client_name}: {status}")
                self.progress_status.set(f"{len(done)}/{len(self.report.patients)} visits checked and saved")
            else:
                terminal = (event, payload)
        if terminal is None:
            now = time.monotonic()
            elapsed = int(now - getattr(self, '_worker_started', now))
            waiting = int(now - getattr(self, '_last_worker_update', now))
            self.activity_status.set(f'Running | elapsed {elapsed // 60}:{elapsed % 60:02d} | last update {waiting}s ago')
            if self._search_thread and not self._search_thread.is_alive():
                self._finish_search("error", "The worker ended unexpectedly. Check Open Logs; saved progress is retained.")
                return
            self.after(100, self._poll_search)
            return
        # The worker detaches before a new run may attach again.
        if self._search_thread and self._search_thread.is_alive():
            self._pending_terminal = terminal
            self.after(100, self._finish_when_detached)
        else:
            self._finish_search(*terminal)

    def _finish_when_detached(self):
        if self._search_thread.is_alive():
            self.after(100, self._finish_when_detached)
        else:
            self._finish_search(*self._pending_terminal)

    def _finish_search(self, event, detail):
        self._search_running = False
        self.activity_status.set('Completed' if event == 'finished' else 'Paused — progress saved')
        self.stop_button.configure(state="disabled")
        self.open_button.configure(state="normal")
        if self.run_id and self.report:
            try:
                self.run_id, self.patient_index, self.output_records = prepare_run(self.input_path, self.report, self.state_root)
            except Exception as error:
                self.start_button.configure(state="disabled")
                self.progress_status.set("Saved progress could not be restored. Reload the input before Start.")
                self.report_callback_exception(type(error), error, error.__traceback__)
                return
        self._show_next_patient()
        if event == "finished":
            manual = sum(row.get('AutomationStatus') == 'Manual review' or
                         'MANUAL REVIEW REQUIRED' in str(row.get('Note(s)/ Follow Up', ''))
                         for row in self.output_records.values())
            if self.report and self.patient_index < len(self.report.patients):
                self.activity_status.set("Batch complete | progress saved")
                self.progress_status.set(f"Batch complete: {self.patient_index}/{len(self.report.patients)} visits processed; {manual} need manual review. Select Start Checking for the next batch.")
            else:
                self.progress_status.set(f"Finished: {self.patient_index} visits processed; {manual} need manual review. Open Report to review the Claims report.")
        elif event == "stopped":
            self.progress_status.set("Stopped. Start resumes with the next unsubmitted patient.")
        elif event == "auth_required":
            self.progress_status.set("Paused: Cigna sign-in required. Progress saved; sign in and click Start to resume.")
            messagebox.showwarning(self.title(),
                f"Automation paused; progress is saved.\n{detail}\nThe unfinished visit will be checked again.", parent=self)
        else:
            self.progress_status.set(f"Search stopped: {detail}")
            messagebox.showerror(self.title(), f"Search stopped.\n{detail}\nCheck the automation browser before retrying.", parent=self)

    def _stop(self):
        if self._search_running and self._search_cancel:
            self._search_cancel.cancel()
            self.stop_button.configure(state="disabled")
            self.progress_status.set("Stopping - a submitted search cannot be undone")
        else:
            self.progress_status.set("No automation is running")

    def _close_search_ui(self):
        if self._search_running:
            self._stop()
            self.after(100, self._close_search_ui)
        else:
            self.destroy()
