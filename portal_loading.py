"""Wait for Cigna claim data without waiting on unrelated analytics traffic."""
import time
from urllib.parse import urlsplit


class PortalLoadError(RuntimeError):
    def __init__(self, message, retryable=True):
        super().__init__(message)
        self.retryable = retryable


class PortalAuthError(PortalLoadError):
    def __init__(self):
        super().__init__(
            "Cigna rejected the session (HTTP 401). Sign in again in the automation browser, "
            "complete MFA, return to Claims search, then click Start to resume.", retryable=False)


def is_claim_request(request):
    address = urlsplit(request.url)
    return (address.hostname == "p-chcp.digitaledge.cigna.com"
            and (address.path.startswith("/claims/") or address.path == "/apollo-graphql"))


def is_search_request(request):
    address = urlsplit(request.url)
    return (address.hostname == "p-chcp.digitaledge.cigna.com"
            and address.path.startswith("/claims/") and address.path.endswith("/search"))


def perform_search_action(page, action):
    """A previous results table is not evidence that this search completed."""
    tracker = track_claim_requests(page, reset=True)
    with page.expect_response(lambda response: is_search_request(response.request), timeout=30000):
        action()
    tracker.wait()


class ClaimRequests:
    def __init__(self, page):
        self.page = page
        self.pending = set()
        self.failure = None
        self.changed = time.monotonic()
        page.on("request", self.started)
        page.on("response", self.response)
        page.on("requestfinished", self.finished)
        page.on("requestfailed", self.failed)

    def reset(self):
        self.failure = None
        self.changed = time.monotonic()

    def started(self, request):
        if is_claim_request(request):
            self.pending.add(request)
            self.changed = time.monotonic()

    def response(self, response):
        if response.request in self.pending and response.status >= 400:
            if response.status == 401:
                self.failure = PortalAuthError()
            elif not isinstance(self.failure, PortalAuthError):
                self.failure = PortalLoadError(
                    f"Cigna claim data returned HTTP {response.status}. Check the portal before retrying.",
                    response.status == 429 or response.status >= 500)

    def finished(self, request):
        if request in self.pending:
            self.pending.remove(request)
            self.changed = time.monotonic()

    def failed(self, request):
        if request in self.pending:
            if not isinstance(self.failure, PortalAuthError):
                self.failure = PortalLoadError("A Cigna claim data request failed. No result was accepted.")
            self.finished(request)

    def wait(self, timeout=30):
        deadline = time.monotonic() + timeout
        # Yield to the browser so response events and Angular DOM updates run.
        # Even when no request starts, require a short render-settle interval.
        quiet_since = time.monotonic()
        while True:
            if self.failure:
                raise self.failure
            now = time.monotonic()
            if not self.pending and now - max(quiet_since, self.changed) >= 0.25:
                return
            if now >= deadline:
                raise PortalLoadError("Cigna claim data did not finish loading. No result was accepted.")
            self.page.wait_for_timeout(50)


def track_claim_requests(page, *, reset=False):
    tracker = getattr(page, "_cigna_claim_requests", None)
    if not isinstance(tracker, ClaimRequests):
        tracker = ClaimRequests(page)
        page._cigna_claim_requests = tracker
    if reset:
        tracker.reset()
    return tracker
