"""
Regression tests for processor/parser.py

Run with:  pytest tests/test_parser.py -v

These tests use hard-coded OCR text snippets so they need no PDF files,
no Tesseract, and no pdfplumber — they run instantly and offline.
"""
import sys
import os

# Allow running from the project root without installing the package
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import pytest
from processor.vendor_rules import VENDOR_REGISTRY, identify_vendor
from processor.parser import (
    extract_company,
    extract_invoice_number,
    extract_billing_amount,
    _clean_company_name,
    parse_all_fields,
)
from processor.confidence import score_confidence


# ── Helpers ───────────────────────────────────────────────────────────────────

def _rule(key):
    return VENDOR_REGISTRY[key]

def _default():
    return _rule("default")

def _mckesson():
    return _rule("mckesson_specialty")

def _cardinal():
    return _rule("cardinal_health")


# ── Invoice number ────────────────────────────────────────────────────────────

class TestExtractInvoiceNumber:

    def test_mckesson_billing_no_column_header(self):
        """
        McKesson regression: 'Billing No.' is a column header on one line,
        value '341682843' is the first token on the NEXT line.
        This was the root bug — the old next-line pattern required the newline
        to come immediately after the label, which failed here.
        """
        text = (
            "Tmocsimenessoncom Billing No. Billing Date Customer No.\n"
            "341682843 03-16-2026 100727420"
        )
        assert extract_invoice_number(text, _mckesson()) == "341682843"

    def test_mckesson_billing_no_same_line(self):
        """'Billing No. 341682843' on the same line."""
        text = "Billing No. 341682843"
        assert extract_invoice_number(text, _mckesson()) == "341682843"

    def test_mckesson_billing_no_without_period(self):
        """OCR may drop the trailing period: 'Billing No 341682843'."""
        text = "Billing No 341682843"
        assert extract_invoice_number(text, _mckesson()) == "341682843"

    def test_mckesson_billing_number_spelled_out(self):
        """Some McKesson docs spell it out: 'Billing Number 341682843'."""
        text = "Billing Number 341682843"
        assert extract_invoice_number(text, _mckesson()) == "341682843"

    def test_mckesson_skips_date_before_number(self):
        """
        Cardinal Health regression: 'INVOICE DATE 03/24/2026 | INVOICE 7466172315'
        The first occurrence captures 'DATE' (no digit → skip), then finds the real number.
        This also validates the re.finditer fix.
        """
        text = "INVOICE DATE 03/24/2026 | INVOICE 7466172315"
        assert extract_invoice_number(text, _cardinal()) == "7466172315"

    def test_generic_invoice_hash(self):
        text = "Invoice # 100245"
        assert extract_invoice_number(text, _default()) == "100245"

    def test_generic_invoice_no_colon(self):
        text = "Invoice No: 00178712"
        assert extract_invoice_number(text, _default()) == "00178712"

    def test_generic_invoice_number_next_line(self):
        text = "Invoice Number\nINV-2024-001"
        assert extract_invoice_number(text, _default()) == "INV-2024-001"

    def test_generic_invoice_number_with_extra_columns(self):
        """Label has trailing column headers before the newline."""
        text = "Invoice No. Invoice Date Due Date\n00178712 03-01-2026 03-31-2026"
        assert extract_invoice_number(text, _default()) == "00178712"

    def test_does_not_capture_date_as_invoice(self):
        text = "Invoice No. 01/15/2024"
        assert extract_invoice_number(text, _default()) is None

    def test_does_not_capture_label_word(self):
        """'Invoice' on its own line with a pure-word next line — reject."""
        text = "Invoice\nDate"
        assert extract_invoice_number(text, _default()) is None


# ── Billing amount ─────────────────────────────────────────────────────────────

