# AlayaCare verification — 19 November 2026

## Local tests

Command: `.venv/Scripts/python.exe -m unittest discover -q`

Result: **90 tests passed**, 0 failures, 0 errors, 0 skipped; 45.802 seconds.

The browser integration tests use a local HTTP server and synthetic records. The
server covers search, native and text date inputs, delayed responses, pagination,
claim detail tabs, multiple claims and an Excel export recovered from SQLite.
Production origin checks remain enabled in the application; the test fixture
redirects its own request boundary to localhost.

Coverage includes:

- Import: blank sheets and rows, header preambles, duplicate columns, ambiguous
  sheets, missing IDs, Excel cell errors, uncached formulas, invalid/missing or
  reversed dates, Excel's 1904 date epoch, zero and blank Billed values.
- Matching: account number, member, patient, exact service dates and Billed;
  unreadable portal data is an error rather than Not Found.
- Detail verification: claim/account/patient identity, available member and DOS
  fields, procedure totals, claim-level paid amount and payment metadata.
- Output: 34 columns, amounts and dates, leading zeroes, multiple claims and
  multiple payments, formula-like text, 10,000 rows, atomic replacement, blocked
  Excel destinations and temporary-file cleanup.
- Recovery: transient retries, exhausted retries, cancellation before commit,
  cancellation after commit, restart without requerying completed rows, failed
  export reconstruction, fresh runs and encrypted stored patient data.
- Desktop: input selection, start/stop state, duplicate Start prevention, browser
  failures, output buttons and diagnostics without patient values.
- Startup: normal launch and command-line exit, exception-hook restoration,
  resource cleanup, safe failure messages and the real Windows instance lock.

## Corrections made

Invalid Billed values no longer disable amount matching. Missing/invalid claim
identifiers and critical Excel errors are rejected at import. Malformed portal
rows and unreadable procedure or paid amounts cannot become completed results.
Multiple payment values retain their positions when multiple claims are grouped.

Search, Apply and pagination now await their own Cigna search response before
reading results. This prevents accepting a previous results table. Claim-data
requests are tracked separately from analytics traffic; request failures and
timeouts remain errors, and authentication failures are not blindly retried.

The saved-run validation revision changed to v2 so v1 completions cannot bypass
the new checks. Existing historical runs are retained.

## Live verification

The user confirmed `Downloads/Alaya care cigna.xlsx` (235 visits). The source is
copied into an ignored `.local/qa` directory before testing; its original bytes
are preserved. Results from the earlier interrupted attempt are excluded from
the final verification. The fresh attempt used the confirmed file.

**Status: paused at the user's request.** 92 of 235 visits completed. Progress
is saved; resume from visit 93. The next visit returned an HTTP 401 authentication
error and remains pending for retry after the portal session is restored.
The full 235-visit report is not yet certified. The local test result above
does not establish that every real portal record has been validated.

Login/MFA, portal availability, ambiguous patient names, and legitimate missing
or differently billed claims require assessment against the real portal.
Passing these tests cannot establish the absence of every future error.
