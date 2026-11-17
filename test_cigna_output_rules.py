import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from alayacare_input import PatientSearch
from cigna_output_rules import claim_output, empty_output, group_claim_outputs


class WaystarOutputRulesTests(unittest.TestCase):
    def setUp(self):
        self.visit = PatientSearch("Test Person", "Test", "Person", "000987", 2,
            service_date_from=date(2026, 5, 1), service_date_to=date(2026, 5, 31),
            source={"claim #": "00123 - 0", "billed": Decimal("250.75"),
                    "paid": 999, "adjusted": 999, "balance": Decimal("12"),
                    "status": "SOURCE STATUS", "internal control #": "WRONG-ICN",
                    "payor": "Cigna", "comment": "Original input comment"})
        self.candidate = SimpleNamespace(claim_id="000000123AZR", account_number="00123", dob="01/02/1970")

    def output(self, **changes):
        values = dict(billed=Decimal("100"), paid=Decimal("75"), status="Rejected",
                      received_date=date(2026, 6, 1), finalized_date=date(2026, 6, 10),
                      denial_reason="Example rejection", check_number="0000123",
                      check_date=date(2026, 6, 10), notes="Portal note")
        values.update(changes)
        return claim_output(self.visit, self.candidate, values, 0)

    def test_portal_amounts_and_arithmetic_match_waystar(self):
        row = self.output()
        self.assertEqual(row["Amount"], Decimal("250.75"))
        self.assertEqual(row["Visit/Supply/Expense"], Decimal("100"))
        self.assertEqual(row["PaidAmount"], Decimal("75"))
        self.assertEqual(row["Paid amount"], Decimal("75"))
        self.assertEqual(row["Adj."], Decimal("25"))
        self.assertEqual(row["Balance"], Decimal("25"))
        self.assertEqual(row["TRN"], "000000123AZR")
        self.assertEqual(row["Claim ID / TRN"], row["TRN"])
        self.assertEqual(row["Pay. Status"], "Rejected")
        self.assertEqual(row["Current Reason for Non - Payment"], row["Denial Reason"])
        self.assertEqual(row["InvoiceNumber"], "00123")
        self.assertEqual(row["Invoice Date"], date(2026, 6, 1))
        self.assertEqual(row["AutomationStatus"], "Done")
        self.assertEqual(row["Note(s)/ Follow Up"], "Portal note")

    def test_zero_missing_overpayment_and_rejection_exception(self):
        for paid, expected in ((Decimal("0"), Decimal("100")), (Decimal("100"), Decimal("0")), (Decimal("120"), Decimal("-20"))):
            row = self.output(paid=paid, status="Paid")
            self.assertEqual(row["Balance"], expected)
            self.assertEqual(row["Adj."], expected)
        missing = self.output(paid=None, status="Denied", check_number=None)
        for key in ("PaidAmount", "Paid amount", "Adj.", "Balance", "Payment/Check Number"):
            self.assertIsNone(missing[key])
        rejected = self.output(paid=None, status="Return to provider")
        for key in ("PaidAmount", "Paid amount", "Adj.", "Balance"):
            self.assertEqual(rejected[key], 0)
        self.assertEqual(self.output(paid=Decimal("0"), check_number=None)["Payment/Check Number"], "--")
        self.assertEqual(self.output(status="SUSPENSE")["Claim status"], "PENDING")

    def test_not_found_keeps_source_but_never_fake_portal_payments(self):
        row = empty_output(self.visit, 0)
        self.assertEqual(row["AutomationStatus"], "Done")
        self.assertEqual(row["Claim status"], "Not Found")
        self.assertEqual(row["Pay. Status"], "Not Found")
        self.assertEqual(row["Billed Amount"], Decimal("250.75"))
        self.assertEqual(row["Balance"], Decimal("12"))
        for key in ("PaidAmount", "Adj.", "TRN", "Paid amount", "Claim ID / TRN", "Payment/Check Number", "LastError"):
            self.assertIsNone(row.get(key))
        self.assertIn("Original input comment", row["Note(s)/ Follow Up"])

    def test_multiple_claims_keep_waystar_numbering_and_blank_positions(self):
        first = self.output(status="Paid", paid=Decimal("80"))
        second = self.output(status="SUSPENSE", paid=None, finalized_date=None)
        second["Claim ID / TRN"] = second["TRN"] = "000456"
        combined = group_claim_outputs([first, second])
        self.assertEqual(combined["Claim ID / TRN"], "1. 000000123AZR\n2. 000456")
        self.assertEqual(combined["Paid amount"], "1. $80.00\n2. ")
        self.assertEqual(combined["Finalized Date"], "1. 06/10/2026\n2. ")
        self.assertEqual(combined["Amount"], Decimal("250.75"))
        self.assertEqual(combined["Visit/Supply/Expense"], Decimal("100"))
