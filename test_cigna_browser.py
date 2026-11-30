"""Real Edge integration against intercepted, synthetic portal pages only."""
import queue
import re
from dataclasses import replace
from decimal import Decimal
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import urlsplit
from openpyxl import Workbook, load_workbook
from playwright.sync_api import sync_playwright
from alayacare_input import read_alayacare
from cigna_run_state import prepare_run
from cigna_search import run_patient_searches, submit_patient_search, SearchStepError
from claim_details import ClaimDataError, SEARCH_URL, collect_candidates, process_visit, extract_remark_codes
from portal_loading import PortalAuthError, PortalLoadError, perform_search_action
from kantime_engine.cancellation import CancellationToken, CancellationRequested
import test_claim_details as fixtures


SEARCH_HTML = '''<!doctype html><main>
<label><input type="radio" name="searchMode" id="idDOB" onchange="dobMode(true)">Date of birth/Cigna patient ID</label>
<label><input type="radio" name="searchMode">Name/Date of birth</label>
<label><input type="radio" name="searchMode" id="idName" onchange="dobMode(false)">Name/Cigna patient ID</label>
<input id="firstName"><input id="lastName"><input id="memberId">
<label id="dobLabel" hidden>Date of birth<input id="dob" type="date"></label>
<button onclick="search()">Search</button>
<button onclick="document.querySelector('#filters').hidden=false">Claim details</button>
<div id="filters" hidden>
 <label><input type="radio" id="service">of Service</label>
 <select><option>Recent dates</option><option>Custom date range</option></select>
 <input type="date" id="dateFilterFrom"><input type="date" id="dateFilterTo">
 <button onclick="applyDates()">Apply</button>
 <button onclick="document.querySelector('#filters').hidden=true">Cancel</button>
</div><div id="results"></div>
<script>
function dobMode(enabled){
 document.querySelector('#dobLabel').hidden=!enabled;
 for (const id of ['firstName','lastName']) {
  document.querySelector('#'+id).value='';
  document.querySelector('#'+id).hidden=enabled;
 }
}
let pageNumber=1;
const columns=['Claim number','Patient','Dates of service','Amount billed',
 'Provider-assigned account number','Date of birth','Claim status'];
async function fetchClaims(){await fetch('/claims/medical/v2/search');}
async function search(){await fetchClaims();render(1);}
async function applyDates(){await fetchClaims();render(1);document.querySelector('#filters').hidden=true;}
async function navigate(n){await fetchClaims();render(n);}
function render(n){
 pageNumber=n;
 if(document.querySelector('#dateFilterFrom').value && !['2026-02-19','02/19/2026'].includes(document.querySelector('#dateFilterFrom').value)){
  document.querySelector('#results').innerHTML='<p>There are no results for the parameters chosen</p>';return;
 }
 const claim=n===1?'000456':'000457';
 let row='<tr><td><a href="/app/claim/detail/'+claim+'">'+claim+'</a></td>'+
 '<td>Person, Test U000001 01</td><td>02/19/2026-02/19/2026</td>'+
 '<td>$300.00</td><td>00123</td><td>01/01/1970</td><td>PROCESSED</td></tr>';
 document.querySelector('#results').innerHTML='<table><thead><tr>'+columns.map(c=>'<th>'+c+'</th>').join('')+
 '</tr></thead><tbody>'+row+'</tbody></table><p>Page '+n+' of 2</p>'+
 '<button '+(n===1?'disabled':'')+' onclick="navigate(1)">First page</button>'+
 '<button '+(n===2?'disabled':'')+' onclick="navigate(2)">Next page</button>';
}
</script></main>'''


