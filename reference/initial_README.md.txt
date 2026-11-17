# Claim Checker

This is a separate application. Its shared desktop workflow and Excel output
handling are being rebuilt from the Waystar user's documentation; it does not
depend on or launch the Waystar executable.

## What is included

- Input-file selection without assuming the new file type or its columns.
- The basic `Open Browser`, `Start Automation`, and `End Automation` controls.
- A batch-size setting, portal status, and activity log.
- A `Claims` workbook writer for normalized invoice rows, including numbered
  multiple-claim values, blank missing fields, and a separate `Updated` file
  when the existing output is locked. It preserves the input, writes
  formula-like values as text, and requires the documented
  `AutomationStatus` and `LastError` columns.
- The full 34-column Claims output schema and column order taken from the
  supplied Waystar source, including its basic header colors, widths, and
  currency/date/text formats.

## What is intentionally not included yet

- Waystar selectors, portal URLs, login automation, or claim-search logic.
- Parsing of the new input or field mapping.
- Claim processing and export wiring from the new portal.

The portal and input format will be added once their details are provided.
The output writer creates a `Claims` sheet using the source's standard column
order. It keeps missing values blank and numbers multiple claims within a cell.
The exact output fields are ready; their mapping from the new input and portal
results will be connected after those details are provided.

## Run

On Windows with Python and Tk installed:

```powershell
python -m pip install -r requirements.txt
python main.py
```

Run the output-writer tests with:

```powershell
python -m unittest
```
