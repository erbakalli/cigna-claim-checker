import unittest
from unittest.mock import MagicMock, patch
from cigna_search import submit_patient_search, apply_service_dates, SearchStepError
from datetime import date
from kantime_engine.cancellation import CancellationRequested, CancellationToken


class CignaSearchTests(unittest.TestCase):
    def setUp(self):
        # Mock the network boundary here; real responses and delayed searches
        # are exercised in test_cigna_browser against a local HTTP server.
        boundary = patch('cigna_search.perform_search_action', side_effect=lambda page, action: action())
        boundary.start()
        self.addCleanup(boundary.stop)

    def date_page(self):
        page = MagicMock()
        page.url = "https://cignaforhcp.cigna.com/app/claim/search"
        main = page.get_by_role.return_value
        fields = {key: MagicMock() for key in ("#dateFilterFrom", "#dateFilterTo", "#service")}
        for key in ("#dateFilterFrom", "#dateFilterTo"):
            field = fields[key]
            field.get_attribute.return_value = "text"
            field.input_value.return_value = "11/17/2024"
            field.fill.side_effect = lambda value, timeout, f=field: setattr(f.input_value, "return_value", value)
        page.locator.side_effect = fields.__getitem__
        return page, main, fields

    def test_custom_dates_open_details_fill_and_apply(self):
        page, main, fields = self.date_page()
        main.get_by_role.return_value.is_visible.return_value = False
        apply_service_dates(page, date(2026, 2, 19), date(2026, 2, 20), CancellationToken())
        main.get_by_role.assert_any_call("button", name="Claim details", exact=True)
        main.get_by_role.return_value.select_option.assert_called_once_with(label="Custom date range", timeout=10000)
        fields["#dateFilterFrom"].fill.assert_called_once_with("02/19/2026", timeout=10000)
        fields["#dateFilterTo"].fill.assert_called_once_with("02/20/2026", timeout=10000)
        main.get_by_role.assert_any_call("button", name="Apply", exact=True)
        page.content.assert_not_called()
        page.evaluate.assert_not_called()

    def test_patient_search_precedes_date_filter_and_waits_for_controls(self):
        page, fields = self.page()
        with unittest.mock.patch("cigna_search.apply_service_dates") as apply:
            apply.side_effect = lambda *args: page.get_by_role.return_value.get_by_role.return_value.click.assert_called_once()
            start, end = date(2026, 2, 19), date(2026, 2, 20)
            token = CancellationToken()
            submit_patient_search(page, "Test", "Person", "U00000101", token, start, end)
            apply.assert_called_once_with(page, start, end, token)
            page.get_by_role.return_value.get_by_role.return_value.wait_for.assert_called_once_with(state="visible", timeout=30000)

    def test_date_rejection_stops_before_apply(self):
        page, main, fields = self.date_page()
        fields["#dateFilterFrom"].fill.side_effect = None
        with self.assertRaises(SearchStepError):
            apply_service_dates(page, date(2026, 2, 19), date(2026, 2, 20), CancellationToken())
        self.assertNotIn(unittest.mock.call("button", name="Apply", exact=True), main.get_by_role.call_args_list)

    def page(self):
        page = MagicMock()
        page.url = "https://cignaforhcp.cigna.com/app/claim/search"
        fields = {selector: MagicMock() for selector in ("#idName", "#firstName", "#lastName", "#memberId")}
        for selector, value in (("#firstName", "Test"), ("#lastName", "Person"), ("#memberId", "U00000101")):
            fields[selector].input_value.return_value = value
        page.locator.side_effect = fields.__getitem__
        return page, fields

    def test_submits_claim_form_search_and_never_reads_results(self):
        page, fields = self.page()
        submit_patient_search(page, "Test", "Person", "U00000101", CancellationToken())
        fields["#idName"].check.assert_not_called()
        for selector in ('#firstName', '#lastName', '#memberId'):
            fields[selector].fill.assert_not_called()
        page.get_by_role.assert_called_once_with("main")
        main = page.get_by_role.return_value
        main.get_by_role.assert_called_once_with("button", name="Search", exact=True)
        main.get_by_role.return_value.click.assert_called_once()
        page.content.assert_not_called()
        page.evaluate.assert_not_called()

    def test_wrong_origin_and_cancelled_search_do_not_transmit_fields(self):
        page, fields = self.page()
        page.url = "https://cignaforhcp.cigna.com.example.org/app/claim/search"
        with self.assertRaises(ValueError):
            submit_patient_search(page, "Test", "Person", "U00000101", CancellationToken())
        page.locator.assert_not_called()
        page.url = "https://cignaforhcp.cigna.com/app/claim/search"
        token = CancellationToken()
        token.cancel()
        with self.assertRaises(CancellationRequested):
            submit_patient_search(page, "Test", "Person", "U00000101", token)
        fields["#firstName"].fill.assert_not_called()

    def test_mode_is_selected_using_its_visible_label(self):
        page, fields = self.page()
        fields["#idName"].is_checked.side_effect = [False, True]
        submit_patient_search(page, "Test", "Person", "U00000101", CancellationToken())
        page.get_by_text.assert_called_once_with("Name/Cigna patient ID", exact=True)
        page.get_by_text.return_value.click.assert_called_once()

    def test_cancel_after_fill_prevents_search_click(self):
        page, fields = self.page()
        token = CancellationToken()
        fields["#memberId"].input_value.side_effect = ['PREVIOUS', 'U00000101']
        fields["#memberId"].fill.side_effect = lambda *args, **kwargs: token.cancel()
        with self.assertRaises(CancellationRequested):
            submit_patient_search(page, "Test", "Person", "U00000101", token)
        page.get_by_role.assert_not_called()

    def test_changed_identity_is_filled_before_fresh_search(self):
        page, fields = self.page()
        fields['#memberId'].input_value.side_effect = ['PREVIOUS', 'U00000101']
        submit_patient_search(page, 'Test', 'Person', 'U00000101', CancellationToken())
        fields['#memberId'].fill.assert_called_once_with('U00000101', timeout=10000)
        page.get_by_role.return_value.get_by_role.return_value.click.assert_called_once()
