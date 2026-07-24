"""
Regression tests for the 10 batch invoices that were incorrectly routed
to needs_review/.  Each test uses the OCR text extracted from the matching
DEBUG_*.txt file so no PDF or Tesseract is required.
"""
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from processor.vendor_rules import VENDOR_REGISTRY, identify_vendor
from processor.parser import (
    extract_invoice_number,
    extract_billing_amount,
    parse_all_fields,
    _valid_invoice_number,
)
from processor.confidence import score_confidence


def _rule(key):
    return VENDOR_REGISTRY[key]


# ── _valid_invoice_number guard ───────────────────────────────────────────────

class TestValidInvoiceNumberGuard:

    def test_rejects_3_digit_area_code(self):
        """'855' (McKesson phone area code) must be rejected."""
        assert _valid_invoice_number("855") is False

    def test_rejects_4_digit_address_number(self):
        """'1940' (street address) must be rejected."""
        assert _valid_invoice_number("1940") is False

    def test_rejects_3_digit_suite(self):
        assert _valid_invoice_number("508") is False

    def test_accepts_5_digit(self):
        assert _valid_invoice_number("12345") is True

    def test_accepts_6_digit(self):
        assert _valid_invoice_number("128406") is True

    def test_accepts_10_digit(self):
        assert _valid_invoice_number("1800054699") is True

    def test_alphanumeric_short_still_allowed(self):
        """Alphanumeric IDs like 'INV-1' contain a letter so digit-length rule
        doesn't apply; validation is unchanged."""
        assert _valid_invoice_number("INV-1") is True

    def test_rejects_zip_plus_4(self):
        """ZIP+4 codes like '77477-4317' must be rejected (fixes CR memo invoice)."""
        assert _valid_invoice_number("77477-4317") is False

    def test_rejects_address_suffix_W(self):
        """Street address prefixes like '1311W' must be rejected."""
        assert _valid_invoice_number("1311W") is False

    def test_rejects_address_suffix_N(self):
        assert _valid_invoice_number("2200N") is False

    def test_accepts_normal_5digit(self):
        assert _valid_invoice_number("77477") is True

    def test_accepts_alphanumeric_with_trailing_letter(self):
        """Invoice IDs like 'INV123W' (mixed, not pure digits+dir) should still pass."""
        assert _valid_invoice_number("INV123W") is True

    def test_rejects_phone_dot_format(self):
        """NNN.NNN.NNNN phone numbers like '800.926.3161' must be rejected."""
        assert _valid_invoice_number("800.926.3161") is False

    def test_rejects_phone_dot_format_2(self):
        assert _valid_invoice_number("855.477.9800") is False


# ── McKesson credit memo invoice number ──────────────────────────────────────

class TestMcKessonCreditMemoInvoice:

    # The actual OCR text from debug file for 1800054699
    TEXT = (
        "MCKESSON CREDIT MEMO\n\n"
        "McKesson Speciality Care Dist.,LLC Page 1 of 1\n"
        "401 Mason Road\n\n"
        "LA VERGNE, TN 37086 Billing No. Billing Date Customer No.\n"
        "Phone:(855) 477-9800 Fax: (855) 824-9489\n\n"
        "1800054699 03/26/2026 100727420\n"
        "mscs.mckesson.com\n"
    )

    def test_invoice_is_1800054699_not_855(self):
        result = extract_invoice_number(self.TEXT, _rule("mckesson_specialty"))
        assert result == "1800054699"

    def test_1800054700_invoice(self):
        text = (
            "MCKESSON CREDIT MEMO\n\n"
            "McKesson Speciality Care Dist.,LLC\n\n"
            "Page 1 of1\n"
            "401 Mason Road\n"
            "LA VERGNE, TN 37086 Billing No. Billing Date Customer No.\n"
            "Phone:(855) 477-9800 Fax: (855) 824-9489 1800054700 03/26/2026 400727420\n"
        )
        # Billing No. same-line has nothing; next line is phone/value merged:
        # "1800054700" appears after Fax number on the same physical line in this OCR variant
        result = extract_invoice_number(text, _rule("mckesson_specialty"))
        assert result == "1800054700"