class TestExtractBillingAmount:

    def test_balance_due_with_dollar(self):
        text = "Balance Due $500.00"
        amount, tier = extract_billing_amount([text], _default())
        assert amount == "$500.00"
        assert tier == "Balance Due"

    def test_amount_due_labeled(self):
        text = "Amount Due: $1,234.56"
        amount, tier = extract_billing_amount([text], _default())
        assert amount == "$1,234.56"
        assert tier == "Amount Due"

    def test_grand_total_labeled(self):
        text = "Grand Total $99.99"
        amount, tier = extract_billing_amount([text], _default())
        assert amount == "$99.99"
        assert tier == "Grand Total"

    def test_invoice_total_labeled(self):
        text = "Invoice Total $7,072.32"
        amount, tier = extract_billing_amount([text], _default())
        assert amount == "$7,072.32"
        assert tier == "Invoice Total"

    def test_fallback_bare_comma_amount(self):
        """
        Cardinal Health regression: OCR produces no dollar sign.
        Amount '11,041.48' appears in a table row with no label.
        """
        text = "1 2,760.37 11,041.48 NT"
        amount, tier = extract_billing_amount([text], _default())
        assert amount == "$11,041.48"
        assert tier == "Fallback (bare)"

    def test_fallback_picks_last_amount(self):
        """When multiple bare amounts exist, take the last (likely the total)."""
        text = "Unit 2,760.37 Qty 4 Extended 11,041.48"
        amount, tier = extract_billing_amount([text], _default())
        assert amount == "$11,041.48"

    def test_no_match_returns_none(self):
        text = "No amount information here."
        amount, tier = extract_billing_amount([text], _default())
        assert amount is None
        assert tier is None

    def test_does_not_capture_zero(self):
        text = "Total $0.00"
        amount, tier = extract_billing_amount([text], _default())
        assert amount is None

    def test_amount_next_line(self):
        text = "Balance Due\n$1,500.00"
        amount, tier = extract_billing_amount([text], _default())
        assert amount == "$1,500.00"


# ── Company name ──────────────────────────────────────────────────────────────

class TestExtractCompany:

    def test_clean_stray_quote(self):
        assert _clean_company_name('CardinalHealth"') == "Cardinal Health"

    def test_clean_leading_trailing_quotes(self):
        assert _clean_company_name('"Acme Corp"') == "Acme Corp"

    def test_merged_cardinal_health(self):
        assert _clean_company_name("CardinalHealth") == "Cardinal Health"

    def test_short_name_rejected(self):
        # Single character is below the minimum length (< 2)
        assert _clean_company_name("A") is None

    def test_empty_rejected(self):
        assert _clean_company_name("") is None

    def test_canonical_name_from_vendor_rule(self):
        """When vendor rule has canonical_name, it is returned directly."""
        page1 = "Some OCR text that doesn't matter"
        result = extract_company(page1, _mckesson())
        assert result == "McKesson Specialty Care Distribution"

    def test_positional_heuristic(self):
        """First non-skipped line at top of page 1 becomes company name."""
        page1 = "Acme Corporation\n123 Main St\nInvoice #123"
        result = extract_company(page1, _default())
        assert result == "Acme Corporation"

    def test_bill_to_block_skipped(self):
        """
        Lines within 3 positions of a 'Bill To:' header are suppressed.
        After 4+ lines the guard expires and the next candidate is picked.
        """
        page1 = "Bill To:\nCustomer Corp\nLine2\nLine3\nVendor Name\nInvoice"
        result = extract_company(page1, _default())
        # "Vendor Name" is index 4 — 4 lines after "Bill To:" (index 0), guard (<=3) expired
        assert result == "Vendor Name"


# ── Confidence scoring ────────────────────────────────────────────────────────

class TestConfidenceScoring:

    def _make_fields(self, company=None, invoice=None, amount=None, tier=None):
        from processor.parser import ParsedFields
        return ParsedFields(company=company, invoice_number=invoice,
                            amount=amount, amount_tier=tier)

    def test_all_fields_pdfplumber_clears_threshold(self):
        f = self._make_fields("Acme", "INV-001", "$500.00", "Balance Due")
        score = score_confidence(f, "pdfplumber")
        assert score >= 0.60

    def test_all_fields_ocr_clears_threshold(self):
        f = self._make_fields("Acme", "INV-001", "$500.00", "Balance Due")
        score = score_confidence(f, "ocr")
        assert score >= 0.60

    def test_missing_invoice_below_threshold(self):
        f = self._make_fields(company="Acme", amount="$500.00", tier="Balance Due")
        score = score_confidence(f, "pdfplumber")
        assert score < 0.60

    def test_missing_amount_score(self):
        """
        Company + invoice without amount scores 0.30 + 0.35 = 0.65 (above the
        0.60 threshold), BUT routing to needs_review is also gated on `all_present`
        (all three fields must be non-None) — so a missing amount still blocks success
        regardless of confidence.  The score itself is documented here for visibility.
        """
        f = self._make_fields(company="Acme", invoice="INV-001")
        score = score_confidence(f, "pdfplumber")
        assert 0.60 <= score < 0.80  # above threshold but missing amount prevents success

    def test_fallback_amount_still_clears_threshold_when_all_present(self):
        """Fallback (bare) gets +0.20 instead of +0.25 — should still pass with all fields."""
        f = self._make_fields("Acme", "INV-001", "$11,041.48", "Fallback (bare)")
        # company=0.30 + invoice=0.35 + amount=0.20 - OCR=0.10 = 0.75
        score = score_confidence(f, "ocr")
        assert score >= 0.60


