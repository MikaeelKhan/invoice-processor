"""
Field extraction — company name, invoice number, billing amount.
Uses regex + heuristics designed to work across varied invoice layouts.

Public API
----------
normalize_text(text)            — caller-visible text cleanup
extract_company(page1, rule)    — alias kept for clarity
extract_invoice_number(...)     — unchanged signature
extract_billing_amount(...)     — unchanged signature
parse_all_fields(...)           — main entry point
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from processor.vendor_rules import VendorRule


# ── Result container ──────────────────────────────────────────────────────────

@dataclass
class ParsedFields:
    company: str | None
    invoice_number: str | None
    amount: str | None          # Formatted as "$1,234.56"
    amount_tier: str | None     # Which label tier matched (for logging)


# ── Text normalization (also exposed as a public helper) ──────────────────────

# Known OCR merged-word corrections for company names.
# Pattern → replacement.  Add entries as new vendors are encountered.
_COMPANY_NAME_FIXES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\bCardinalHealth\b",      re.IGNORECASE), "Cardinal Health"),
    (re.compile(r"\bMcKessonSpecialty\b",   re.IGNORECASE), "McKesson Specialty"),
    (re.compile(r"\bMcKessonMedical\b",     re.IGNORECASE), "McKesson Medical"),
    (re.compile(r"\bHenrySchein\b",         re.IGNORECASE), "Henry Schein"),
    (re.compile(r"\bAmerisourceBergen\b",   re.IGNORECASE), "AmerisourceBergen"),
    (re.compile(r"\bOwensMinnor\b",         re.IGNORECASE), "Owens & Minor"),
    (re.compile(r"\bMedlineIndustries\b",   re.IGNORECASE), "Medline Industries"),
]

# Characters that are OCR noise at the boundary of a company name
_STRAY_BOUNDARY = re.compile(r'^[\s"\'`\u201c\u201d\u2018\u2019,.:;|_-]+|[\s"\'`\u201c\u201d\u2018\u2019,.:;|_-]+$')


def normalize_text(text: str) -> str:
    """
    Light parser-level cleanup applied on top of extractor._normalize().
    Removes OCR noise that interferes with regex matching without altering
    document structure.
    """
    # Strip form-feed characters sometimes left by pdfplumber
    text = text.replace("\x0c", "\n")
    # Collapse runs of blank lines to a single blank line
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


# ── Company-name cleanup ──────────────────────────────────────────────────────

def _clean_company_name(name: str | None) -> str | None:
    """
    Strip OCR noise (stray quotes, punctuation) and apply known merged-word
    corrections.  Returns None if the cleaned name is too short to be useful.
    """
    if not name:
        return None
    # Remove stray boundary characters
    name = _STRAY_BOUNDARY.sub("", name)
    # Remove any remaining stray quote characters embedded in the name
    name = re.sub(r'[""\'`'']+', "", name)
    # Collapse whitespace
    name = re.sub(r"\s+", " ", name).strip()
    if not name or len(name) < 2:
        return None
    # Apply known word-merge corrections
    for pattern, replacement in _COMPANY_NAME_FIXES:
        name = pattern.sub(replacement, name)
    return name


# ── Shared skip helpers ───────────────────────────────────────────────────────

# Labels that indicate the following text is the CUSTOMER, not the vendor
_BILL_TO_LABELS = re.compile(
    r"^\s*(Bill(?:ed)?\s+To|Ship(?:ped)?\s+To|Sold\s+To|Customer|Attention|Attn)[:\s]*$",
    re.IGNORECASE,
)

_ADDRESS_LINE = re.compile(
    r"\b(Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Drive|Dr|Lane|Ln|"
    r"Suite|Ste|Floor|Fl|PO\s+Box|P\.O\.\s+Box)\b",
    re.IGNORECASE,
)
_PHONE_LINE   = re.compile(r"\(?\d{3}\)?[\s\-\.]\d{3}[\s\-\.]\d{4}")
_URL_EMAIL    = re.compile(r"(https?://|www\.|@\w)", re.IGNORECASE)
_DATE_LINE    = re.compile(r"\b\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}\b")
# Spelled-out dates: "March 12, 2026", "May 11, 2026 :", "March 12, 2026 1 of 1"
_DATE_LINE_NAMED = re.compile(
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\s+\d{1,2},?\s+\d{4}",
    re.IGNORECASE,
)
_DOLLAR_AMOUNT_LINE = re.compile(r"^\s*\$\s*[\d,]+(?:\.\d{1,2})?\s*:?\s*$")
_PURE_DIGITS  = re.compile(r"^\s*[\d\s,.\-]+\s*$")
# Multi-word label lines like "Date Page", "Amount Due By", "Invoice Number".
# Repeated 1-6 times so the whole line is consumed from ^ to $.
_SKIP_LABELS  = re.compile(
    r"^\s*(?:(?:Invoice|Bill|Receipt|Statement|Purchase\s+Order|PO|Date|Page|"
    r"Amount|Balance|Due|Total|Net|Tax|Sub(?:total)?|Number|No|By|"
    r"Fax|Tel|Phone|Email|From|To|Remit|Subject|Ref|Reference)"
    r"[:\s#]*){1,6}$",
    re.IGNORECASE,
)

_DATE_VALUE   = re.compile(r"^\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}$")
_COMMON_FALSE_POS = re.compile(
    r"^(Page|Date|Due|Number|Total|Tax|Net|Gross|Amount|Balance|Invoice|Bill)$",
    re.IGNORECASE,
)


def _is_skip_line(line: str) -> bool:
    line = line.strip()
    if not line or len(line) < 3:
        return True
    if _ADDRESS_LINE.search(line):
        return True
    if _PHONE_LINE.search(line):
        return True
    if _URL_EMAIL.search(line):
        return True
    if _DATE_LINE.search(line) and len(line) < 20:
        return True
    if _DATE_LINE_NAMED.search(line) and len(line) < 40:
        return True
    if _DOLLAR_AMOUNT_LINE.match(line):
        return True
    if _PURE_DIGITS.match(line):
        return True
    if _SKIP_LABELS.match(line):
        return True
    if len(line) > 80:  # Likely a run-on sentence / paragraph, not a name
        return True
    return False


# ── Company name ──────────────────────────────────────────────────────────────

def extract_company(page1_text: str, vendor_rule: VendorRule) -> str | None:
    """
    Return the vendor/company name.

    Layer 1: canonical_name from vendor rule (most reliable).
    Layer 2: Positional heuristic — scan the first ~20 lines of page 1.
    Layer 3: 'Remit To' / 'From:' / 'Distributed By' block anywhere on page 1.
    """
    # Layer 1 — registry canonical name
    if vendor_rule.canonical_name:
        return vendor_rule.canonical_name

    lines = page1_text.splitlines()

    # Layer 2 — scan the top of the first page
    bill_to_seen_at: int | None = None
    candidates: list[tuple[int, str]] = []

    for idx, raw_line in enumerate(lines[:20]):
        line = raw_line.strip()
        if not line:
            continue
        if _BILL_TO_LABELS.match(line):
            bill_to_seen_at = idx
            continue
        if _is_skip_line(line):
            continue
        # Skip lines within 3 lines after a bill-to/ship-to header
        if bill_to_seen_at is not None and idx - bill_to_seen_at <= 3:
            continue
        candidates.append((idx, line))

    if candidates:
        return _clean_company_name(candidates[0][1])

    # Layer 3 — look for remit-to / from / distributed-by block
    remit_block = re.search(
        r"(?:Remit\s+(?:To|Payment)|Pay\s+To|From|Distributed\s+By|Sold\s+By)"
        r"[:\s]+\n?\s*([^\n]{3,60})",
        page1_text,
        re.IGNORECASE,
    )
    if remit_block:
        candidate = remit_block.group(1).strip()
        if not _is_skip_line(candidate):
            return _clean_company_name(candidate)

    return None


# Keep old name as alias so existing callers don't break
extract_company_name = extract_company


# ── Invoice number ────────────────────────────────────────────────────────────

# Alphanumeric invoice-id pattern: 3–25 chars total, may contain - / .
_INV_VAL = r"[A-Z0-9][A-Z0-9\-\/\.]{2,24}"


def extract_invoice_number(all_text: str, vendor_rule: VendorRule) -> str | None:
    """
    Try each label in vendor_rule.invoice_labels and return the first valid match.

    Pass 1 — same line, no newline crossing.
              Uses `[ \\t:#]*` (not `[\\s:#]*`) so the pattern cannot jump to
              the next line and accidentally grab a date or unrelated token.
              Iterates ALL occurrences with re.finditer so earlier false matches
              (e.g. "INVOICE DATE") are skipped.

    Pass 2 — value on the next line.
              Captures the entire next-line content, then tries every token on
              that line in order — so date-first columns like "1/5/26 575193-00"
              correctly skip the date and return the invoice number.
    """
    for label in vendor_rule.invoice_labels:
        # Pass 1: same line — find every occurrence of the label, then scan ALL
        # tokens from end-of-label to end-of-line.  This handles layouts where
        # OCR artefacts sit between the label and the invoice value
        # (e.g. "MEMO DATE saa es = 7466905350").
        for m_label in re.finditer(label, all_text, re.IGNORECASE):
            line_end = all_text.find('\n', m_label.end())
            if line_end < 0:
                line_end = len(all_text)
            after_label = all_text[m_label.end():line_end]
            for tok in re.finditer(_INV_VAL, after_label, re.IGNORECASE):
                v = tok.group(0)
                if _valid_invoice_number(v):
                    return v

        # Pass 2: value on the next 1–3 lines.
        # Scans progressively further so that labels separated from their value
        # by blank lines or interleaved metadata (e.g. McKesson phone-number row)
        # are still resolved correctly.
        for lines_ahead in range(1, 4):
            line_skip = r"[^\r\n]*[\r\n]+" * lines_ahead
            p2 = label + line_skip + r"[ \t]*([^\r\n]+)"
            for m in re.finditer(p2, all_text, re.IGNORECASE):
                for tok in re.finditer(_INV_VAL, m.group(1), re.IGNORECASE):
                    v = tok.group(0)
                    if _valid_invoice_number(v):
                        return v

    return None


def _valid_invoice_number(value: str) -> bool:
    if _DATE_VALUE.match(value):
        return False
    if _COMMON_FALSE_POS.match(value):
        return False
    # Must contain at least one digit
    if not re.search(r"\d", value):
        return False
    # Pure-digit strings under 5 characters are almost always false positives:
    # phone area codes (855), address numbers (1940), suite numbers (508), years (2026).
    if re.match(r"^\d+$", value) and len(value) < 5:
        return False
    # Reject phone-number suffix segments: NNN-NNNN or NNNN-NNNN (e.g. "477-9800")
    if re.match(r"^\d{3,4}-\d{4}$", value):
        return False
    # Reject ZIP+4 codes: NNNNN-NNNN (e.g. "77477-4317")
    if re.match(r"^\d{5}-\d{4}$", value):
        return False
    # Reject 10-digit phone numbers with dot or dash separators: NNN.NNN.NNNN (e.g. "800.926.3161")
    if re.match(r"^\d{3}[\.\-]\d{3}[\.\-]\d{4}$", value):
        return False
    # Reject street address prefix tokens: digits followed by a cardinal direction (e.g. "1311W")
    if re.match(r"^\d+[NSEWnsew]$", value):
        return False
    return True


# ── Billing amount ─────────────────────────────────────────────────────────────

# Tier definitions: (tier_name, label_regex_list).
# Earlier tiers take priority — 'Balance Due' is more authoritative than 'Total'.
_AMOUNT_TIERS: list[tuple[str, list[str]]] = [
    ("Balance Due",      [r"Balance\s+Due"]),
    ("Amount Due",       [r"(?:Total\s+)?Amount\s+Due"]),
    ("Total Due",        [r"Total\s+Due"]),
    ("Credit Total",     [r"(?:Credit|REDIT)\s+Total"]),  # Cardinal Health credit memos; OCR sometimes drops leading C
    ("Settlement Amount",[r"Settlement\s+Amount"]),   # McKesson credit memos
    ("Grand Total",          [r"Grand\s+Total"]),
    ("Total Invoice Amount", [r"Total\s+Invoice\s+Amount"]),
    ("Invoice Total",        [r"Invoice\s+Total"]),
    ("Invoice Amount",       [r"Invoice\s+Amount"]),
    # 'Total' last — most generic; only take the last occurrence to avoid
    # picking up line-item subtotals.
    ("Total",         [
        r"(?<![Ss]ub)Total"
        r"(?!\s+(?:Tax|Freight|Shipping|Discount|Items|Qty|Units|Pages|Hours))"
    ]),
]

# Matches: $1,234.56  $1234.56  1,234  1234  (validation done in _format_amount)
# Allows flexible digit grouping to tolerate OCR spacing/comma noise.
_AMOUNT_VALUE = r"[\s:]*\$?\s*(\d[\d,]*(?:\.\d{1,2})?)"


def extract_billing_amount(
    pages: list[str],
    vendor_rule: VendorRule,
) -> tuple[str | None, str | None]:
    """
    Return (formatted_amount, tier_name) or (None, None).
    Searches the last page first (where totals usually appear), then falls back
    to scanning all pages.  Applies the amount-label priority in _AMOUNT_TIERS.
    """
    tiers = _build_tiers(vendor_rule)
    # Search last page first, then full scan to catch multi-page invoices
    search_order = list(reversed(pages)) + pages

    for tier_name, label_patterns in tiers:
        for page_text in search_order:
            for label in label_patterns:
                pattern = label + _AMOUNT_VALUE
                if tier_name in ("Total", "Grand Total", "Invoice Total"):
                    # For generic totals take the LAST match on the page to
                    # avoid picking up a line-item rather than the grand total.
                    matches = list(re.finditer(pattern, page_text, re.IGNORECASE))
                    if matches:
                        raw = matches[-1].group(1)
                        formatted = _format_amount(raw)
                        if formatted:
                            return formatted, tier_name
                else:
                    # Try same line first, then scan progressively further ahead
                    # (up to 5 lines) to handle layouts where the amount appears
                    # below the label with blank lines or description rows in between.
                    # Each `n` pattern skips exactly n lines then captures the first
                    # decimal amount on that line — earlier lines take priority.
                    multi_line_pats = [pattern]
                    for _n in range(1, 6):
                        multi_line_pats.append(
                            label
                            + r"(?:[^\n]*\n){" + str(_n) + r"}"
                            + r"[^\n]*?(\d[\d,]*\.\d{1,2})"
                        )
                    for pat in multi_line_pats:
                        m = re.search(pat, page_text, re.IGNORECASE)
                        if m:
                            raw = m.group(1)
                            formatted = _format_amount(raw)
                            if formatted:
                                return formatted, tier_name

    # ── ULINE: line-item sum when no labeled total found ──────────────────────
    if vendor_rule.canonical_name == "ULINE":
        result = _uline_lineitem_sum(pages)
        if result[0]:
            return result

    # ── Fallback: last explicit dollar amount on the last page ────────────────
    result = _extract_amount_fallback(pages)
    return result


def _build_tiers(vendor_rule: VendorRule) -> list[tuple[str, list[str]]]:
    if vendor_rule.amount_label_overrides:
        return [("Custom", vendor_rule.amount_label_overrides)]
    return _AMOUNT_TIERS


def _uline_lineitem_sum(pages: list[str]) -> tuple[str | None, str | None]:
    """
    Sum extended-price column amounts from ULINE invoices.
    ULINE invoices list extended prices as bare "NNN.NN" values (no $ sign,
    no comma grouping) at the END of each item description line.  OCR sometimes
    uses a comma as the decimal separator ("86,00"), which is normalised here.
    Only used when no labeled total was found.
    """
    # Match the last decimal price on a line (the extended-price column).
    # The amount must be preceded by start-of-line whitespace or a space/tab.
    # After the amount, only non-digit OCR noise is allowed to end of line
    # (handles "| ", "fl", "|}", "| |", etc. without enumerating every character).
    item_pat = re.compile(
        r"(?:^[ \t]*|[ \t])(\d{1,3}[.,]\d{2})(?:[^0-9\n]*)$",
        re.MULTILINE,
    )
    total = 0.0
    count = 0
    for page in pages:
        for m in item_pat.finditer(page):
            raw = m.group(1).replace(",", ".")   # normalise "86,00" → "86.00"
            try:
                val = float(raw)
            except ValueError:
                continue
            if val >= 5.0:
                total += val
                count += 1
    if total > 0.0 and count >= 2:
        return _format_amount(f"{total:.2f}"), "Line Items (sum)"
    return None, None


def _extract_amount_fallback(
    pages: list[str],
) -> tuple[str | None, str | None]:
    """
    Last resort when no labeled total is found.

    Scans ALL pages for explicit `$`-prefixed amounts (Pass 1) and bare
    comma-formatted currency like "11,041.48" (Pass 2), then returns the
    LARGEST value found.

    Taking the maximum — rather than the last amount on the last page — is
    intentional: invoice totals are always >= any individual line item, so the
    largest dollar figure is the safest fallback.  This correctly handles
    multi-page delivery logs (Sterling Express: last-page entries are $18–$65
    while the true total $21,940.00 appears on page 1).
    """
    dollar_pat = re.compile(r"\$\s*(\d[\d,]*(?:\.\d{1,2})?)")
    bare_pat   = re.compile(r"(?<!\d)(\d{1,3}(?:,\d{3})+\.\d{2})(?!\d)")

    best_val  = 0.0
    best_fmt  = None
    best_tier = None

    for page_text in pages:
        for pat, tier in ((dollar_pat, "Fallback ($)"), (bare_pat, "Fallback (bare)")):
            for m in pat.finditer(page_text):
                formatted = _format_amount(m.group(1))
                if formatted:
                    val = float(formatted[1:].replace(",", ""))
                    if val > best_val:
                        best_val  = val
                        best_fmt  = formatted
                        best_tier = tier

    return best_fmt, best_tier


def _format_amount(raw: str) -> str | None:
    """Validate and reformat a captured amount string."""
    # Validate comma grouping: first group 1–3 digits; each subsequent group exactly 3.
    # Rejects OCR garble like "13,2901" where a group has 4 digits.
    if ',' in raw:
        int_part = raw.split('.')[0]
        groups = int_part.split(',')
        if not (1 <= len(groups[0]) <= 3) or not all(len(g) == 3 for g in groups[1:]):
            return None
    clean = raw.replace(",", "")
    try:
        value = float(clean)
    except ValueError:
        return None
    if value <= 0 or value > 9_999_999:
        return None
    return f"${value:,.2f}"


# ── Main entry point ──────────────────────────────────────────────────────────

def parse_all_fields(extraction_result: dict, vendor_rule: VendorRule) -> ParsedFields:
    pages: list[str]  = extraction_result["pages"]
    all_text: str     = extraction_result["all_text"]
    page1: str        = pages[0] if pages else ""

    # Apply parser-level normalization on top of extractor normalization
    page1    = normalize_text(page1)
    all_text = normalize_text(all_text)
    pages    = [normalize_text(p) for p in pages]

    company  = extract_company(page1, vendor_rule)
    invoice  = extract_invoice_number(all_text, vendor_rule)
    amount, tier = extract_billing_amount(pages, vendor_rule)

    return ParsedFields(
        company=company,
        invoice_number=invoice,
        amount=amount,
        amount_tier=tier,
    )
