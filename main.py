"""Cigna desktop shell; input and portal integration are deliberately pending."""
import os
import ctypes
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from output_writer import write_claims_workbook
from portal_config import BROWSER_MODES, PortalSettings, load_settings, save_settings, open_portal
from search_ui import SearchAutomationMixin
from ui_tooltip import ToolTip

APP_NAME = "Cigna Claim Checker"
APP_ID = "Cigna.ClaimChecker.Desktop"
APP_ICON = Path(__file__).resolve().parent / "assets" / "cigna.ico"


class ClaimCheckerApp(SearchAutomationMixin, tk.Tk):
    BG, SURFACE, BORDER = "#FFFFFF", "#FFFFFF", "#D4DFEE"
    TEXT, MUTED, PRIMARY = "#122D55", "#576E8C", "#0033FF"
    GREEN, PALE = "#00B950", "#EDF2F8"

    def __init__(self):
        if os.name == "nt":
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        super().__init__()
        self.title(APP_NAME)
        self.iconbitmap(default=str(APP_ICON))
        self.iconbitmap(str(APP_ICON))
        self.geometry("1060x940")
        self.minsize(900, 880)
        self.configure(bg=self.BG)
        self.input_path = None
        self.output_path = None
        self.output_dir = None
        self.browser_session = None
        self._browser_results = queue.Queue()
        self._browser_opening = False
        settings_error = None
        try:
            self.settings = load_settings()
        except ValueError as error:
            self.settings = PortalSettings()
            settings_error = str(error)
        self.input_label = tk.StringVar(value="")
        self.output_folder_label = tk.StringVar()
        self.browser_mode = tk.StringVar(value=BROWSER_MODES[0])
        self.activity_status = tk.StringVar(value='Ready')
        self.batch_size = tk.StringVar(value="" if self.settings.batch_size is None else str(self.settings.batch_size))
        self.progress_status = tk.StringVar(value="Waiting to start")
        self.current_claim_var = tk.StringVar(value="Waiting to start")
        self._build_ui()
        self._init_search_ui()
        for button, description in (
                (self.open_button, "Open Cigna to sign in and complete MFA."),
                (self.start_button, "Check visits in Cigna and save the Claims report."),
                (self.stop_button, "Request a stop. Saved progress is kept."),
                (self.output_file_button, "Open the saved Claims report in Excel."),
                (self.new_run_button, "Prepare a fresh run for this file, ignoring saved progress."),
                (self.logs_button, "Open the folder with application logs.")):
            ToolTip(button, description)
        if settings_error:
            self.progress_status.set("Settings could not be loaded; review Portal Settings")
            self.after(100, lambda: messagebox.showwarning(APP_NAME, settings_error, parent=self))

    def _label(self, parent, text, **kwargs):
        return tk.Label(parent, text=text, bg=self.BG, fg=self.TEXT,
                        font=("Segoe UI", 10), **kwargs)

    def _build_ui(self):
        from desktop_ui import build_ui
        build_ui(self)

    def _append_activity(self, variable, *_):
        from datetime import datetime
        message = self.getvar(variable)
        if not message or message == self._last_activity:
            return
        self._last_activity = message
        self.activity_log.configure(state="normal")
        self.activity_log.insert("end", f"{datetime.now():%H:%M:%S}  {message}\n")
        if int(self.activity_log.index("end-1c").split(".")[0]) > 2000:
            self.activity_log.delete("1.0", "2.0")
        self.activity_log.see("end")
        self.activity_log.configure(state="disabled")

    def _copy_activity_log(self):
        self.clipboard_clear()
        self.clipboard_append(self.activity_log.get("1.0", "end-1c"))

    def _open_output_folder(self):
        self._open_path(self.output_path.parent if self.output_path else None)

    def _choose_output_folder(self):
        if self._search_running:
            return
        selected = filedialog.askdirectory(parent=self, title="Choose output folder",
            initialdir=str(self.output_dir or (self.input_path.parent if self.input_path else Path.home())),
            mustexist=True)
        if not selected:
            return
        self.output_dir = Path(selected)
        self.output_folder_label.set(str(self.output_dir))
        self.output_path = None
        self._update_output_buttons()
        try:
            if self.output_records:
                self.export_results([self.output_records[key] for key in sorted(self.output_records)])
        except (OSError, ValueError) as error:
            messagebox.showerror(APP_NAME, f"Could not save to the selected output folder: {error}", parent=self)
            return
        self.progress_status.set("Output folder selected. Reports will be saved here.")

    def _choose_input(self):
        if self._search_running:
            return
        selected = filedialog.askopenfilename(parent=self, title="Choose Cigna input file",
                                              filetypes=[("All files", "*.*")])
        if selected:
            self.select_input(Path(selected))

    def _select_input_shell(self, path):
        path = Path(path)
        if not path.is_file():
            raise ValueError("The selected input file does not exist.")
        self.input_path = path
        self.input_label.set(str(path))
        self.output_folder_label.set(str(self.output_dir or path.parent / f"{path.stem} - Claims Output"))
        self.output_path = None
        self._update_output_buttons()
        self.current_claim_var.set("Input selected; Cigna input mapping pending")
        self.progress_status.set("Setup pending — no claims processed")

    def _current_settings(self, search_url=None, dashboard_url=None):
        try:
            batch = int(self.batch_size.get()) if self.batch_size.get().strip() else None
        except ValueError:
            raise ValueError("Claims per batch must be a number between 1 and 1000.") from None
        settings = PortalSettings(
            search_url=self.settings.search_url if search_url is None else search_url.strip(),
            dashboard_url=self.settings.dashboard_url if dashboard_url is None else dashboard_url.strip(),
            browser_mode=BROWSER_MODES[0], batch_size=batch)
        settings.validate()
        return settings

    def _open_browser(self, dashboard=False):
        if self._browser_opening or self._search_running:
            return
        try:
            settings = self._current_settings()
            save_settings(settings)
            self.settings = settings
        except (OSError, ValueError) as error:
            messagebox.showerror(APP_NAME, str(error), parent=self)
            return
        self._browser_opening = True
        self.open_button.configure(state="disabled")
        self.progress_status.set("Opening Edge...")

        def launch():
            try:
                self._browser_results.put((open_portal(settings, dashboard=dashboard), None))
            except Exception as error:
                self._browser_results.put((None, error))

        threading.Thread(target=launch, daemon=True).start()
        self.after(100, self._poll_browser)

    def _poll_browser(self):
        try:
            session, error = self._browser_results.get_nowait()
        except queue.Empty:
            self.after(100, self._poll_browser)
            return
        self._browser_opening = False
        self.open_button.configure(state="normal")
        if error:
            self.progress_status.set("Browser could not be opened")
            messagebox.showerror(APP_NAME, str(error), parent=self)
            return
        self.browser_session = session
        self.progress_status.set("Browser opened — sign in and complete MFA")
        self.current_claim_var.set("Waiting for Cigna login; no claim search has run")

    def _configure_portal(self):
        if self._search_running:
            messagebox.showinfo(APP_NAME, 'End Automation before changing portal settings.', parent=self)
            return
        dialog = tk.Toplevel(self)
        dialog.title("Cigna Portal Settings")
        dialog.transient(self)
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=18)
        frame.pack(fill="both", expand=True)
        search = tk.StringVar(value=self.settings.search_url)
        dashboard = tk.StringVar(value=self.settings.dashboard_url)
        for row, (label, variable) in enumerate((("Claim search URL", search), ("Dashboard URL", dashboard))):
            ttk.Label(frame, text=label).grid(row=row*2, column=0, sticky="w", pady=(8, 4))
            ttk.Entry(frame, textvariable=variable, width=70).grid(row=row*2+1, column=0, columnspan=2, sticky="ew")
        ttk.Label(frame, text='Row by row: each Excel row is searched independently.\n'
                  'Matching claims load in batches of up to 3 tabs.').grid(
                      row=4, column=0, columnspan=2, sticky='w', pady=(12, 0))
        ttk.Label(frame, text="Separate window keeps a Cigna browser profile.\n"
                  "Sign in and complete MFA in the browser.").grid(row=7, column=0, columnspan=2, sticky="w", pady=12)

        def save():
            try:
                settings = self._current_settings(search.get(), dashboard.get())
                save_settings(settings)
            except (OSError, ValueError) as error:
                messagebox.showerror(APP_NAME, str(error), parent=dialog)
                return
            self.settings = settings
            self.progress_status.set('Portal settings saved: Row by row')
            dialog.destroy()

        save_button = ttk.Button(frame, text="Save Settings", command=save)
        save_button.grid(row=8, column=0, sticky="w")
        ToolTip(save_button, "Save these portal settings.")
        cancel_button = ttk.Button(frame, text="Cancel", command=dialog.destroy)
        cancel_button.grid(row=8, column=1, sticky="e")
        ToolTip(cancel_button, "Close without saving changes.")
        dialog.grab_set()

    def export_results(self, rows):
        """Accept normalized output rows from the future Cigna adapter."""
        if self.input_path is None:
            raise ValueError("Select an input before exporting results.")
        self.output_path = write_claims_workbook(self.input_path, rows=rows, output_dir=self.output_dir)
        self._update_output_buttons()
        return self.output_path

    def _update_output_buttons(self):
        state = "normal" if self.output_path and self.output_path.is_file() else "disabled"
        self.output_file_button.configure(state=state)
        self.output_folder_button.configure(state=state)
        if self.output_path:
            self.output_folder_label.set(str(self.output_path.parent))

    def _open_path(self, path):
        if path is None or not path.exists():
            messagebox.showinfo(APP_NAME, "No output has been created yet.", parent=self)
            return
        try:
            os.startfile(str(path))
        except OSError as error:
            messagebox.showerror(APP_NAME, f"Could not open output: {error}", parent=self)

    def _open_output_file(self):
        self._open_path(self.output_path)


def run_application(argv=None, app_logger=None):
    import argparse
    parser = argparse.ArgumentParser(description="Cigna Claim Checker")
    parser.add_argument("--input", type=Path, help="Open a Collection Transformer, AlayaCare or Kantime report on startup")
    parser.add_argument("--self-test", type=Path, metavar="REPORT", help="Check the packaged app with synthetic data and write a JSON report")
    arguments = parser.parse_args(argv)
    if arguments.self_test:
        from packaging_check import run_check
        raise SystemExit(run_check(arguments.self_test))
    app = ClaimCheckerApp()
    app._app_logger = app_logger
    if app_logger:
        app.log_path = app_logger.path
    if arguments.input:
        app.select_input(arguments.input)
    app.mainloop()


if __name__ == "__main__":
    from launch_cigna import launch
    launch()