# ── Vendor identification ─────────────────────────────────────────────────────

class TestIdentifyVendor:

    def test_mckesson_specialty_identified(self):
        text = "McKesson Specialty Care Dist.,LLC | NVO | C E"
        rule = identify_vendor(text)
        assert rule.canonical_name == "McKesson Specialty Care Distribution"

    def test_mckesson_medical_identified(self):
        text = "MCKESSON\nMcKesson Medical-Surgical\nMinnesota Supply Inc."
        rule = identify_vendor(text)
        assert rule.canonical_name == "McKesson Medical-Surgical"

    def test_mckesson_medical_not_confused_with_specialty(self):
        """Medical-Surgical invoices must NOT route to mckesson_specialty."""
        text = "McKesson Medical-Surgical\nInvoice Number 04275142"
        rule = identify_vendor(text)
        assert rule.canonical_name == "McKesson Medical-Surgical"

    def test_progressive_medical_identified(self):
        text = "Progressive Medical, Inc.\n997 Horan Drive"
        rule = identify_vendor(text)
        assert rule.canonical_name == "Progressive Medical, Inc."

    def test_sterling_express_identified(self):
        text = "Sterling Express Services, Inc."
        rule = identify_vendor(text)
        assert rule.canonical_name == "Sterling Express Services, Inc."

    def test_cardinal_health_identified(self):
        text = "CARDINAL HEALTH 108, LLC-SPD"
        rule = identify_vendor(text)
        assert rule.canonical_name == "Cardinal Health"

    def test_unknown_vendor_falls_back_to_default(self):
        text = "Some Unknown Pharma LLC\nInvoice No. 12345"
        rule = identify_vendor(text)
        assert rule.canonical_name == ""  # default has empty canonical_name


# ── End-to-end parse_all_fields ───────────────────────────────────────────────

class TestParseAllFields:

    def test_mckesson_full_extraction(self):
        """
        Full integration test using the exact OCR text patterns from the failing
        McKesson invoice (jygvyhj (2).pdf).
        """
        # Page 2 has OCR typo "Speciality" — vendor_rules now covers Speciali?ty
        page2_text = (
            "McKesson Speciality Care Dist.,LLC | NVO | C FE\n\n"
            "401 Mason Road\n\n"
            "MCKESSON Laverene, TN 37086\n\n"
            "Phone:(855) 477-9800 Fax: (855)824-9489\n\n"
            "Tmocsimenessoncom Billing No. Billing Date Customer No.\n"
            "341682843 03-16-2026 100727420\n\n"
            "Total Tax Amount\n\n"
            "7,072.32\n"
            "7,072.32\n\n"
            "Invoice Total Before Tax:\n\n"
            "Total Invoice Amount:\n"
        )
        vendor_rule = identify_vendor(page2_text)
        assert vendor_rule.canonical_name == "McKesson Specialty Care Distribution"

        extraction = {
            "pages": [page2_text],
            "all_text": page2_text,
            "method": "ocr",
        }
        fields = parse_all_fields(extraction, vendor_rule)

        assert fields.company == "McKesson Specialty Care Distribution"
        assert fields.invoice_number == "341682843"
        assert fields.amount == "$7,072.32"

    def test_cardinal_health_full_extraction(self):
        """
        Full integration test using the exact OCR text patterns from the failing
        Cardinal Health invoice (sreges.pdf).
        """
        page_text = (
            "CardinalHealth\"\n\n"
            "CARDINAL HEALTH 108, LLC-SPD FEDID 680158739 PAGE 1 OF 1\n\n"
            "233 MASON ROAD STATEREG 00005699 INVOICE DATE 03/24/2026 | INVOICE 7466172315\n\n"
            "1 2,760.37 11,041.48 NT\n"
        )
        vendor_rule = identify_vendor(page_text)
        assert vendor_rule.canonical_name == "Cardinal Health"

        extraction = {
            "pages": [page_text],
            "all_text": page_text,
            "method": "ocr",
        }
        fields = parse_all_fields(extraction, vendor_rule)

        assert fields.company == "Cardinal Health"
        assert fields.invoice_number == "7466172315"
        assert fields.amount == "$11,041.48"

    def test_mckesson_medical_full_extraction(self):
        """
        Regression: McKesson Medical was previously misrouted to mckesson_specialty
        (which has 'Billing No.' labels) causing invoice=None.
        Page 2 has 'Invoice Number 04275142' on a single line — should be found
        by same-line pass.
        """
        page2_text = (
            "MCKESSON Invoice\n\n"
            "McKesson Medical-Surgical\n"
            "Minnesota Supply Inc.\n"
            "9954 Mayland Drive, Ste. 5176A\n"
            "Henrico, VA 23233\n\n"
            "Invoice Number 04275142 PO Number 031626 Invoice Date 03/16/2026\n\n"
            "SUB TOTAL FREIGHT TAX AMOUNT\n"
            "$2,882.19 $0.00 $79.85 $2,962.04\n"
        )
        vendor_rule = identify_vendor(page2_text)
        assert vendor_rule.canonical_name == "McKesson Medical-Surgical"

        extraction = {
            "pages": [page2_text],
            "all_text": page2_text,
            "method": "ocr",
        }
        fields = parse_all_fields(extraction, vendor_rule)

        assert fields.company == "McKesson Medical-Surgical"
        assert fields.invoice_number == "04275142"
        assert fields.amount == "$2,962.04"

    def test_progressive_medical_full_extraction(self):
        """
        Regression: 'Invoice #' is a column header on the header row; the value
        '575193-00' is the SECOND token on the data row (first is the date '1/5/26').
        The old next-line pass captured only the first token and returned None.
        """
        page_text = (
            "Progressive Medical, Inc.\n"
            "997 Horan Drive\n"
            "Fenton, MO 63026-2401\n\n"
            "Invoice Date Invoice #\n"
            "1/5/26 575193-00\n\n"
            "Subtotal 19,755.60\n"
            "Taxes 1,629.83\n"
            "Total 21,385.43\n"
        )
        vendor_rule = identify_vendor(page_text)
        assert vendor_rule.canonical_name == "Progressive Medical, Inc."

        extraction = {
            "pages": [page_text],
            "all_text": page_text,
            "method": "pdfplumber",
        }
        fields = parse_all_fields(extraction, vendor_rule)

        assert fields.company == "Progressive Medical, Inc."
        assert fields.invoice_number == "575193-00"
        assert fields.amount == "$21,385.43"


