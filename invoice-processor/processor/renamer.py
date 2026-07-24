"""
Filename construction, sanitization, and collision avoidance.
"""
from __future__ import annotations

import re
from pathlib import Path


# Characters not allowed in Windows filenames
_ILLEGAL = re.compile(r'[\\/:*?"<>|]')

# Maximum total filename length (not path) — Windows safe limit
_MAX_FILENAME_LEN = 200


def sanitize_for_filename(s: str) -> str:
    """Remove/replace characters that are illegal in Windows filenames."""
    s = _ILLEGAL.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def build_filename(company: str, invoice_number: str, amount: str) -> str:
    """
    Build the target filename from the three extracted fields.
    Format: [Company Name], [Invoice Number], [$Billing Amount].pdf

    Truncates company name if the total filename would exceed _MAX_FILENAME_LEN.
    """
    c = sanitize_for_filename(company)
    i = sanitize_for_filename(invoice_number)
    a = sanitize_for_filename(amount)

    # Base: "Company, InvNum, $Amount.pdf"
    base = f"{c}, {i}, {a}.pdf"

    if len(base) > _MAX_FILENAME_LEN:
        # Trim the company name to make it fit
        overhead = len(f", {i}, {a}.pdf")
        max_company = _MAX_FILENAME_LEN - overhead
        c = c[:max_company].rstrip()
        base = f"{c}, {i}, {a}.pdf"

    return base


def resolve_collision(dest_dir: Path, filename: str) -> str:
    """
    If `filename` already exists in `dest_dir`, append _2, _3, … until free.
    Returns the (possibly modified) safe filename.
    """
    target = dest_dir / filename
    if not target.exists():
        return filename

    stem = Path(filename).stem
    suffix = Path(filename).suffix
    counter = 2
    while True:
        candidate = f"{stem}_{counter}{suffix}"
        if not (dest_dir / candidate).exists():
            return candidate
        counter += 1