def detail_html(claim_id):
    fields = {'Claim/Reference Number': claim_id, 'Patient Name': 'Test Person View Coverage',
              'Provider Generated Patient Account Number': '00123', 'Member Number': 'U00000101',
              'Dates of Service': '02/19/2026-02/19/2026', 'Claim Status': 'PROCESSED',
              'Claim amount paid': '$250.00', 'Total provider payment': '$9,999.00',
              'Date Received': '02/21/2026', 'Date Processed': '02/25/2026'}
    rows = ''.join(f'<tr><th scope="row">{label}:</th><td>{value}</td></tr>' for label, value in fields.items())
    return f'''<!doctype html><main><h1>Claim {claim_id}</h1><table>{rows}</table>
    <table><tr><th>Payment issued</th><th>Remittance tracking number</th></tr>
    <tr><td>02/25/2026</td><td>0000789</td></tr></table>
    <table><tr><th>Procedure code</th><th>Amount charged</th></tr>
    <tr><td>S0001</td><td>$100.00</td></tr><tr><td>S0002</td><td>$200.00</td></tr>
    <tr><td>Totals</td><td>$300.00</td></tr></table>
    <h2>Explanation of Remark Codes</h2><p>No remark codes available.</p>
    <p>This information reflects our data when the claim was processed.</p></main>'''


class CignaBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(channel='msedge', headless=True)
        except BaseException:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()

    def setUp(self):
        self.context = self.browser.new_context(service_workers='block')
        self.addCleanup(self.context.close)
        self.search_html = SEARCH_HTML
        self.detail_transform = lambda html: html
        self.api_status = 200
        self.external_requests = []
        test = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith('/app/claim/search'):
                    body = test.search_html
                elif self.path.startswith('/app/claim/detail/'):
                    body = test.detail_transform(detail_html(self.path.rsplit('/', 1)[1]))
                else:
                    body = ''
                payload = body.encode('utf-8')
                self.send_response(test.api_status if self.path.startswith('/claims/medical/') else 200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # Browser cancellation can close an in-flight fixture request.
            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server_thread = Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        def close_server():
            self.server.shutdown()
            self.server.server_close()
            self.server_thread.join(timeout=2)
        self.addCleanup(close_server)
        self.search_url = f'http://127.0.0.1:{self.server.server_port}/app/claim/search'
        # Exercise the production DOM workflow on localhost. Separate tests
        # enforce the production HTTPS/origin boundary without transmitting data.
        for mocked in (patch('claim_details.SEARCH_URL', self.search_url),
                       patch('cigna_search.is_search_page', lambda p: p.url == self.search_url),
                       patch('portal_loading.is_claim_request', lambda req: '/claims/medical/' in req.url),
                       patch('portal_loading.is_search_request', lambda req: '/claims/medical/' in req.url),
                       patch('claim_details.urlsplit', lambda url: urlsplit(url)._replace(
                           scheme='https', netloc='cignaforhcp.cigna.com'))):
            mocked.start()
            self.addCleanup(mocked.stop)
        self.page = self.context.new_page()
        self.page.goto(self.search_url)
        fixture = fixtures.ClaimDetailsTests()
        fixture.setUp()
        self.visit = fixture.visit
        self.cancel = CancellationToken()

    def search(self):
        submit_patient_search(self.page, self.visit.first_name, self.visit.last_name,
                              self.visit.member_number, self.cancel,
                              self.visit.service_date_from, self.visit.service_date_to)

    def test_real_browser_search_pagination_details_and_export(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / 'synthetic.xlsx'
            book = Workbook()
            book.active.append(['Claim #', 'Client Name', 'Member Number', 'Service Date From', 'Service Date To', 'Billed'])
            book.active.append(['00123 - 0', 'Test Person', 'U00000101', date(2026, 2, 19), date(2026, 2, 19), 300])
            book.active.append(['00124 - 0', 'Test Person', 'U00000101', date(2026, 2, 20), date(2026, 2, 20), 300])
            book.save(source)
            book.close()
            before = source.read_bytes()
            report = read_alayacare(source)
            run_id, start, _ = prepare_run(source, report, root)
            class Session:
                def attach(inner, matcher):
                    assert matcher(self.page)
                    return self.page
                def detach(inner):
                    pass
            events = queue.Queue()
            with patch('cigna_search.submit_patient_search', wraps=submit_patient_search) as submit, \
                 patch('claim_details.collect_candidates', wraps=collect_candidates) as collect:
                run_patient_searches(Session(), report.patients, start, self.cancel, events,
                                     pause_seconds=0, input_path=source, run_id=run_id, state_root=root)
            self.assertEqual(submit.call_count, 2)
            self.assertEqual(collect.call_count, 2)
            self.assertEqual([call.args[5:7] for call in submit.call_args_list],
                             [(date(2026, 2, day), date(2026, 2, day)) for day in (19, 20)])
            self.assertEqual(list(events.queue)[-1], ('finished', None, None))
            _, next_index, rows = prepare_run(source, report, root)
            self.assertEqual(next_index, 2)
            self.assertEqual(rows[1]['Claim ID / TRN'], '1. 000456\n2. 000457')
            self.assertEqual(rows[1]['Paid amount'], '1. $250.00\n2. $250.00')
            self.assertEqual(rows[2]['Claim status'], 'Not Found')
            output = [payload for event, _, payload in events.queue if event == 'output'][-1]
            book = load_workbook(output)
            try:
                self.assertEqual(book['Claims'].max_row, 3)
                self.assertEqual(book['Claims'].max_column, 34)
            finally:
                book.close()
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(len(self.context.pages), 1, 'Temporary details tabs must close')
            self.assertEqual(self.external_requests, [])

    def test_kantime_dob_mbi_import_search_dos_output_and_recovery(self):
        from kantime_input import read_kantime
        self.search_html = SEARCH_HTML.replace('U000001 01', '1AB2CD3EF45')
        self.detail_transform = lambda html: html.replace('U00000101', '1AB2CD3EF45')
        self.page.goto(self.search_url)
        # Stale name fields must not narrow the DOB/MBI search.
        self.page.locator('#firstName').fill('Previous')
        self.page.locator('#lastName').fill('Patient')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'kantime.xlsx'
            book = Workbook()
            book.active.append(['First Name', 'Last Name', 'DOB', 'Insurance ID', 'Invoice No',
                                'Statement Period Start Date', 'Statement Period End Date', 'Invoice Amount'])
            for day in (19, 20):
                book.active.append(['Test', 'Person', date(1970, 1, 1), '1AB2CD3EF45', '00123',
                                    date(2026, 2, day), date(2026, 2, day), 300])
            book.save(source)
            book.close()
            before = source.read_bytes()
            report = read_kantime(source)
            run_id, start, _ = prepare_run(source, report, directory)
            class Session:
                def attach(inner, matcher):
                    return self.page
                def detach(inner):
                    pass
            events = queue.Queue()
            with patch('cigna_search.submit_patient_search', wraps=submit_patient_search) as submit, \
                 patch('claim_details.collect_candidates', wraps=collect_candidates) as collect:
                run_patient_searches(Session(), report.patients, start, self.cancel, events, 0,
                                     source, run_id=run_id, state_root=directory)
            self.assertEqual(submit.call_count, 2)
            self.assertEqual(collect.call_count, 2)
            self.assertEqual(list(events.queue)[-1], ('finished', None, None))
            self.assertEqual(self.page.locator('#firstName').input_value(), '')
            self.assertEqual(self.page.locator('#lastName').input_value(), '')
            self.assertEqual(self.page.locator('#memberId').input_value(), '1AB2CD3EF45')
            self.assertEqual(self.page.locator('#dob').input_value(), '1970-01-01')
            self.assertTrue(self.page.get_by_role('radio', name='Date of birth/Cigna patient ID', exact=True).is_checked())
            resumed_id, next_index, rows = prepare_run(source, report, directory)
            self.assertEqual((resumed_id, next_index), (run_id, 2))
            self.assertEqual(rows[1]['Claim ID / TRN'], '1. 000456\n2. 000457')
            self.assertEqual(rows[2]['Claim status'], 'Not Found')
            output = [payload for event, _, payload in events.queue if event == 'output'][-1]
            book = load_workbook(output)
            self.assertEqual((book['Claims'].max_row, book['Claims'].max_column), (3, 34))
            book.close()
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(self.external_requests, [])
        self.search()
        self.assertTrue(self.page.locator('#idName').is_checked())
        self.assertFalse(self.page.locator('#dob').is_visible())

    def test_dob_input_missing_stops_before_search(self):
        self.search_html = SEARCH_HTML.replace('<input id="dob" type="date">', '')
        self.page.goto(self.search_url)
        with self.assertRaisesRegex(SearchStepError, 'DOB'):
            submit_patient_search(self.page, '', '', '1AB2CD3EF45', self.cancel, dob=date(1970, 1, 1))
        self.assertEqual(self.page.locator('#results').inner_text(), '')

    def test_missing_result_column_is_error_not_not_found(self):
        self.search_html = SEARCH_HTML.replace("'Patient',", "'Unexpected',")
        self.page.goto(self.search_url)
        self.search()
        with self.assertRaisesRegex(ClaimDataError, 'columns'):
            collect_candidates(self.page, self.cancel)

    def test_bad_dates_in_result_are_error_not_not_found(self):
        self.search_html = SEARCH_HTML.replace('02/19/2026-02/19/2026', 'bad date')
        self.page.goto(self.search_url)
        self.search()
        with self.assertRaises(ClaimDataError):
            collect_candidates(self.page, self.cancel)

    def test_pagination_that_repeats_rows_is_rejected(self):
        self.search_html = SEARCH_HTML.replace("const claim=n===1?'000456':'000457';", "const claim='000456';")
        self.page.goto(self.search_url)
        self.search()
        with self.assertRaisesRegex(ClaimDataError, 'Pagination'):
            collect_candidates(self.page, self.cancel)

    def test_empty_table_without_explicit_no_results_is_an_error(self):
        self.search_html = SEARCH_HTML.replace("+row+'</tbody>", "+''+'</tbody>")
        self.page.goto(self.search_url)
        self.search()
        with self.assertRaisesRegex(ClaimDataError, 'empty'):
            collect_candidates(self.page, self.cancel)

    def test_detail_failure_closes_temporary_tab_without_done(self):
        self.detail_transform = lambda html: html.replace('$250.00', 'not loaded')
        self.search()
        with self.assertRaises(ClaimDataError):
            process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(len(self.context.pages), 1)

    def test_detail_without_numbered_heading_uses_verified_identity_field(self):
        self.detail_transform = lambda html: re.sub(
            r'<h1>.*?</h1>', '<h1>Claim details</h1>', html)
        self.search()
        row = process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(row['AutomationStatus'], 'Done')
        self.assertIn('000456', row['Claim ID / TRN'])
        self.assertIn('000457', row['Claim ID / TRN'])
        self.assertEqual(len(self.context.pages), 1)

    def test_missing_payment_reference_saves_review_note_and_continues_next_row(self):
        self.detail_transform = lambda html: html.replace('<td>0000789</td>', '<td>--</td>')
        page = self.page
        class Session:
            def attach(inner, matcher):
                return page
            def detach(inner):
                pass
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'synthetic.xlsx'
            source.write_bytes(b'synthetic input identity')
            events = queue.Queue()
            run_patient_searches(Session(), [self.visit, self.visit], 0, self.cancel,
                                 events, 0, input_path=source)
            self.assertEqual(list(events.queue)[-1], ('finished', None, None))
            records = [payload for event, _, payload in events.queue if event == 'record']
            self.assertEqual([row['Sr #'] for row in records], [1, 2])
            for row in records:
                self.assertEqual(row['AutomationStatus'], 'Done')
                self.assertIn('MANUAL REVIEW REQUIRED', row['Note(s)/ Follow Up'])
                self.assertIsNone(row.get('Payment/Check Number'))
            output = [payload for event, _, payload in events.queue if event == 'output'][-1]
            book = load_workbook(output)
            try:
                sheet = book['Claims']
                headers = {cell.value: cell.column for cell in sheet[1]}
                self.assertEqual(sheet.max_row, 3)
                for number in (2, 3):
                    self.assertIn('MANUAL REVIEW REQUIRED', sheet.cell(number, headers['Note(s)/ Follow Up']).value)
            finally:
                book.close()
        self.assertEqual(len(self.context.pages), 1)

    def test_generic_heading_does_not_allow_wrong_detail_claim(self):
        self.detail_transform = lambda html: re.sub(
            r'<h1>.*?</h1>', '<h1>Claim details</h1>', html).replace(
            '<td>000456</td>', '<td>999999</td>')
        self.search()
        with self.assertRaisesRegex(ClaimDataError, 'claim number'):
            process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(len(self.context.pages), 1)

    def test_wrong_claim_goes_to_manual_review_and_next_row_reads_verified_claims(self):
        wrong_once = [False]
        def details(html):
            if not wrong_once[0] and '<td>000456</td>' in html:
                wrong_once[0] = True
                return html.replace('<td>000456</td>', '<td>999999</td>')
            return html
        self.detail_transform = details
        page = self.page
        class Session:
            def attach(inner, matcher):
                return page
            def detach(inner):
                pass
        events = queue.Queue()
        run_patient_searches(Session(), [self.visit, self.visit], 0, self.cancel, events, 0)
        self.assertEqual(list(events.queue)[-1], ('finished', None, None))
        rows = [payload for event, _, payload in events.queue if event == 'record']
        self.assertEqual(rows[0]['AutomationStatus'], 'Manual review')
        self.assertIn('claim number does not match', rows[0]['Note(s)/ Follow Up'])
        self.assertIsNone(rows[0].get('Claim ID / TRN'))
        self.assertEqual(rows[1]['AutomationStatus'], 'Done')
        self.assertIn('000456', rows[1]['Claim ID / TRN'])
        self.assertNotIn('999999', str(rows))
        self.assertEqual(len(self.context.pages), 1)

    def test_all_remark_codes_are_exported_for_each_processed_claim(self):
        remarks = '''<div><p><strong>PGR</strong></p>
            <p>CIGNA NETWORK DISCOUNT APPLIED. MEMBER NOT LIABLE.</p></div>
            <div><p><strong>MQH</strong></p>
            <p>HEALTH CARE FACILITY YY: THIS SERVICE IS NOT REIMBURSABLE PER YOUR CONTRACT.</p></div>'''
        self.detail_transform = lambda html: html.replace(
            '<p>No remark codes available.</p>', remarks)
        self.search()
        row = process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(row['AutomationStatus'], 'Done')
        expected = ('PGR\nCIGNA NETWORK DISCOUNT APPLIED. MEMBER NOT LIABLE.\n'
                    'MQH\nHEALTH CARE FACILITY YY: THIS SERVICE IS NOT REIMBURSABLE PER YOUR CONTRACT.')
        self.assertEqual(row['Denial Reason'], f'1. {expected}\n2. {expected}')
        self.assertEqual(row['Current Reason for Non - Payment'], row['Denial Reason'])
        self.assertNotIn('This information', row['Denial Reason'])
        with tempfile.TemporaryDirectory() as root:
            from output_writer import write_claims_workbook, CLAIM_OUTPUT_COLUMNS
            output = write_claims_workbook(Path(root) / 'input.xlsx', rows=[row])
            book = load_workbook(output)
            try:
                for column in ('Denial Reason', 'Current Reason for Non - Payment'):
                    self.assertEqual(book['Claims'].cell(2, CLAIM_OUTPUT_COLUMNS.index(column) + 1).value,
                                     row['Denial Reason'])
            finally:
                book.close()

    def test_alaya_different_input_amount_exports_processed_and_denied_claims(self):
        self.search_html = SEARCH_HTML.replace('$300.00', '$2,800.00').replace('00123', '71799')
        def details(html):
            if '<h1>Claim 000457</h1>' in html:
                html = html.replace('PROCESSED', 'DENIED')
            return (html.replace('00123', '71799').replace('$300.00', '$2,800.00')
                    .replace('$100.00', '$1,400.00').replace('$200.00', '$1,400.00'))
        self.detail_transform = details
        self.page.goto(self.search_url)
        visit = replace(self.visit, source={'claim #': '71799 - 0', 'billed': Decimal('1560')})
        self.search()
        row = process_visit(self.page, visit, 0, self.cancel)
        self.assertEqual(row['AutomationStatus'], 'Done')
        self.assertEqual(row['Claim ID / TRN'], '1. 000456\n2. 000457')
        self.assertEqual(row['Claim status'], '1. PROCESSED\n2. DENIED')
        self.assertEqual(row['Amount'], Decimal('1560'))
        self.assertEqual(row['Billed Amount'], '1. $2,800.00\n2. $2,800.00')
        self.assertIn('input $1,560.00; Cigna $2,800.00', row['Note(s)/ Follow Up'])
        with tempfile.TemporaryDirectory() as root:
            from output_writer import write_claims_workbook, CLAIM_OUTPUT_COLUMNS
            output = write_claims_workbook(Path(root) / 'input.xlsx', rows=[row])
            book = load_workbook(output)
            try:
                self.assertEqual(book['Claims'].cell(2, CLAIM_OUTPUT_COLUMNS.index('Amount') + 1).value, 1560)
                self.assertEqual(book['Claims'].cell(2, CLAIM_OUTPUT_COLUMNS.index('Claim status') + 1).value,
                                 '1. PROCESSED\n2. DENIED')
            finally:
                book.close()

    def test_payment_references_from_remittances_reach_columns_ad_ae(self):
        def details(html):
            html = html.replace(
                '<tr><td>02/25/2026</td><td>0000789</td></tr>',
                '<tr><td>02/25/2026</td><td>--</td><td>02/28/2026</td></tr>'
                '<tr><td>03/01/2026</td><td>--</td><td>03/04/2026</td></tr>')
            html = html.replace('<th>Remittance tracking number</th></tr>',
                                '<th>Remittance tracking number</th><th>Payment Cleared</th></tr>')
            return html.replace('</main>', '''<h2>Remittance Reports</h2>
                <table><tr><th>Remittance Tracking Number</th><th>Payment Date</th><th>Deposit Amount</th></tr>
                <tr><td>0000002</td><td>03/04/2026</td><td>$9,999.00</td></tr>
                <tr><td>0000001</td><td>02/28/2026</td><td>$8,888.00</td></tr></table></main>''')
        self.detail_transform = details
        self.search()
        row = process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(row['Payment/Check Number'], '1. 1. 0000001\n   2. 0000002\n2. 1. 0000001\n   2. 0000002')
        self.assertEqual(row['Payment/Check Date'], '1. 1. 02/25/2026\n   2. 03/01/2026\n2. 1. 02/25/2026\n   2. 03/01/2026')
        self.assertEqual(row['Paid amount'], '1. $250.00\n2. $250.00')
        with tempfile.TemporaryDirectory() as root:
            from output_writer import write_claims_workbook
            output = write_claims_workbook(Path(root) / 'input.xlsx', rows=[row])
            book = load_workbook(output)
            try:
                self.assertEqual(book['Claims']['AD1'].value, 'Payment/Check Number')
                self.assertEqual(book['Claims']['AE1'].value, 'Payment/Check Date')
                self.assertEqual(book['Claims']['AD2'].value, row['Payment/Check Number'])
                self.assertEqual(book['Claims']['AE2'].value, row['Payment/Check Date'])
            finally:
                book.close()

    def test_empty_remark_section_is_retryable_instead_of_done(self):
        self.detail_transform = lambda html: html.replace('<p>No remark codes available.</p>', '')
        self.search()
        with self.assertRaisesRegex(PortalLoadError, 'remark code') as caught:
            process_visit(self.page, self.visit, 0, self.cancel)
        self.assertTrue(caught.exception.retryable)
        self.assertEqual(len(self.context.pages), 1)

    def test_paid_claim_without_remark_section_uses_confirmed_empty_procedure_codes(self):
        def details(html):
            html = html.replace('<th>Amount charged</th></tr>', '<th>Amount charged</th><th>Remark Codes</th></tr>')
            for amount in ('$100.00', '$200.00', '$300.00'):
                html = html.replace(f'<td>{amount}</td></tr>', f'<td>{amount}</td><td>--</td></tr>')
            return html.replace('<h2>Explanation of Remark Codes</h2><p>No remark codes available.</p>', '')
        self.detail_transform = details
        self.search()
        row = process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(row['AutomationStatus'], 'Done')
        self.assertIsNone(row.get('Denial Reason'))
        self.assertEqual(row['Paid amount'], '1. $250.00\n2. $250.00')

    def test_paid_claim_omitting_both_remark_column_and_section_does_not_wait(self):
        self.detail_transform = lambda html: html.replace(
            '<h2>Explanation of Remark Codes</h2><p>No remark codes available.</p>', '')
        self.search()
        row = process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(row['AutomationStatus'], 'Done')
        self.assertIsNone(row.get('Denial Reason'))
        self.assertEqual(row['Payment/Check Number'], '1. 0000789\n2. 0000789')

    def test_bulk_table_read_preserves_empty_cells_and_colspans(self):
        from claim_details import table_records
        self.page.set_content('''<table><tr><th>Code</th><th>Value</th><th>Other</th></tr>
            <tr><td>PS1</td><td></td><td>0001</td></tr>
            <tr><td colspan="2">Totals</td><td>$100.00</td></tr></table>''')
        self.assertEqual(table_records(self.page.get_by_role('table')), [
            {'code': 'PS1', 'value': '', 'other': '0001'},
            {'code': 'Totals', 'value': '', 'other': '$100.00'},
        ])

    def test_remark_extraction_stops_at_next_section_and_ignores_hidden_text(self):
        self.page.set_content('''<main><h2>Explanation of Remark Codes</h2>
            <h3>PGR</h3><p>Network discount applied.</p>
            <p hidden>PRIVATE HIDDEN TEXT</p>
            <h2>Other information</h2><p>Unrelated text</p></main>''')
        self.assertEqual(extract_remark_codes(self.page.get_by_role('main')),
                         'PGR\nNetwork discount applied.')

    def test_alphanumeric_remark_codes_keep_full_explanations(self):
        self.page.set_content('''<main><p>Explanation of Remark Codes</p>
            <p><b>PS1</b></p><p>CIGNA NETWORK DISCOUNT APPLIED. MEMBER NOT LIABLE.</p>
            <p><b>IL1</b></p><p>OUT OF POCKET EXPENSE MAXIMUM SHOWN IN YOUR PLAN'S MEDICAL CARE
            BENEFITS SCHEDULE HAS BEEN PAID. LEVEL OF BENEFIT PAYMENTS INCREASED TO 100%</p>
            <p>This information reflects our data when the claim was processed.
            It may not reflect the final patient coinsurance due to other pending claims processing activities.</p>
            <h2>Remittance Reports</h2><p>Unrelated remittance data</p></main>''')
        self.assertEqual(extract_remark_codes(self.page.get_by_role('main')),
            "PS1\nCIGNA NETWORK DISCOUNT APPLIED. MEMBER NOT LIABLE.\n"
            "IL1\nOUT OF POCKET EXPENSE MAXIMUM SHOWN IN YOUR PLAN'S MEDICAL CARE "
            "BENEFITS SCHEDULE HAS BEEN PAID. LEVEL OF BENEFIT PAYMENTS INCREASED TO 100%")

    def test_cancel_prevents_any_search_submission(self):
        self.cancel.cancel()
        with self.assertRaises(CancellationRequested):
            self.search()
        self.assertEqual(self.page.locator('#memberId').input_value(), '')

    def test_text_date_inputs_use_us_format(self):
        self.search_html = SEARCH_HTML.replace('type="date"', 'type="text"')
        self.page.goto(self.search_url)
        self.search()
        self.assertEqual(self.page.locator('#dateFilterFrom').input_value(), '02/19/2026')
        self.assertEqual(len(collect_candidates(self.page, self.cancel)), 2)

    def test_unrelated_network_activity_does_not_block_claim_readiness(self):
        original = self.page.wait_for_load_state
        def loading(state, **kwargs):
            if state == 'networkidle':
                raise AssertionError('Claim readiness must not wait for analytics network idle')
            return original(state, **kwargs)
        with patch.object(self.page, 'wait_for_load_state', side_effect=loading):
            self.search()
            self.assertEqual(len(collect_candidates(self.page, self.cancel)), 2)

    def test_delayed_new_search_cannot_reuse_previous_no_results(self):
        self.search_html = SEARCH_HTML.replace('async function fetchClaims(){',
            'async function fetchClaims(){await new Promise(resolve=>setTimeout(resolve,800));')
        self.search_html = self.search_html.replace('<div id="results"></div>',
            '<div id="results">There are no results for the parameters chosen</div>')
        self.page.goto(self.search_url)
        submit_patient_search(self.page, 'Test', 'Person', 'U00000101', self.cancel)
        self.assertEqual(len(collect_candidates(self.page, self.cancel)), 2)

    def test_failed_search_response_cannot_become_a_not_found_result(self):
        self.api_status = 503
        with self.assertRaises(SearchStepError) as caught:
            self.search()
        self.assertTrue(caught.exception.retryable)

    def test_401_search_response_preserves_sign_in_required_error(self):
        self.api_status = 401
        with self.assertRaises(PortalAuthError):
            self.search()

    def test_portal_pagination_labels_without_page_prefix_are_supported(self):
        self.search_html = (SEARCH_HTML.replace('First page', 'First Page').replace('Next page', 'Next Page')
                            .replace('<p>Page ', '<p>'))
        self.page.goto(self.search_url)
        self.search()
        row = process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(row['Claim ID / TRN'], '1. 000456\n2. 000457')

    def test_multiple_claims_on_same_page_do_not_repeat_pagination(self):
        self.search_html = SEARCH_HTML.replace(
            "document.querySelector('#results').innerHTML='<table>",
            "if(n===2) row+=row.replace(/000457/g,'000458'); document.querySelector('#results').innerHTML='<table>")
        self.page.goto(self.search_url)
        self.search()
        progress = []
        with patch('claim_details.perform_search_action', wraps=perform_search_action) as navigate:
            row = process_visit(self.page, self.visit, 0, self.cancel, progress=progress.append)
        self.assertEqual(row['Claim ID / TRN'], '1. 000456\n2. 000457\n3. 000458')
        self.assertEqual(navigate.call_count, 3)
        self.assertTrue(any('Reading claim 3/3' in message for message in progress))

    def test_seven_claims_load_in_three_three_one_tab_batches(self):
        from claim_details import candidate_from_record, extract_details
        self.search_html = SEARCH_HTML.replace(
            "document.querySelector('#results').innerHTML='<table>",
            "row += ['000457','000458','000459','000460','000461','000462'].map(id => row.replaceAll(claim,id)).join(''); "
            "document.querySelector('#results').innerHTML='<table>")
        self.page.goto(self.search_url)
        self.search()
        candidates = [candidate_from_record({
            'claim number': f'{number:06d}', 'patient': 'Person, Test U000001 01',
            'dates of service': '02/19/2026-02/19/2026', 'amount billed': '$300.00',
            'provider-assigned account number': '00123', 'claim status': 'PROCESSED',
        }, self.search_url.replace('/search', f'/detail/{number:06d}')) for number in range(456, 463)]
        live_at_read = []
        def read(*args):
            live_at_read.append(len(self.context.pages) - 1)
            return extract_details(*args)
        with patch('claim_details.collect_candidates', return_value=candidates), \
             patch('claim_details.extract_details', side_effect=read):
            row = process_visit(self.page, self.visit, 0, self.cancel)
        self.assertEqual(live_at_read, [3, 3, 3, 3, 3, 3, 1])
        self.assertEqual(row['Claim ID / TRN'], '\n'.join(f'{i}. {number:06d}' for i, number in enumerate(range(456, 463), 1)))
        self.assertEqual(len(self.context.pages), 1)