# ── OCR fallback ──────────────────────────────────────────────────────────────

class TestOcrFallback:

    def test_page_break_only_text_is_not_meaningful(self):
        """
        Image-only PDFs produce empty pages; pdfplumber joins them with PAGE_BREAK
        markers.  The old check counted those markers as real content, suppressing
        OCR.  The fixed _meaningful_chars() strips PAGE_BREAK before counting.
        """
        from processor.extractor import PAGE_BREAK, _meaningful_chars
        text = PAGE_BREAK * 15   # 15 empty pages — 278 chars of markers
        assert _meaningful_chars(text) == 0

    def test_real_content_is_meaningful(self):
        from processor.extractor import PAGE_BREAK, _meaningful_chars
        # 33 chars of real content — confirm it's counted, even if below the 50-char
        # threshold (threshold is a config concern; this just verifies PAGE_BREAK is excluded)
        text = "Invoice Number 12345" + PAGE_BREAK + "Total $500.00"
        assert _meaningful_chars(text) == 33


# ── New invoice number extraction cases ──────────────────────────────────────

class TestExtractInvoiceNumberExtended:

    def test_progressive_column_header_skips_date(self):
        """Second token on next line is returned when first is a date."""
        text = "Invoice Date Invoice #\n1/5/26 575193-00"
        result = extract_invoice_number(text, _rule("progressive_medical"))
        assert result == "575193-00"

    def test_mckesson_medical_same_line(self):
        """'Invoice Number 04275142 PO Number ...' — same-line pass."""
        text = "Invoice Number 04275142 PO Number 031626 Invoice Date 03/16/2026"
        result = extract_invoice_number(text, _rule("mckesson_medical"))
        assert result == "04275142"

    def test_hyphenated_invoice_id(self):
        """Hyphens in invoice IDs must be preserved."""
        text = "Invoice # 575193-00"
        result = extract_invoice_number(text, _rule("default"))
        assert result == "575193-00"

    def test_same_line_does_not_cross_newline(self):
        """
        Old [\\s:#]* pattern would consume a newline and capture the date column.
        With [ \\t:#]*, the same-line pass must fail and let next-line pass handle it.
        """
        text = "Invoice #\n1/5/26 575193-00"
        # Next-line pass skips "1/5/26" (date) and finds "575193-00"
        result = extract_invoice_number(text, _rule("default"))
        assert result == "575193-00"
