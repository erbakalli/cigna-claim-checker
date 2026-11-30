"""Cigna execution diagnostics backed by Kantime Engine's redacting logger."""
import contextvars
from pathlib import Path
from kantime_engine.api import DiagnosticsPolicy, OutputPolicy
from kantime_engine.execution_log import ExecutionLogger
from kantime_engine.output import OutputLayout


ACTIVE_LOGGER = contextvars.ContextVar("cigna_execution_logger", default=None)
LOCAL_ROOT = Path(__file__).resolve().parent / ".local"


def new_logger(source=None, root=None, variant_id="alaya"):
    if source is not None:
        layout = OutputLayout.for_source(source, variant_id, OutputPolicy(folder_suffix=" - Claims Output"))
    else:
        base = Path(root) if root is not None else LOCAL_ROOT / "diagnostics"
        layout = OutputLayout(base, base / "unused.xlsx", base / "Logs", base / "Diagnostics")
    return ExecutionLogger(layout, application_id="cigna-claims", application_name="Cigna Claim Checker",
        application_version="0.2.0", engine_version="2.0.0", variant_id=variant_id,
        diagnostics=DiagnosticsPolicy(capture_failure_screenshots=False))


def log_exception(logger, event, error, message="Operation failed"):
    # Preserve the complete stack without copying Playwright messages, call logs,
    # portal text or form values into diagnostics. Engine also redacts URLs/IDs.
    safe = RuntimeError(type(error).__name__).with_traceback(error.__traceback__)
    logger.exception(event, safe, message)


def register_visit(logger, visit, index):
    values = dict(visit.source)
    values.update(patient=visit.client_name, first_name=visit.first_name,
                  last_name=visit.last_name, member=visit.member_number)
    logger.bind_row(values, index + 1, record_identifier=visit.source_row)


def register_claim(claim_id, index):
    logger = ACTIVE_LOGGER.get()
    if logger is not None:
        logger.bind_row({"claim_id": claim_id}, index + 1)