# ── McKesson credit memo amount ───────────────────────────────────────────────

class TestMcKessonSettlementAmount:

    def test_settlement_amount_same_line(self):
        text = "Settlement Amount $10,581.98"
        amount, tier = extract_billing_amount([text], _rule("mckesson_specialty"))
        assert amount == "$10,581.98"
        # Vendor override collapses all custom labels into "Custom" tier — that is expected
        assert tier is not None

    def test_settlement_amount_two_lines_away(self):
        """
        Actual OCR layout from McKesson credit memo 1800054699:
        'Settlement Amount - s' on one line, blank line,
        then description with bare numeric amount at end.
        """
        text = (
            "Settlement Amount - 's\n"
            "\n"
            "Q425 ALEXION Ultomiris MSH Onmark Rebates 10581.98\n"
        )
        amount, tier = extract_billing_amount([text], _rule("mckesson_specialty"))
        assert amount == "$10,581.98"
        assert tier is not None

    def test_settlement_amount_195(self):
        text = (
            "Settlement Amount\n"
            "\n"
            "Q425 EISAI INC Leqembi MSH Onmark Rebates 195.84\n"
        )
        amount, tier = extract_billing_amount([text], _rule("mckesson_specialty"))
        assert amount == "$195.84"
        assert tier is not None

    def test_settlement_amount_four_lines_away(self):
        """
        Actual OCR layout for 1800054699: blank line, colon line, blank line,
        then description + bare amount — 4 lines between label and value.
        """
        text = (
            "Settlement Amount - 's\n"
            "\n"
            ":\n"
            "\n"
            "Q425 ALEXION Ultomiris MSH Onmark Rebates 10581.98\n"
        )
        amount, tier = extract_billing_amount([text], _rule("mckesson_specialty"))
        assert amount == "$10,581.98"
        assert tier is not None

    def test_settlement_amount_global_tier(self):
        """When no vendor override is active, Settlement Amount resolves via global tier."""
        from processor.vendor_rules import VENDOR_REGISTRY
        default = VENDOR_REGISTRY["default"]
        text = "Settlement Amount $10,581.98"
        amount, tier = extract_billing_amount([text], default)
        assert amount == "$10,581.98"
        assert tier == "Settlement Amount"


# ── Cardinal Health CR memo ───────────────────────────────────────────────────

class TestCardinalHealthCRMemo:

    # OCR text from DEBUG_CardinalHealth 03 27 26 - 7466905350 CR memo.txt
    TEXT = (
        "CARDINAL HEALTH 110, LLC- ROUTE/STOP 028 880/240 PAGE 1 OF 1\n"
        "DEA RCO333524\n"
        "dinalHealth 13651 DUBLIN COURT Suna Sheet 05350\n"
        "MEMO DATE 03/27/2026| CRMEMO 746\n"
        "Car Inainea t STAFFORD TX 77477-4317 [MEMO DATE 03/27/2026|\n\n"
        "CUSTOMER SERVICE 800.926.3161 PO 012226\n\n"
        "DEA FH5633690\n"
        "BILLTO 2057193189 SHIP TO 2057193189 STATE REG 30264\n"
        "HEALTHQUEST INFUSION SERVICES HEALTHQUEST INFUSION SERVICES\n"
        "STE 100 STE 100 Corp Event #105655\n"
        "1311 W SAM HOUSTON PKWY N 1311 W SAM HOUSTON PKWY N lot 6402413\n\n"
        "REDIT TOTAL 60.89\n"
    )

    def test_vendor_identified_as_cardinal_health(self):
        rule = identify_vendor(self.TEXT)
        assert rule.canonical_name == "Cardinal Health"

    def test_cr_memo_amount_extracted(self):
        """Amount $60.89 must be found; tier may be 'Credit Total' or 'Total' depending on OCR."""
        amount, tier = extract_billing_amount([self.TEXT], _rule("cardinal_health"))
        assert amount == "$60.89"
        assert tier is not None

    def test_cr_memo_credit_total_tier_when_label_intact(self):
        """When OCR preserves the full 'CREDIT TOTAL' label the specific tier is used."""
        text = "CREDIT TOTAL 60.89\n"
        amount, tier = extract_billing_amount([text], _rule("cardinal_health"))
        assert amount == "$60.89"
        assert tier == "Credit Total"

    def test_full_cr_memo_extraction(self):
        rule = identify_vendor(self.TEXT)
        extraction = {"pages": [self.TEXT], "all_text": self.TEXT, "method": "ocr"}
        fields = parse_all_fields(extraction, rule)
        assert fields.company == "Cardinal Health"
        assert fields.amount == "$60.89"

    def test_cr_memo_amount_not_routed_when_invoice_missing(self):
        """
        In the actual CR memo (7466905350), 'REDIT TOTAL' is at end of a notes line
        with no number after it, and the amount '60.89' appears only in line-item rows
        without a $ sign.  The bare fallback cannot find it, so amount stays None.
        With no amount, all_present=False and the file correctly stays in needs_review.
        """
        text = (
            "55 60.89 60.89 cT\n"
            "\n"
            "SOME NOTES REDIT TOTAL\n"
        )
        amount, tier = extract_billing_amount([text], _rule("cardinal_health"))
        # No $ sign, no comma grouping → fallback cannot extract → None
        assert amount is None


