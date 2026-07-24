"""
Confidence scoring — determines whether a processed invoice goes to output/ or needs_review/.
"""
from __future__ import annotations

import re

from processor.parser import ParsedFields


def score_confidence(fields: ParsedFields, extraction_method: str) -> float:
    """
    Return a float 0.0–1.0 representing extraction confidence.
    Max attainable score is 1.00.
    """
    score = 0.0

    # ── Positive contributions ────────────────────────────────────────────────
    if fields.company:
        # Heuristic extract = 0.30; canonical (registry) name would already be
        # set in the vendor rule — we can't distinguish here, so always add 0.30.
        # The caller can boost to 0.40 if canonical was used (see main.py).
        score += 0.30

    if fields.invoice_number:
        score += 0.35

    if fields.amount:
        # Slightly lower contribution when amount came from the fallback heuristic
        # rather than a recognized label (the tier name is set by extract_billing_amount).
        score += 0.20 if (fields.amount_tier or "").startswith("Fallback") else 0.25

    # ── Penalties ─────────────────────────────────────────────────────────────
    if extraction_method == "ocr":
        score -= 0.10

    if fields.company:
        name_len = len(fields.company.strip())
        if name_len < 3 or name_len > 60:
            score -= 0.10

    if fields.invoice_number:
        # Looks like a date: 01/15/2024 or 01-15-2024
        if re.match(r"^\d{1,2}[/\-]\d{1,2}[/\-]\d{2,4}$", fields.invoice_number):
            score -= 0.15

    if fields.amount:
        # Amount is zero — almost certainly a parse error
        if fields.amount in ("$0.00", "$0"):
            score -= 0.20

    return max(0.0, min(1.0, score))
