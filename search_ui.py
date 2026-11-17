"""Tk controls for automatic, sequential AlayaCare patient searches."""
import queue
import threading
import tkinter as tk
from pathlib import Path
from dataclasses import replace
from tkinter import ttk, messagebox
from alayacare_input import read_alayacare
from cigna_search import run_patient_searches
from kantime_engine.cancellation import CancellationToken
from portal_config import BROWSER_MODES
from cigna_run_state import prepare_run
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
        self.search_pause_seconds = 5
        self.first_name = tk.StringVar()
        self.last_name = tk.StringVar()
        self.member_number = tk.StringVar()
        self.search_preview = tk.StringVar(value="Select an AlayaCare .xlsx report")
        outer = self.winfo_children()[-1]
        lower = outer.grid_slaves(row=6, column=0)[0]
        preview = tk.LabelFrame(lower, text="Patient search", bg=self.BG, padx=10, pady=8)
        preview.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        preview.columnconfigure(1, weight=1)
        tk.Label(preview, textvariable=self.search_preview, bg=self.BG, wraplength=630,
                 anchor="w", justify="left").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 5))
        self.search_entries = []
        for row, (label, variable) in enumerate((("First name", self.first_name),
                ("Last name", self.last_name), ("Member Number", self.member_number)), 1):
            tk.Label(preview, text=label, bg=self.BG).grid(row=row, column=0, sticky="w", padx=(0, 10))
            entry = ttk.Entry(preview, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", pady=3)
            self.search_entries.append(entry)
        tk.Label(preview, text="Searches run automatically, 5 seconds apart. End Automation stops the run.",
                 bg=self.BG, wraplength=630).grid(row=4, column=0, columnspan=2, sticky="w", pady=5)
        self.protocol("WM_DELETE_WINDOW", self._close_search_ui)
        self.new_run_button = ttk.Button(self.rows_label.master, text="New run", command=self._new_run, state="disabled")
        self.new_run_button.pack(side="right", padx=6)
        ttk.Button(self.rows_label.master, text="Open Logs", command=self._open_logs).pack(side="right")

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
        try:
            self.report = read_alayacare(path)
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
            self.rows_label.configure(text=f"AlayaCare | {self.report.claim_count} visits with service dates")
            self.current_claim_var.set("AlayaCare loaded - ready for automatic patient searches")
            self.progress_status.set(f"Saved progress restored: {len(self.output_records)} visits recorded. Start continues the remaining visits."
                                     if self.output_records else "Start checks all visits automatically using their service dates")
            done = sum(row.get("AutomationStatus") == "Done" for row in self.output_records.values())
            percent = int(done / len(self.report.patients) * 100)
            self.progress["value"] = percent
            self.percent_label.configure(text=f"{percent}%")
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
        dates = (f" | {patient.service_date_from:%m/%d/%Y} - {patient.service_date_to:%m/%d/%Y}"
                 if patient.service_date_from and patient.service_date_to else "")
        self.search_preview.set(f"Visit {index + 1}/{len(self.report.patients)}: {patient.client_name}{dates}")

    def _show_next_patient(self):
        patient = (self.report.patients[self.patient_index]
                   if self.report and self.patient_index < len(self.report.patients) else None)
        if patient:
            self._display_patient(self.patient_index, patient)
        else:
            self.search_preview.set("All patient searches submitted" if self.report else "Select an AlayaCare .xlsx report")
        self.start_button.configure(state="normal" if patient and not self._search_running else "disabled")

    def _start(self):
        if self._search_running or self._browser_opening:
            return
        if not self.report or self.patient_index >= len(self.report.patients):
            messagebox.showinfo(self.title(), "Choose a valid AlayaCare report first.", parent=self)
            return
        values = tuple(variable.get().strip() for variable in (self.first_name, self.last_name, self.member_number))
        if not all(values):
            messagebox.showerror(self.title(), "First name, last name and Member Number are required.", parent=self)
            return
        if self.browser_mode.get() != BROWSER_MODES[0] or self.browser_session is None:
            messagebox.showinfo(self.title(), "Select Separate automation window, click Open Browser, and sign in to Cigna before Start.", parent=self)
            return
        patients = list(self.report.patients[self.patient_index:])
        patients[0] = replace(patients[0], first_name=values[0], last_name=values[1], member_number=values[2])
        self._search_cancel = CancellationToken()
        self._search_running = True
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.open_button.configure(state="disabled")
        for entry in self.search_entries:
            entry.configure(state="disabled")
        self.progress_status.set("Connecting to the automation browser...")
        self._search_thread = threading.Thread(target=run_patient_searches,
            args=(self.browser_session, patients, self.patient_index, self._search_cancel,
                  self._search_results, self.search_pause_seconds, self.input_path,
                  tuple(self.output_records.values()), self.run_id, self.state_root), daemon=True)
        self._search_thread.start()
        self.after(100, self._poll_search)

    def _poll_search(self):
        terminal = None
        while True:
            try:
                event, index, payload = self._search_results.get_nowait()
            except queue.Empty:
                break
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
            elif event == "retry":
                self.progress_status.set(payload)
            elif event == "submitted":
                self.patient_index = index + 1
                percent = int(self.patient_index / len(self.report.patients) * 100)
                self.progress["value"] = percent
                self.percent_label.configure(text=f"{percent}%")
                status = self.output_records.get(index + 1, {}).get("AutomationStatus", "Completed")
                self.current_claim_var.set(f"{payload.client_name}: {status}")
                self.progress_status.set(f"{self.patient_index}/{len(self.report.patients)} visits checked and saved - waiting 5 seconds")
            else:
                terminal = (event, payload)
        if terminal is None:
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
        self.stop_button.configure(state="disabled")
        self.open_button.configure(state="normal")
        for entry in self.search_entries:
            entry.configure(state="normal")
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
            self.progress_status.set(f"Finished: {self.patient_index} visits checked. Open Output File to review the Claims report.")
        elif event == "stopped":
            self.progress_status.set("Stopped. Start resumes with the next unsubmitted patient.")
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