# ── Cardinal Health 7466511885 invoice number ─────────────────────────────────

class TestCardinalHealthInvoiceLabel:

    def test_invoice_label_extracted_when_readable(self):
        """Verify the INVOICE label still works for standard Cardinal Health invoices."""
        text = (
            "CARDINAL HEALTH 110, LLC- FEDID 680158739\n"
            "INVOICE 7466511885 INVOICE DATE 03/25/2026\n"
            "GRAND TOTAL 4,555.01\n"
        )
        result = extract_invoice_number(text, _rule("cardinal_health"))
        assert result == "7466511885"


# ── Cardinal Health filename fallback ────────────────────────────────────────

class TestCardinalHealthFilenameFallback:
    """Verify the filename-based invoice fallback embedded in main.process_pdf.

    The invoice number is extracted from the filename stem when OCR misses the
    header box.  Tests use the regex directly (same logic as main.py step 3c).
    """

    import re as _re

    def _extract_from_stem(self, stem: str):
        import re
        m = re.search(r"(?<!\d)(\d{10})(?!\d)", stem)
        return m.group(1) if m else None

    def test_original_filename(self):
        """ScanSnap filename 'CardinalHealth 03 25 26 - 7466511885'."""
        assert self._extract_from_stem("CardinalHealth 03 25 26 - 7466511885") == "7466511885"

    def test_needs_review_filename(self):
        """Prefixed needs-review filename still yields the 10-digit invoice number."""
        stem = "NEEDS_REVIEW_CardinalHealth 03 25 26 - 7466511885_conf0.55"
        assert self._extract_from_stem(stem) == "7466511885"

    def test_cr_memo_filename(self):
        """CR memo variant: 'CardinalHealth 03 27 26 - 7466905350 CR memo'."""
        assert self._extract_from_stem("CardinalHealth 03 27 26 - 7466905350 CR memo") == "7466905350"

    def test_no_false_positive_from_short_numbers(self):
        """Stems without a 10-digit sequence return None."""
        assert self._extract_from_stem("McKesson 03 20 26 - 341734884") is None

    def test_no_false_positive_from_11_digit_number(self):
        """11-digit sequences are not matched (too long)."""
        assert self._extract_from_stem("CardinalHealth - 74665118850") is None


# ── Sterling 128406 ───────────────────────────────────────────────────────────

