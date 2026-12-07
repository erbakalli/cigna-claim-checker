"""Cigna desktop layout and shared ttk styles."""
import tkinter as tk
from tkinter import ttk


def build_ui(app):
    style = ttk.Style(app)
    style.theme_use("clam")
    for name, background, foreground in (
        ("Action.TButton", app.SURFACE, app.TEXT),
        ("Primary.TButton", app.PRIMARY, "white"),
        ("Utility.TButton", app.SURFACE, app.PRIMARY),
    ):
        style.configure(name, font=("Segoe UI", 10, "bold"),
                        background=background, foreground=foreground,
                        bordercolor=app.BORDER, lightcolor=background,
                        darkcolor=background, padding=(10, 10))
        style.map(name, background=[("disabled", app.PALE), ("active", "#E8EEFF")],
                  foreground=[("disabled", "#8A99AC"), ("active", app.TEXT)])
    style.configure("Utility.TButton", font=("Segoe UI", 9), padding=(8, 4))
    style.configure("Cigna.TSpinbox", fieldbackground=app.SURFACE,
                    background=app.SURFACE, foreground=app.TEXT,
                    arrowcolor=app.TEXT, arrowsize=12,
                    bordercolor=app.BORDER, lightcolor=app.SURFACE,
                    darkcolor=app.SURFACE, relief="flat", borderwidth=1,
                    padding=(10, 8))
    style.map("Cigna.TSpinbox", fieldbackground=[("disabled", app.PALE)],
              background=[("active", "#EDF2FF"), ("!active", app.SURFACE)],
              bordercolor=[("focus", app.PRIMARY), ("!focus", app.BORDER)],
              lightcolor=[("focus", app.SURFACE)], darkcolor=[("focus", app.SURFACE)])
    style.configure("Engine.Horizontal.TProgressbar", troughcolor=app.PALE,
                    background=app.GREEN, lightcolor=app.GREEN, darkcolor=app.GREEN,
                    bordercolor=app.BORDER, thickness=16)

    header = tk.Frame(app, bg=app.PRIMARY, padx=22, pady=15)
    header.pack(fill="x")
    tk.Label(header, text="Cigna Claim Checker", font=("Segoe UI", 24, "bold"),
             bg=app.PRIMARY, fg="white").pack(anchor="w")
    tk.Label(header, text="Check claim status and review one combined Claims report.",
             font=("Segoe UI", 11), bg=app.PRIMARY, fg="white").pack(anchor="w", pady=(3, 0))
    app.portal_settings_button = tk.Button(header, text="⚙", command=app._configure_portal,
        font=("Segoe UI Symbol", 20), bg=app.PRIMARY, fg="white", relief="flat",
        activebackground="#0026CC", activeforeground="white", bd=0, cursor="hand2")
    app.portal_settings_button.place(relx=1, x=-2, y=0, anchor="ne")
    tk.Frame(app, bg=app.GREEN, height=3).pack(fill="x")

    outer = tk.Frame(app, bg=app.BG, padx=22, pady=20)
    outer.pack(fill="both", expand=True)
    outer.columnconfigure(0, weight=1)
    outer.rowconfigure(6, weight=1)
    form = tk.Frame(outer, bg=app.BG)
    form.grid(row=2, column=0, sticky="ew")
    form.columnconfigure(1, weight=1)
    for row, (label, variable) in enumerate((("Collection", app.input_label),
                                            ("Output Folder", app.output_folder_label))):
        app._label(form, label).grid(row=row, column=0, sticky="w", padx=(0, 32), pady=6)
        entry = tk.Entry(form, textvariable=variable, state="readonly",
            readonlybackground=app.SURFACE, fg=app.TEXT, font=("Segoe UI", 10),
            relief="flat", bd=0, highlightthickness=1, highlightbackground=app.BORDER,
            highlightcolor=app.PRIMARY)
        entry.grid(row=row, column=1, sticky="ew", ipady=9, pady=6)
        if row == 0:
            entry.configure(cursor="hand2")
            entry.bind("<Button-1>", lambda event: app._choose_input())
            entry.bind("<Return>", lambda event: app._choose_input())
            ttk.Button(form, text="Browse", command=app._choose_input,
                       style="Action.TButton").grid(row=row, column=2, padx=(8, 0))
        else:
            ttk.Button(form, text="Browse", command=app._choose_output_folder,
                       style="Action.TButton").grid(row=row, column=2, padx=(8, 0))
    tk.Label(form, text="Supported reports: Collection Transformer / AlayaCare / Kantime.",
             bg=app.BG, fg=app.MUTED, font=("Segoe UI", 9)).grid(
                 row=3, column=1, columnspan=2, sticky="w", pady=(2, 8))
    app._label(form, "Claims per batch (blank = all)").grid(
        row=2, column=0, sticky="w", padx=(0, 32), pady=6)
    app.batch_entry = ttk.Spinbox(form, from_=1, to=1000, textvariable=app.batch_size,
                                 font=("Segoe UI", 10), style="Cigna.TSpinbox")
    app.batch_entry.grid(row=2, column=1, columnspan=2, sticky="ew", pady=6)
    settings_row = tk.Frame(outer, bg=app.BG)
    settings_row.grid(row=3, column=0, sticky="ew", pady=(8, 12))
    app.rows_label = app._label(settings_row, "Select a collection to confirm the visits to check.")
    app.rows_label.pack(side="left")

    controls = tk.Frame(outer, bg=app.BG)
    controls.grid(row=5, column=0, sticky="ew")
    app.action_buttons = buttons = tk.Frame(controls, bg=app.BG)
    buttons.pack(fill="x", pady=(0, 16))
    for column, (attribute, label, command) in enumerate((
        ("open_button", "Open Edge", app._open_browser),
        ("start_button", "Start Checking", app._start),
        ("stop_button", "Stop", app._stop),
        ("output_folder_button", "Open Folder", app._open_output_folder),
        ("output_file_button", "Open Report", app._open_output_file),
    )):
        button = ttk.Button(buttons, text=label, command=command, cursor="hand2",
                            style="Primary.TButton" if column == 1 else "Action.TButton")
        setattr(app, attribute, button)
        buttons.columnconfigure(column, weight=1, uniform="actions")
        button.grid(row=0, column=column, sticky="nsew", padx=(0, 8 if column < 4 else 0))
    app.start_button.configure(state="disabled")
    app.stop_button.configure(state="disabled")
    app._update_output_buttons()
    tk.Frame(controls, height=1, bg=app.BORDER).pack(fill="x")
    progress = tk.Frame(controls, bg=app.BG, pady=12)
    progress.pack(fill="x")
    tk.Label(progress, text="Automation Progress", font=("Segoe UI", 10, "bold"),
             bg=app.BG, fg=app.TEXT).pack(anchor="w")
    app.percent_label = tk.Label(progress, text="0%", font=("Segoe UI", 10, "bold"),
                                bg=app.BG, fg=app.TEXT)
    app.percent_label.place(relx=1, y=0, anchor="ne")
    app.progress = ttk.Progressbar(progress, maximum=100, style="Engine.Horizontal.TProgressbar")
    app.progress.pack(fill="x", pady=(10, 7))
    for variable in (app.progress_status, app.activity_status):
        tk.Label(progress, textvariable=variable, bg=app.BG, fg=app.MUTED,
                 font=("Segoe UI", 9), anchor="w", justify="left", wraplength=830).pack(fill="x", pady=(3, 0))
    tk.Label(progress, text="Open Edge for manual sign-in, then select Start Checking.",
             bg=app.BG, fg=app.MUTED, font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=(8, 0))

    app.details_panel = lower = tk.Frame(outer, bg=app.BG)
    lower.grid(row=6, column=0, sticky="nsew")
    lower.columnconfigure(0, weight=1)
    lower.rowconfigure(4, weight=1)
    heading = tk.Frame(lower, bg=app.BG)
    heading.grid(row=3, column=0, sticky="ew", pady=(14, 8))
    tk.Label(heading, text="Activity Log", font=("Segoe UI", 10, "bold"),
             bg=app.BG, fg=app.TEXT).pack(side="left")
    ttk.Button(heading, text="Copy Logs", command=app._copy_activity_log,
               style="Utility.TButton").pack(side="right")
    log_frame = tk.Frame(lower, bg=app.BG, highlightthickness=1, highlightbackground=app.BORDER)
    log_frame.grid(row=4, column=0, sticky="nsew")
    app.activity_log = tk.Text(log_frame, state="disabled", wrap="word", height=6,
        font=("Segoe UI", 9), bg=app.SURFACE, fg=app.TEXT, bd=0, padx=10, pady=8,
        selectbackground=app.PRIMARY, selectforeground="white")
    scrollbar = ttk.Scrollbar(log_frame, command=app.activity_log.yview)
    scrollbar.pack(side="right", fill="y")
    app.activity_log.configure(yscrollcommand=scrollbar.set)
    app.activity_log.pack(fill="both", expand=True)
    app._last_activity = None
    for variable in (app.progress_status, app.current_claim_var):
        variable.trace_add("write", app._append_activity)
    tk.Label(outer, text="Original collection files are preserved.", bg=app.BG,
             fg=app.MUTED, font=("Segoe UI", 9)).grid(row=7, column=0, sticky="e", pady=(10, 0))
