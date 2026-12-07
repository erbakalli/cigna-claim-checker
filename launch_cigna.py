"""Windowed launcher with startup, GUI and worker diagnostics."""
import sys
import threading
from pathlib import Path


def launch(argv=None):
    logger = lock = None
    old_sys_hook, old_thread_hook = sys.excepthook, threading.excepthook
    try:
        from diagnostics import new_logger, log_exception
        from kantime_engine.instance_lock import ApplicationInstanceLock
        logger = new_logger()
        lock = ApplicationInstanceLock("cigna-claims", "cigna")
        lock.acquire()

        def unhandled(kind, value, trace):
            log_exception(logger, "application.unhandled", value.with_traceback(trace), "Unhandled application exception")

        def thread_error(args):
            log_exception(logger, "thread.unhandled", args.exc_value.with_traceback(args.exc_traceback), "Unhandled worker exception")

        sys.excepthook = unhandled
        threading.excepthook = thread_error
        from main import run_application
        run_application(argv, app_logger=logger)
    except BaseException as error:
        if isinstance(error, SystemExit) and error.code in (None, 0):
            return
        try:
            if logger:
                from diagnostics import log_exception
                log_exception(logger, "startup.failed", error, "Application could not start")
            else:
                import traceback
                from runtime_paths import LOCAL_ROOT
                folder = LOCAL_ROOT / "diagnostics" / "Logs"
                folder.mkdir(parents=True, exist_ok=True)
                # Stack frames only: exclude exception text that may contain data.
                frames = "".join(traceback.format_tb(error.__traceback__))
                with (folder / "startup-failure.log").open("a", encoding="utf-8") as output:
                    output.write(type(error).__name__ + "\n" + frames + "\n")
        finally:
            import tkinter as tk
            from tkinter import messagebox
            root = tk.Tk()
            root.withdraw()
            from runtime_paths import LOCAL_ROOT
            messagebox.showerror("Cigna Claim Checker", f"The application could not start ({type(error).__name__}).\nCheck {LOCAL_ROOT / 'diagnostics' / 'Logs'}. If Cigna Claim Checker is already open, use its existing window.", parent=root)
            root.destroy()
    finally:
        sys.excepthook, threading.excepthook = old_sys_hook, old_thread_hook
        if lock:
            lock.release()
        if logger:
            try:
                logger.close()
            except Exception:
                pass


if __name__ == "__main__":
    launch()
