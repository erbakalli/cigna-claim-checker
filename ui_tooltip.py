"""Short hover descriptions positioned above Tk and ttk controls."""
import tkinter as tk


class ToolTip:
    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.pending = None
        self.window = None
        widget.bind("<Enter>", self._schedule, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<FocusOut>", "<Unmap>", "<Destroy>"):
            widget.bind(event, self._hide, add="+")

    def _schedule(self, event=None):
        self._hide()
        self.pending = self.widget.after(350, self._show)

    def _show(self):
        self.pending = None
        if not self.widget.winfo_viewable():
            return
        self.window = window = tk.Toplevel(self.widget)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        tk.Label(window, text=self.text, bg="#1F2937", fg="white",
                 font=("Segoe UI", 9), padx=10, pady=6,
                 wraplength=280, justify="left").pack()
        window.update_idletasks()
        width, height = window.winfo_reqwidth(), window.winfo_reqheight()
        x = self.widget.winfo_rootx() + (self.widget.winfo_width() - width) // 2
        x = max(0, min(x, self.widget.winfo_screenwidth() - width))
        y = max(0, self.widget.winfo_rooty() - height - 8)
        window.geometry(f"+{x}+{y}")
        window.deiconify()

    def _hide(self, event=None):
        if self.pending is not None:
            self.widget.after_cancel(self.pending)
            self.pending = None
        if self.window is not None:
            self.window.destroy()
            self.window = None
