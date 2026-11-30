"""Cigna desktop shell; input and portal integration are deliberately pending."""
import os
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


class ClaimCheckerApp(SearchAutomationMixin, tk.Tk):
    BG, SURFACE, BORDER = "#FAFAFA", "#FFFFFF", "#E5E7EB"
    TEXT, MUTED, PRIMARY = "#111827", "#6B7280", "#075985"

    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("760x840")
        self.minsize(720, 700)
        self.configure(bg=self.BG)
        self.input_path = None
        self.output_path = None
        self.browser_session = None
        self._browser_results = queue.Queue()
        self._browser_opening = False
        settings_error = None
        try:
            self.settings = load_settings()
        except ValueError as error:
            self.settings = PortalSettings()
            settings_error = str(error)
        self.input_label = tk.StringVar(value="Click to select an input file")
        self.browser_mode = tk.StringVar(value=BROWSER_MODES[0])
        self.activity_status = tk.StringVar(value='Ready')
        self.batch_size = tk.StringVar(value="10")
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

    def _button(self, parent, text, command, color):
        return tk.Button(parent, text=text, command=command,
                         font=("Segoe UI", 10, "bold"), bg=color, fg="white",
                         disabledforeground="white", activebackground=color,
                         activeforeground="white", relief="flat", padx=6,
                         pady=7, cursor="hand2")

    def _build_ui(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Engine.Horizontal.TProgressbar", troughcolor=self.BORDER,
                        background=self.PRIMARY, thickness=14)
        outer = tk.Frame(self, bg=self.BG, padx=22, pady=16)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(6, weight=1)
        self._label(outer, "Collection Transformer / AlayaCare / Kantime — check visits and save Claims output.",
                    anchor="w").grid(row=1, column=0, sticky="ew", pady=(2, 12))
        form = tk.Frame(outer, bg=self.BG)
        form.grid(row=2, column=0, sticky="ew")
        form.columnconfigure(1, weight=1)
        for row, text in enumerate(("Input file (click to select)", "Claims per batch")):
            label = self._label(form, text, anchor="w")
            label.grid(row=row, column=0, sticky="w", padx=(0, 12), pady=5)
            if row == 0:
                label.configure(cursor="hand2")
                label.bind("<Button-1>", lambda event: self._choose_input())
        entry = tk.Entry(form, textvariable=self.input_label, state="readonly",
                         readonlybackground=self.SURFACE, fg=self.TEXT,
                         font=("Segoe UI", 10), relief="solid", bd=1, cursor="hand2")
        entry.grid(row=0, column=1, sticky="ew", ipady=7, pady=5)
        entry.bind("<Button-1>", lambda event: self._choose_input())
        entry.bind("<Return>", lambda event: self._choose_input())
        ttk.Spinbox(form, from_=1, to=1000, textvariable=self.batch_size,
                    font=("Segoe UI", 10)).grid(row=1, column=1, sticky="ew", pady=5)
        settings_row = tk.Frame(outer, bg=self.BG)
        settings_row.grid(row=3, column=0, sticky="ew", pady=(10, 8))
        self.rows_label = self._label(settings_row, "Rows: —", anchor="w")
        self.rows_label.pack(side="left")
        self.portal_settings_button = tk.Button(
            settings_row, text="⚙", command=self._configure_portal,
            font=("Segoe UI Symbol", 16), bg=self.BG, fg=self.MUTED,
            activebackground=self.BG, activeforeground=self.TEXT,
            relief="flat", overrelief="flat", borderwidth=0,
            highlightthickness=0, padx=4, pady=0, cursor="hand2")
        self.portal_settings_button.pack(side="right")
        controls = tk.Frame(outer, bg=self.BG)
        controls.grid(row=5, column=0, sticky="ew")
        buttons = self.action_buttons = tk.Frame(controls, bg=self.BG)
        buttons.pack(fill="x", pady=(4, 12))
        self.open_button = self._button(buttons, "Open Browser", self._open_browser, "#3D5A73")
        self.start_button = self._button(buttons, "Start Automation", self._start, "#42745B")
        self.stop_button = self._button(buttons, "End Automation", self._stop, "#96545B")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="disabled")
        self.output_file_button = self._button(buttons, "Open Output File", self._open_output_file, "#475569")
        for column, button in enumerate((self.open_button, self.start_button, self.stop_button,
                                         self.output_file_button)):
            buttons.columnconfigure(column, weight=1)
            button.grid(row=0, column=column, sticky="nsew", padx=(0, 8 if column < 3 else 0))
        self._update_output_buttons()
        progress = tk.Frame(controls, bg=self.SURFACE, highlightthickness=1,
                            highlightbackground=self.BORDER, padx=14, pady=10)
        progress.pack(fill="x")
        tk.Label(progress, text="Automation Progress", font=("Segoe UI", 10, "bold"),
                 bg=self.SURFACE, fg=self.TEXT).pack(anchor="w")
        self.percent_label = tk.Label(progress, text="0%", font=("Segoe UI", 10, "bold"), bg=self.SURFACE,
                                      fg=self.PRIMARY)
        self.percent_label.place(relx=1, x=0, y=0, anchor="ne")
        self.progress = ttk.Progressbar(progress, maximum=100, value=0,
                                       style="Engine.Horizontal.TProgressbar")
        self.progress.pack(fill="x", pady=(9, 5))
        tk.Label(progress, textvariable=self.progress_status, bg=self.SURFACE,
                 fg=self.MUTED, font=("Segoe UI", 9), anchor="w", wraplength=680, justify='left').pack(fill="x")
        tk.Label(progress, textvariable=self.activity_status, bg=self.SURFACE,
                 fg=self.MUTED, font=('Segoe UI', 9), anchor='w').pack(fill='x', pady=(3, 0))
        lower = tk.Frame(outer, bg=self.BG)
        lower.grid(row=6, column=0, sticky="nsew", pady=(8, 0))
        lower.columnconfigure(0, weight=1)
        lower.rowconfigure(4, weight=1)
        tk.Label(lower, text="Open Browser, then sign in to Cigna and complete MFA. "
                 "Use Separate automation window. Start checks every visit and saves the Claims output automatically.", justify="left", wraplength=650,
                 anchor="w", font=("Segoe UI", 9), bg="#EEF2FF", fg="#3730A3",
                 padx=12, pady=8).grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self._label(lower, "Current Claim", anchor="w").grid(row=1, column=0, sticky="ew", pady=(0, 5))
        tk.Label(lower, textvariable=self.current_claim_var, font=("Segoe UI", 12),
                 bg=self.SURFACE, fg=self.PRIMARY, anchor="w", justify="left",
                 wraplength=650, padx=12, pady=14).grid(row=2, column=0, sticky="new")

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
        self.output_path = None
        self._update_output_buttons()
        self.current_claim_var.set("Input selected; Cigna input mapping pending")
        self.progress_status.set("Setup pending — no claims processed")

    def _current_settings(self, search_url=None, dashboard_url=None):
        try:
            batch = int(self.batch_size.get())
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
        self.output_path = write_claims_workbook(self.input_path, rows=rows)
        self._update_output_buttons()
        return self.output_path

    def _update_output_buttons(self):
        state = "normal" if self.output_path and self.output_path.is_file() else "disabled"
        self.output_file_button.configure(state=state)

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
    arguments = parser.parse_args(argv)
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