class TestSterling128406:

    # OCR text combining the header box (has clean $25,032.00) and payment stub (has 128406)
    # Derived from DEBUG_Sterling 03 21 26 - 128406.txt
    TEXT = (
        "Customer Number\n\n"
        "STE RLI NG invoice\n\n"
        "Sterling Express Services, Inc.\n"
        "1940 Fountain View Drive, #508\n\n"
        "Houston, TX 77057\n"
        "i') invoice Amount\n\n"
        "$25,032.00\n\n"
        "HQ (Health Quest Infusion Services) Houston, TX 77057\n"
        "1311 West Sam Houston Pkwy N Ste 100\n\n"
        "STERLING Tax ID 76-0661730\n"
        "Sterling Express Services, Inc. invoicerAmotnt\n"
        "1940 Fountain View Drive, #508 128406 525,032.00\n"
        "Houston, TX 77057\n"
    )

    def test_invoice_128406_extracted(self):
        result = extract_invoice_number(self.TEXT, _rule("sterling_express"))
        assert result == "128406"

    def test_amount_25032_extracted(self):
        """Amount comes from the 'Invoice Amount' label in the header, not the payment stub."""
        amount, tier = extract_billing_amount([self.TEXT], _rule("sterling_express"))
        assert amount == "$25,032.00"


# ── ULINE vendor identification ───────────────────────────────────────────────

class TestULINEVendor:

    # OCR text from DEBUG_ULINE - 03 31 26 - 206115555.txt
    TEXT = (
        "1-800-295-5510\n\n"
        "uline.com\n\n"
        "PO Box 88741 * Chicago, IL 60680-1741\n\n"
        "THANK YOU FOR YOUR ORDER. ULINE CUSTOMER SINCE 2013\n\n"
        "INVOICE #: 206115555\n"
        "ORDER #: 47573562\n"
    )

    def test_uline_identified(self):
        rule = identify_vendor(self.TEXT)
        assert rule.canonical_name == "ULINE"

    def test_uline_invoice_extracted(self):
        rule = identify_vendor(self.TEXT)
        result = extract_invoice_number(self.TEXT, rule)
        assert result == "206115555"

    def test_uline_company_is_canonical(self):
        rule = identify_vendor(self.TEXT)
        extraction = {"pages": [self.TEXT], "all_text": self.TEXT, "method": "ocr"}
        fields = parse_all_fields(extraction, rule)
        assert fields.company == "ULINE"
        assert fields.invoice_number == "206115555"


# ── McKesson 341734884 — amount via fallback ──────────────────────────────────

class TestMcKesson341734884:
    """
    'Total Invoice Amount: ik' — value is garbled OCR.
    The labeled scan fails, and no dollar amounts exist in the page text.
    With the actual OCR output, amount will be None.  This test documents
    the expected behaviour so we know the limitation explicitly.
    """

    GARBLED_AMOUNT_TEXT = (
        "McKesson Speciality Care Dist.,.LLC | N VO | C E\n\n"
        "401 Mason Road\n\n"
        "MCKESSON LAVERGNE, TN 37086 page 2. of\n\n"
        "Billing No. BillingDate | Customer N:4\n"
        "341734884 03-20-2026 10072742\n\n"
        "Total Tax Amount\n\n"
        "Invoice Total Before Tax:\n\n"
        "Total Invoice Amount: ik\n"
    )

    def test_invoice_still_extracted_despite_garbled_amount(self):
        rule = _rule("mckesson_specialty")
        result = extract_invoice_number(self.GARBLED_AMOUNT_TEXT, rule)
        assert result == "341734884"

    def test_amount_none_when_garbled(self):
        rule = _rule("mckesson_specialty")
        amount, tier = extract_billing_amount([self.GARBLED_AMOUNT_TEXT], rule)
        # 'ik' is not a parseable number — amount is None
        assert amount is None

    def test_net_payable_label_captures_net_amount(self):
        """
        Payment stub: 'NET 90 NET PAYABLE BY 06-18-2026 13,290.83'
        should match the NET PAYABLE BY override and return $13,290.83,
        not the GROSS PAYABLE AFTER amount.
        """
        text = (
            "NET 90 NET PAYABLE BY 06-18-2026 13,290.83\n"
            "GROSS PAYABLE AFTER 06-18-2026 13,562.07\n"
        )
        rule = _rule("mckesson_specialty")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$13,290.83"
        assert tier is not None


# ── Cardinal Health CR memo invoice number via MEMO DATE ──────────────────────

