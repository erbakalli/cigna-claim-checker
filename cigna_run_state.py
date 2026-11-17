"""Crash-safe Cigna state using the engine's encrypted SQLite RunStore."""
import hashlib
from dataclasses import asdict
from pathlib import Path
from alayacare_input import PatientSearch
from kantime_engine.api import RowDisposition, RowResult
from kantime_engine.paths import ApplicationPaths
from kantime_engine.run_store import RunStore


LOCAL_ROOT = Path(__file__).resolve().parent / ".local"
SCHEMA = "cigna-alaya-details-output-v1"


def app_paths(root=None):
    return ApplicationPaths("cigna-claims", "engine", base=Path(root) if root is not None else LOCAL_ROOT)


def source_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare_run(source, report, root=None, fresh=False):
    path = Path(source).resolve()
    digest = source_hash(path)
    with RunStore(app_paths=app_paths(root)) as store:
        run = store.find_latest(plugin_id="cigna-claims", variant_id="alaya", source_hash=digest,
            sheet_name=report.sheet_name, schema_hash=SCHEMA, resumable_only=False)
        if run is not None and run.status == "ABANDONED":
            run = None
        if fresh and run is not None:
            store.abandon(run.id)
            run = None
        if run is None:
            run_id = store.new_run_id()
            output = path.parent / f"{path.stem} - Claims Output" / f"{path.stem} - Claims.xlsx"
            run = store.create_run(run_id=run_id, plugin_id="cigna-claims", variant_id="alaya",
                automation_name="Cigna Claim Checker", source_path=str(path), source_hash=digest,
                source_ext=path.suffix, snapshot_path=str(path), output_path=str(output),
                sheet_name=report.sheet_name, header_row=1, first_col=1,
                headers=list(report.patients[0].source), column_map={}, schema_hash=SCHEMA)
            store.insert_rows(run.id, ((index, visit.source_row, str(index), {"visit": asdict(visit)})
                                      for index, visit in enumerate(report.patients)))
            store.mark_prepared(run.id)
        elif store.get_run(run.id).row_count != len(report.patients):
            raise ValueError("Saved run row count does not match the input report")
        saved = list(store.iter_rows(run.id))
        pending = [row.ordinal for row in saved if row.status not in ("RESOLVED", "SKIPPED")]
        records = {row.ordinal + 1: row.result["output"] for row in saved if row.result.get("output")}
        return run.id, min(pending, default=len(saved)), records


class DurableRun:
    def __init__(self, run_id, source, root=None):
        self.store = RunStore(app_paths=app_paths(root))
        self.run_id = run_id
        try:
            run = self.store.get_run(run_id)
            if run.source_hash != source_hash(source) or run.schema_hash != SCHEMA:
                raise ValueError("The input changed. Reload it before starting automation.")
            self.store.recover(run_id)
            self.batch_id, _ = self.store.begin_batch(run_id, run.row_count)
        except BaseException:
            self.store.close()
            raise

    def records(self):
        return {row.ordinal + 1: row.result["output"] for row in self.store.iter_rows(self.run_id)
                if row.result.get("output")}

    def next_visit(self):
        record = self.store.claim_next(self.run_id, self.batch_id)
        return (record, PatientSearch(**record.values["visit"])) if record else (None, None)

    def commit(self, record, output):
        disposition = RowDisposition.RESOLVED if output.get("AutomationStatus") == "Done" else RowDisposition.RETRY_LATER
        self.store.commit_result(self.run_id, record, RowResult(disposition,
            comment=output.get("LastError"), values={"output": output}))

    def finish(self, status):
        if status == "finished" or self.store.outstanding_count(self.run_id) == 0:
            self.store.finish_batch(self.run_id)
        elif status == "stopped":
            self.store.pause(self.run_id)
        else:
            self.store.fail(self.run_id)

    def close(self):
        self.store.close()
