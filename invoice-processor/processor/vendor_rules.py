"""
Vendor registry — add vendor-specific extraction rules here.

To add a new vendor:
  1. Add a new entry to VENDOR_REGISTRY (key = any unique slug).
  2. Set canonical_name to the exact string you want in the filename.
  3. Set identifier_patterns to regex(es) that appear in that vendor's invoices.
  4. Set invoice_labels to the label(s) that precede the invoice number on that vendor's invoices.
  5. Leave amount_label_overrides as None unless the vendor uses non-standard amount labels.

No other files need to change.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class VendorRule:
    canonical_name: str
    """Exact company name for the filename.  Empty string = extract from text."""

    identifier_patterns: list[str]
    """Regex patterns that uniquely identify this vendor's invoices."""

    invoice_labels: list[str]
    """Ordered list of regex label patterns to search for the invoice number."""

    amount_label_overrides: list[str] | None
    """
    If set, replaces the default amount-label priority list for this vendor.
    Each entry is a regex label string (without the value capture group).
    """

    notes: str = ""
    """Human-readable notes for maintainers."""


# ── Registry ──────────────────────────────────────────────────────────────────
# Keys are arbitrary slugs; order matters — first match wins.
VENDOR_REGISTRY: dict[str, VendorRule] = {

    # ── McKesson Medical-Surgical ─────────────────────────────────────────────
    # Must come before mckesson_specialty so "McKesson Medical" text routes here.
    "mckesson_medical": VendorRule(
        canonical_name="McKesson Medical-Surgical",
        identifier_patterns=[
            r"McKesson\s+Medical[\-\s]?Surgical",
            r"McKesson\s+Medical",
            r"MMSEIPPD",   # packing-slip footer marker "MMSEIPPD15"
        ],
        invoice_labels=[
            r"Invoice\s+Number",
            r"Invoice\s*#",
            r"Document\s+Number",
        ],
        amount_label_overrides=[
            r"Invoice\s+Amount",
            r"Total\s+Invoice\s+Amount",
        ],
        notes="Medical-Surgical distribution. Uses 'Invoice Number' label. "
              "Amount appears as 'Invoice Amount' in right-column header block.",
    ),

    # ── McKesson Specialty ────────────────────────────────────────────────────
    "mckesson_specialty": VendorRule(
        canonical_name="McKesson Specialty Care Distribution",
        identifier_patterns=[
            r"McKesson\s+Speciali?ty",  # covers both "Specialty" and OCR typo "Speciality"
        ],
        invoice_labels=[
            r"Billing\s+No\.?",   # matches "Billing No." and "Billing No" (OCR may drop period)
            r"Billing\s+Number",  # spelled-out variant
        ],
        amount_label_overrides=[
            r"Settlement\s+Amount",       # credit memos (rebate settlements)
            r"Total\s+Invoice\s+Amount",
            r"Invoice\s+Amount",
            # Payment stub net line: "NET 90 NET PAYABLE BY 06-18-2026 13,290.83"
            # Must appear before fallback so the NET (not GROSS) amount is captured.
            r"NET\s+\d+\s+NET\s+PAYABLE\s+BY\s+\S+",
        ],
        notes="Specialty Care distribution. Uses 'Billing No.' as invoice identifier. "
              "Credit memos use 'Settlement Amount' for the payable total.",
    ),

    # ── BE Pharmaceuticals ────────────────────────────────────────────────────
    # Must come BEFORE cardinal_health: Cardinal Health 3PL can appear in the
    # "Distributed By" block of BE Pharma invoices and would otherwise win.
    "be_pharmaceuticals": VendorRule(
        canonical_name="BE Pharmaceuticals Inc",
        identifier_patterns=[
            r"BE\s+Pharmaceuticals",
        ],
        invoice_labels=[
            r"Invoice\s*#",
            r"Invoice\b",
        ],
        amount_label_overrides=None,
        notes="Specialty pharma manufacturer distributed via Cardinal Health 3PL. "
              "'Invoice NNN' label; amount found via $ fallback.",
    ),

    # ── Cardinal Health ───────────────────────────────────────────────────────
    "cardinal_health": VendorRule(
        canonical_name="Cardinal Health",
        identifier_patterns=[
            r"Cardinal\s*Health",
            r"CARDINAL\s*HEALTH",
        ],
        invoice_labels=[
            r"INVOICE\b",       # standard invoices: "INVOICE 7466172315"
            r"CR\s*MEMO\b",     # credit memos: "CR MEMO 7466905350"
            r"MEMO\s+DATE\b",   # garbled CR memo header: "MEMO DATE ... 7466905350"
        ],
        amount_label_overrides=None,
        notes="Scanned invoices via ScanSnap. Uses bare INVOICE label; amount "
              "is the last comma-formatted number in the line-item table (no $ sign). "
              "Credit memos use 'CR MEMO' as document identifier and 'Credit Total' as amount label.",
    ),

    # ── Progressive Medical ───────────────────────────────────────────────────
    "progressive_medical": VendorRule(
        canonical_name="Progressive Medical, Inc.",
        identifier_patterns=[
            r"Progressive\s+Medical",
        ],
        invoice_labels=[
            r"Invoice\s*#",
            r"Invoice\s+Number",
        ],
        amount_label_overrides=None,  # general "Total" tier matches correctly
        notes="Invoice # is a column header; value appears as second token on data row "
              "(first token is the invoice date).",
    ),

    # ── Sterling Express Services ─────────────────────────────────────────────
    "sterling_express": VendorRule(
        canonical_name="Sterling Express Services, Inc.",
        identifier_patterns=[
            r"Sterling\s+Express",
        ],
        invoice_labels=[
            r"Invoice\s+Number",
            r"Invoice\s*No\.?",
            r"Invoice\s*#",
            r"Sterling\s+Express\s+Services",  # payment stub: company name precedes invoice# on next line
        ],
        amount_label_overrides=[
            r"Invoice\s+Amount",
            r"Total\s+Invoice\s+Amount",
        ],
        notes="Invoice number and amount appear in a top-right summary box. "
              "Payment stub footer also has company name above the invoice# line.",
    ),

    # ── Prodigy Health ───────────────────────────────────────────────────────
    "prodigy_health": VendorRule(
        canonical_name="Prodigy Health",
        identifier_patterns=[
            r"Prodigy\s+Health",
        ],
        invoice_labels=[
            r"Invoice\s+Number",
            r"Invoice\s*#",
            r"Invoice\s*No\.?",
        ],
        amount_label_overrides=None,
        notes="Healthcare distributor. Invoice Number label; Balance Due tier covers total.",
    ),

    # ── ULINE ────────────────────────────────────────────────────────────────
    "uline": VendorRule(
        canonical_name="ULINE",
        identifier_patterns=[
            r"uline\.com",
            r"\bULINE\b",
        ],
        invoice_labels=[
            r"INVOICE\s*#",
            r"Invoice\s*#",
            r"Invoice\s*No\.?",
        ],
        amount_label_overrides=None,
        notes="Office/packaging supplies. Invoice number appears on duplicate invoice slip.",
    ),

    # ── Add more vendors below this line ─────────────────────────────────────
    # Example template:
    # "acme_corp": VendorRule(
    #     canonical_name="ACME Corp",
    #     identifier_patterns=[r"ACME\s+Corporation", r"ACME\s+Corp"],
    #     invoice_labels=[r"PO\s+Number", r"Order\s+#"],
    #     amount_label_overrides=None,
    #     notes="Uses PO Number as invoice identifier.",
    # ),

    # ── Default (must stay last) ──────────────────────────────────────────────
    "default": VendorRule(
        canonical_name="",
        identifier_patterns=[],
        invoice_labels=[
            # Specific patterns first (least ambiguous)
            r"Invoice\s*#",
            r"Invoice\s*No\.?",
            r"Invoice\s*Number",
            r"Inv\.?\s*No\.?",
            r"Inv\.?\s*#",
            # Alternative invoice identifiers used by many vendors
            r"Bill(?:ing)?\s*No\.?",
            r"Bill(?:ing)?\s*#",
            r"Bill(?:ing)?\s*Number",
            r"Statement\s*No\.?",
            r"Statement\s*#",
            r"Reference\s*No\.?",
            r"Ref\.?\s*No\.?",
            r"Ref\.?\s*#",
            r"Order\s*No\.?",
            r"Order\s*#",
            # Bare "Invoice" as a last resort — catches "INVOICE 7466172315"
            # Must come last because it would otherwise shadow the specific labels above.
            r"Invoice\b",
        ],
        amount_label_overrides=None,
        notes="Generic fallback used when no specific vendor is matched.",
    ),
}