class TestCardinalHealthCRMemoInvoiceNumber:

    def test_memo_date_label_finds_invoice_after_ocr_noise(self):
        """
        At 450 DPI, the CR memo header reads 'MEMO DATE saa es = 7466905350'.
        The MEMO DATE label + full-line token scan should extract 7466905350.
        """
        text = (
            "CARDINAL HEALTH 110, LLC\n"
            "MEMO DATE saa es = 7466905350\n"
        )
        result = extract_invoice_number(text, _rule("cardinal_health"))
        assert result == "7466905350"

    def test_memo_date_skips_date_tokens(self):
        """Date tokens on the MEMO DATE line must not be returned as invoice numbers."""
        text = "MEMO DATE 03/27/2026 CRMEMO 7466905350\n"
        result = extract_invoice_number(text, _rule("cardinal_health"))
        assert result == "7466905350"


# ── _format_amount comma-group validation ─────────────────────────────────────

class TestFormatAmountValidation:

    def test_rejects_4digit_comma_group(self):
        """'13,2901' has a 4-digit group after the comma — must be rejected."""
        from processor.parser import _format_amount
        assert _format_amount("13,2901") is None

    def test_accepts_valid_3digit_groups(self):
        from processor.parser import _format_amount
        assert _format_amount("13,290.83") == "$13,290.83"
        assert _format_amount("1,234.56") == "$1,234.56"
        assert _format_amount("1,234,567.89") == "$1,234,567.89"

    def test_rejects_empty_leading_group(self):
        from processor.parser import _format_amount
        assert _format_amount(",234.56") is None


# ── ULINE line-item sum ───────────────────────────────────────────────────────

class TestULINELineItemSum:

    def test_sums_bare_decimal_line_items(self):
        """When no labeled total exists, line items are summed."""
        text = (
            "INVOICE #: 206115555\n"
            "432.00\n"
            "816.00\n"
            "113.40\n"
            "105.00\n"
        )
        rule = _rule("uline")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$1,466.40"
        assert tier == "Line Items (sum)"

    def test_ignores_values_below_5(self):
        """Values < $5 are excluded (OCR noise, page numbers)."""
        text = (
            "INVOICE #: 206115555\n"
            "100.00\n"
            "50.00\n"
            "1.25\n"   # noise — excluded
            "0.50\n"   # noise — excluded
        )
        rule = _rule("uline")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$150.00"

    def test_labeled_total_takes_priority_over_sum(self):
        """If a labeled TOTAL exists, it wins over the line-item sum."""
        text = (
            "100.00\n"
            "50.00\n"
            "MERCHANDISE TOTAL $175.00\n"
        )
        rule = _rule("uline")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$175.00"
        assert tier != "Line Items (sum)"

    def test_inline_end_of_line_amounts(self):
        """Amounts at the end of description lines are summed correctly."""
        text = (
            "INVOICE #: 206115555\n"
            "COOL SHIELD THERMAL BUBBLE MAILERS - 108.00 432.00 |\n"
            "18 X 22\"\n"
            "18 X 14 X 12\" CORRUGATED BOXES 1.89 113.40\n"
        )
        rule = _rule("uline")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$545.40"
        assert tier == "Line Items (sum)"

    def test_comma_decimal_normalised(self):
        """OCR comma-as-decimal ('86,00') is treated as 86.00."""
        text = (
            "INVOICE #: 206115555\n"
            "10 X 13\" 2 MIL RECLOSABLE BAGS 86,00 if\n"
            "12 X 15\" 2 MIL RECLOSABLE BAGS 98.00 |\n"
        )
        rule = _rule("uline")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$184.00"

    def test_trailing_noise_variants(self):
        """Trailing 'fl', '}', '| |' OCR artefacts do not block extraction."""
        text = (
            "INVOICE #: 206115555\n"
            "12 X 12 X 12\" CORRUGATED BOXES 1.09 136.25 fl\n"
            "10 X 13\" BAGS 86.00 86.00 |}\n"
            "WHITE PAPER BAGS 132.00 | |\n"
        )
        rule = _rule("uline")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$354.25"

    def test_full_invoice_13_items(self):
        """All 13 line items from the actual ULINE invoice 206115555 (PSM6 OCR layout).

        Secondary OCR renders two-column rows (unit-price  extended-price).
        The regex must capture the LAST decimal value per line (extended price,
        not unit price), and the comma-decimal '86,00' must be normalised.
        Expected sum: 432.00+816.00+113.40+105.00+136.25+150.00+96.00+
                      114.00+102.00+86.00+98.00+202.00+132.00 = 2,582.65
        """
        text = (
            "4 cI 9910 COOL SHIELD THERMAL BUBBLE MAILERS - 108.00 432.00 |\n"
            "18 X 22\"\n"
            "12 CT 9909 COOL SHIELD THERMAL BUBBLE MAILERS - 68.00 816.00 |\n"
            "12X17\"\n"
            "60 EA 4183 18 X 14 X 12\" CORRUGATED BOXES 1.89 113.40\n"
            "125 EA 4105 10 X 10 X 10\" CORRUGATED BOXES 84 105.00\n"
            "125 EA 4125 12 X 12 X 12\" CORRUGATED BOXES 1.09 136.25 fl\n"
            "60 EA 4200 20 X 16 X 14\" CORRUGATED BOXES 2.50 150.00\n"
            "3 CT 1697 6 X 6\" 2 MIL RECLOSABLE BAGS 32.00 96.00\n"
            "31 CT 1296 6 X 9\" 2 MIL RECLOSABLE BAGS 38.00 114.00\n"
            "21 cI 1700 8 X 10\" 2 MIL RECLOSABLE BAGS 51.00 102.00\n"
            "1 ct 1702 10 X 13\" 2 MIL RECLOSABLE BAGS 86,00 86,00 |}\n"
            "1 ct 1301 12 X 15\" 2 MIL RECLOSABLE BAGS 98.00 98.00 |\n"
            "1 ct 3463 15 X 18\" 4 MIL RECLOSABLE BAGS 202.00 202.00\n"
            "1 ct 9668 WHITE PAPER SHOPPING BAGS - 14 X 10 X 132.00 132.00 | |\n"
        )
        rule = _rule("uline")
        amount, tier = extract_billing_amount([text], rule)
        assert amount == "$2,582.65"
        assert tier == "Line Items (sum)"


