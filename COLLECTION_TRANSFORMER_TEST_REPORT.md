# Collection Transformer compatibility verification — 30 November 2026

The supplied Collection Transformer v4.0.0 ZIP was used to generate synthetic
collection workbooks with its original AlayaCare, KanTime and HHA/Availity engines.
Its SHA-256 is `c64e4225daa6dbd8be0150a865aff821c43c83adff49e45d4d532d7e5358491a`.
The generated workbooks, engine source copies, module hashes and machine-readable
QA results are under the ignored `.local/qa/ct-expanded` directory. No real patient
records were used in this verification.

## Actual Transformer output tests

Each variant is checked twice: import/matching/durable progress, and the complete
production worker through real headless Edge against a localhost portal fixture.
The latter verifies searching, pagination, detail tabs, multiple matching claims,
an explicit Not Found visit, 34-column Excel export, saved progress and unchanged
input bytes. No production Cigna requests are issued by these tests.

| Generated output | Import and persistence | Edge/local portal |
| --- | --- | --- |
| AlayaCare with roster DOB | Passed | Passed |
| AlayaCare with roster ID but no DOB | Passed | Passed |
| KanTime Invoice, combined Statement Period | Passed | Passed |
| KanTime Aging, separate statement dates | Passed | Passed |
| KanTime Aging, Start Date / End Date | Passed | Passed |
| KanTime line dates, Date column | Passed | Passed |
| HHAeXchange, compact headers and AltPatientID | Passed | Passed |
| HHAeXchange, explicit Member Number | Passed | Passed |
| Availity, spaced headers and Invoice # | Passed | Passed |

Final actual-output result: **18 tests passed**, 0 failures, 0 errors, 0 skipped;
76.434 seconds. Evidence: `.local/qa/ct-expanded/result.json`.

## Reproduced defects and corrections

- KanTime Start Date/End Date and Date aliases now import. Generic bounds are
  interpreted only for KanTime, because CT's StartDate/EndDate for HHA/Alaya are
  padded search windows rather than exact service dates.
- Actual Date of Service/VisitDate takes precedence over a statement summary when
  both are present. Blank or malformed actual dates are rejected, without falling
  back to a wider interval.
- A row made entirely of uncached formulas cannot silently disappear. Formula and
  Excel error checks precede blank-row detection.
- Numeric identifiers exceeding Excel's 15-digit precision are rejected. The
  original identifier must be restored as text; converting an already rounded
  number to text cannot recover lost digits. Long text IDs and leading zeros are
  preserved.
- HHA's PatientName/Contract schema is recognized when a Member Number is supplied
  instead of AltPatientID. An internal account or Client ID is never used as MBI.
- The patient display cannot override validated input when Start is clicked.
  Invalid imports clear the previous patient; completed reports show their own
  last patient.
- Parser schema revisions prevent saved results made with the previous date
  interpretation from bypassing the new validation. Historical runs are retained.

Permanent sanitized snapshots of all nine actual CT outputs are in
`reference/collection_transformer_v4_contract.json`. Regular regression tests read
these without requiring pandas or a local copy of the Transformer.

## Additional regression coverage

The suite covers reordered columns; UTF-8/CP1252 and comma, semicolon, tab and pipe
CSV delimiters; Unicode names; 1904 Excel dates; duplicate identity columns; missing or
unresolved values; exact invoice/member/name/date matching; 10,000-row import and
export; locked/unwritable output; cancellation; retries; HTTP/authentication errors;
crash recovery; atomic export; startup and desktop controls. Failed imports release
their workbook handles so files can be renamed immediately on Windows.

Full-suite result: **190 tests passed**, 0 failures, 0 errors, 0 skipped;
218.230 seconds. Together with the 18 actual-Transformer checks above, all
208 executed checks passed after the corrections.

## Reproduction

Run regular regressions from the project directory:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
```

To test the original Transformer engines, install its test-only dependencies in the
isolated QA folder, then run the standalone harness against the supplied archive:

```powershell
.\.venv\Scripts\python.exe -m pip install --target .local\qa\ct-deps pandas
.\.venv\Scripts\python.exe qa_collection_transformer.py --zip 'C:\Users\User\Downloads\Collection Transformer v4.0.0 (1).zip' --output .local\qa\ct-expanded --browser
```

Pandas/numpy are QA dependencies only; the claim checker retains its existing
runtime dependencies.

## Practical limits

These results verify compatibility with the supplied CT version and simulated
portal behavior. They do not certify every real Cigna record or future changes to
CT/Cigna. This run did not sign in to production Cigna or resume the earlier live
patient run. A production acceptance test requires a valid login/MFA session and
a confirmed real collection report. Missing Cigna IDs or required KanTime DOBs
still require correction in the input; the application reports the offending row
instead of inventing data.
