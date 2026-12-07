"""Offline release check: GUI, Excel, DPAPI, SQLite and packaged Edge driver."""
import json
import tempfile
from pathlib import Path


def run_check(destination):
    checks = {}
    try:
        from main import ClaimCheckerApp
        app = ClaimCheckerApp()
        try:
            app.withdraw()
            app.update()
            checks['desktop'] = 'ok'
        finally:
            app.destroy()

        from runtime_paths import LOCAL_ROOT
        LOCAL_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='release-check-', dir=LOCAL_ROOT) as folder:
            folder = Path(folder)
            from output_writer import write_claims_workbook
            from openpyxl import load_workbook
            workbook = write_claims_workbook(folder / 'synthetic.xlsx', rows=[{'PatientName': 'Synthetic Test'}])
            book = load_workbook(workbook)
            try:
                assert book.active.max_row == 2
                checks['excel'] = 'ok'
            finally:
                book.close()

            from kantime_engine.secure_data import protect, unprotect
            sample = {'member': 'SYNTHETIC-00001'}
            assert unprotect(protect(sample)) == sample
            checks['encryption'] = 'ok'

            from kantime_engine.run_store import RunStore
            with RunStore(folder / 'test.sqlite3') as store:
                assert store.connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            checks['database'] = 'ok'

            from playwright.sync_api import sync_playwright
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel='msedge', headless=True)
                try:
                    page = browser.new_page()
                    page.set_content('<h1>Synthetic release check</h1>')
                    assert page.locator('h1').inner_text() == 'Synthetic release check'
                    checks['edge'] = 'ok'
                finally:
                    browser.close()
        checks['status'] = 'passed'
    except Exception as error:
        checks['status'] = 'failed'
        checks['error_type'] = type(error).__name__
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(checks, indent=2), encoding='utf-8')
    return 0 if checks['status'] == 'passed' else 1