# ── BE Pharmaceuticals vendor identification ──────────────────────────────────

class TestBEPharmaceuticalsVendor:

    # OCR text from the actual BE Pharmaceuticals / Cardinal Health 3PL invoice
    TEXT = (
        "BE Pharmaceuticals Inc\n"
        "203 New Edition Ct.\n"
        "Cary, NC 27511\n"
        "\n"
        "Invoice 96021001\n"
        "\n"
        "Distributed By:\n"
        "\n"
        "Cardinal Health 3PL\n"
        "501 Mason Rd, Suite 200\n"
        "LaVergne, TN 37086\n"
        "\n"
        "$ 11,275.20\n"
    )

    def test_vendor_is_be_pharmaceuticals_not_cardinal(self):
        """Cardinal Health 3PL in 'Distributed By' block must not win."""
        rule = identify_vendor(self.TEXT)
        assert rule.canonical_name == "BE Pharmaceuticals Inc"

    def test_invoice_96021001_extracted(self):
        result = extract_invoice_number(self.TEXT, _rule("be_pharmaceuticals"))
        assert result == "96021001"

    def test_amount_extracted(self):
        amount, tier = extract_billing_amount([self.TEXT], _rule("be_pharmaceuticals"))
        assert amount == "$11,275.20"

    def test_cardinal_health_still_identified_when_not_distributor(self):
        """Cardinal Health invoices must still be identified correctly."""
        text = (
            "CARDINAL HEALTH 110, LLC\n"
            "INVOICE 7466511885\n"
            "GRAND TOTAL 4,555.01\n"
        )
        rule = identify_vendor(text)
        assert rule.canonical_name == "Cardinal Health"

    def test_distributor_context_skips_cardinal_health(self):
        """A text that has Cardinal Health ONLY in Distributed By yields be_pharmaceuticals."""
        text = (
            "BE Pharmaceuticals Inc\n"
            "Distributed By:\n"
            "Cardinal Health 3PL\n"
        )
        rule = identify_vendor(text)
        assert rule.canonical_name == "BE Pharmaceuticals Inc"
