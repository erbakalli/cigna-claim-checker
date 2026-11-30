import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from portal_loading import ClaimRequests, PortalAuthError, PortalLoadError, is_claim_request


class PortalLoadingTests(unittest.TestCase):
    def request(self, url='https://p-chcp.digitaledge.cigna.com/claims/medical/v2/search?private=value'):
        request = MagicMock()
        request.url = url
        return request

    def test_only_cigna_claim_and_graphql_requests_are_tracked(self):
        self.assertTrue(is_claim_request(self.request()))
        self.assertTrue(is_claim_request(self.request('https://p-chcp.digitaledge.cigna.com/apollo-graphql')))
        for url in ['https://tlt.cigna.com/tealeaf/TealeafTarget.jsp',
                    'https://events.launchdarkly.com/events/bulk/id',
                    'https://p-chcp.digitaledge.cigna.com/navigation/v1/header',
                    'https://p-chcp.digitaledge.cigna.com.evil.example/claims/medical/v2/search']:
            with self.subTest(url=url):
                self.assertFalse(is_claim_request(self.request(url)))

    def test_server_failure_remains_an_error_after_request_finishes(self):
        tracker = ClaimRequests(MagicMock())
        request = self.request()
        tracker.started(request)
        tracker.response(SimpleNamespace(request=request, status=503))
        tracker.finished(request)
        with self.assertRaises(PortalLoadError) as caught:
            tracker.wait()
        self.assertTrue(caught.exception.retryable)
        self.assertNotIn('private', str(caught.exception))

    def test_auth_failure_is_not_retried_as_temporary_claim_failure(self):
        tracker = ClaimRequests(MagicMock())
        request = self.request()
        tracker.started(request)
        tracker.response(SimpleNamespace(request=request, status=401))
        with self.assertRaises(PortalAuthError) as caught:
            tracker.wait()
        self.assertFalse(caught.exception.retryable)
        self.assertIn('Sign in again', str(caught.exception))

    def test_auth_failure_is_not_overwritten_by_other_request_failures(self):
        tracker = ClaimRequests(MagicMock())
        auth, other = self.request(), self.request()
        tracker.started(auth)
        tracker.started(other)
        tracker.response(SimpleNamespace(request=auth, status=401))
        tracker.response(SimpleNamespace(request=other, status=503))
        tracker.failed(other)
        with self.assertRaises(PortalAuthError):
            tracker.wait()

    def test_failed_request_and_hung_request_never_allow_not_found(self):
        tracker = ClaimRequests(MagicMock())
        request = self.request()
        tracker.started(request)
        with self.assertRaises(PortalLoadError):
            tracker.wait(timeout=0)
        tracker.failed(request)
        with self.assertRaises(PortalLoadError):
            tracker.wait()
        self.assertFalse(tracker.pending)

    def test_reset_keeps_inflight_requests_until_they_finish(self):
        tracker = ClaimRequests(MagicMock())
        request = self.request()
        tracker.started(request)
        tracker.reset()
        self.assertIn(request, tracker.pending)
        tracker.finished(request)
        self.assertFalse(tracker.pending)