# Label that introduces a distributor/3PL block — vendor names on subsequent
# lines are NOT the issuing company and should not drive vendor identification.
_DIST_BY_RE = re.compile(
    r"(?:Distributed|Shipped|Fulfilled|Warehoused|Managed)\s+(?:By|Through|From)\b",
    re.IGNORECASE,
)


def _distributor_line_indices(text: str) -> frozenset[int]:
    """
    Return the set of line indices (0-based) that belong to a 'Distributed By'
    block: the header line itself plus the next 4 lines.
    """
    indices: set[int] = set()
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if _DIST_BY_RE.search(line):
            for j in range(i, min(i + 5, len(lines))):
                indices.add(j)
    return frozenset(indices)


def identify_vendor(text: str) -> VendorRule:
    """
    Return the first VendorRule whose identifier_patterns match the text.
    Matches that fall inside a 'Distributed By / Through' block are skipped
    so that a 3PL distributor is not mistaken for the actual invoice issuer.
    Falls back to the 'default' rule if nothing matches.
    """
    dist_lines = _distributor_line_indices(text)

    for key, rule in VENDOR_REGISTRY.items():
        if key == "default":
            continue
        for pattern in rule.identifier_patterns:
            for m in re.finditer(pattern, text, re.IGNORECASE):
                match_line = text[: m.start()].count("\n")
                if match_line in dist_lines:
                    continue   # this occurrence is a distributor mention — skip
                return rule
    return VENDOR_REGISTRY["default"]
