"""
Invoice PDF Processor
=====================
Reads PDFs from input/, extracts company name / invoice number / billing amount,
and renames each file to: [Company Name], [Invoice Number], [$Billing Amount].pdf

Low-confidence files are moved to needs_review/ instead of being renamed.

Usage:
    python main.py

Configuration:
    Edit config.py to change paths, confidence threshold, DRY_RUN, etc.
"""
from __future__ import annotations

import logging
import logging.handlers
import re
import shutil
import sys
import traceback
from datetime import date
from pathlib import Path

import config
from processor.confidence import score_confidence
from processor.extractor import extract_text, extract_with_ocr_secondary
from processor.parser import ParsedFields, extract_billing_amount, parse_all_fields
from processor.renamer import build_filename, resolve_collision
from processor.vendor_rules import VENDOR_REGISTRY, identify_vendor


# ── Logging setup ─────────────────────────────────────────────────────────────

def _setup_logging() -> logging.Logger:
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)

    log_file = config.LOG_DIR / f"processor_{date.today().isoformat()}.log"

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)-7s [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.handlers.RotatingFileHandler(
        log_file, maxBytes=5 * 1024 * 1024, backupCount=7, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(file_handler)
    root.addHandler(console_handler)

    return logging.getLogger("main")


# ── Ensure directories exist ──────────────────────────────────────────────────

def _ensure_dirs() -> None:
    for d in (config.INPUT_DIR, config.OUTPUT_DIR, config.NEEDS_REVIEW_DIR, config.LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ── Move / copy helper (respects DRY_RUN) ────────────────────────────────────

def _move(src: Path, dest_dir: Path, filename: str, log: logging.Logger) -> Path:
    safe_name = resolve_collision(dest_dir, filename)
    dest = dest_dir / safe_name
    if config.DRY_RUN:
        log.info("DRY RUN — would move: %s  ->  %s", src.name, dest)
    else:
        shutil.move(str(src), str(dest))
        log.info("Moved: %s  ->  %s", src.name, dest)
    return dest


# ── Debug text dump ───────────────────────────────────────────────────────────

def _save_debug_txt(
    pdf_path: Path,
    extraction: dict,
    fields,
    conf: float,
    log: logging.Logger,
) -> None:
    """Write a .txt sidecar to needs_review/ so the extracted OCR text is
    inspectable without opening the original PDF."""
    if config.DRY_RUN:
        return
    debug_name = f"DEBUG_{pdf_path.stem}.txt"
    debug_path = config.NEEDS_REVIEW_DIR / debug_name
    try:
        lines = [
            f"=== DEBUG: {pdf_path.name} ===",
            f"Confidence : {conf:.2f}  (threshold: {config.CONFIDENCE_THRESHOLD})",
            f"Method     : {extraction['method']}",
            f"Company    : {fields.company!r}",
            f"Invoice #  : {fields.invoice_number!r}",
            f"Amount     : {fields.amount!r}  (tier: {fields.amount_tier!r})",
            "",
            "=== EXTRACTED TEXT ===",
            extraction["all_text"],
        ]
        debug_path.write_text("\n".join(lines), encoding="utf-8")
        log.debug("  Debug text saved: %s", debug_name)
    except Exception as exc:
        log.warning("  Could not save debug txt: %s", exc)


# ── Canonical name boost ──────────────────────────────────────────────────────

def _used_canonical_name(fields, vendor_rule) -> bool:
    """True if the company came from the vendor registry (not heuristic)."""
    return bool(vendor_rule.canonical_name) and fields.company == vendor_rule.canonical_name


# ── Process a single PDF ──────────────────────────────────────────────────────

def process_pdf(pdf_path: Path, log: logging.Logger) -> str:
    """
    Returns one of: "success", "needs_review", "error"
    """
    log.info("Processing: %s", pdf_path.name)

    # 1. Extract text
    extraction = extract_text(pdf_path)
    method = extraction["method"]
    log.debug("  Extraction method: %s, chars: %d", method, len(extraction["all_text"]))

    # 2. Identify vendor
    vendor_rule = identify_vendor(extraction["all_text"])
    if vendor_rule.canonical_name:
        log.debug("  Vendor matched: %s", vendor_rule.canonical_name)
    else:
        log.debug("  Vendor: default (no registry match)")

    # 3. Parse fields
    fields = parse_all_fields(extraction, vendor_rule)

    # 3b. Secondary high-resolution OCR pass when any required field is still
    #     missing, or when the amount is a partial line-item sum (PSM6 columnar
    #     mode may recover prices that PSM3 missed on multi-line descriptions).
    _needs_secondary = (
        fields.amount is None
        or fields.invoice_number is None
        or fields.amount_tier == "Line Items (sum)"
    )
    if _needs_secondary and extraction["method"] == "ocr":
        log.debug(
            "  Missing fields after primary OCR — trying %d DPI PSM6 secondary pass",
            config.OCR_DPI_SECONDARY,
        )
        try:
            secondary = extract_with_ocr_secondary(pdf_path)
            sec_fields = parse_all_fields(secondary, vendor_rule)
            recovered = []
            if sec_fields.invoice_number and not fields.invoice_number:
                recovered.append(f"invoice={sec_fields.invoice_number}")
            if sec_fields.amount and not fields.amount:
                recovered.append(f"amount={sec_fields.amount} (via {sec_fields.amount_tier})")
            # For line-item sums, always prefer the secondary result — 600 DPI
            # PSM6 captures more column items, so its sum is more complete.
            primary_is_partial_sum = (fields.amount_tier == "Line Items (sum)")
            if primary_is_partial_sum and sec_fields.amount:
                use_amount = sec_fields.amount
                use_tier = sec_fields.amount_tier
                recovered.append(
                    f"amount updated from partial sum to {sec_fields.amount} (via {sec_fields.amount_tier})"
                )
            else:
                use_amount = fields.amount or sec_fields.amount
                use_tier = fields.amount_tier or sec_fields.amount_tier

            if recovered:
                log.info("  Secondary OCR recovered: %s", ", ".join(recovered))
                fields = ParsedFields(
                    company=fields.company or sec_fields.company,
                    invoice_number=fields.invoice_number or sec_fields.invoice_number,
                    amount=use_amount,
                    amount_tier=use_tier,
                )
        except Exception as exc:
            log.warning("  Secondary OCR pass failed: %s", exc)

    # 3c. Cardinal Health filename fallback — invoice number is printed in the
    #     top-right header box which primary OCR often misses at 450 DPI.
    #     Secondary PSM6 normally recovers it; this catches the rare case where
    #     both OCR passes fail.  Cardinal Health invoice numbers are exactly 10
    #     digits and are embedded in the filename by the ScanSnap workflow.
    if fields.invoice_number is None and vendor_rule.canonical_name == "Cardinal Health":
        fn_match = re.search(r"(?<!\d)(\d{10})(?!\d)", pdf_path.stem)
        if fn_match:
            log.info(
                "  Cardinal Health filename fallback — invoice: %s", fn_match.group(1)
            )
            fields = ParsedFields(
                company=fields.company,
                invoice_number=fn_match.group(1),
                amount=fields.amount,
                amount_tier=fields.amount_tier,
            )

    log.info(
        "  Extracted — company=%r  invoice=%r  amount=%r (via %s)",
        fields.company, fields.invoice_number, fields.amount, fields.amount_tier,
    )

    # 4. Confidence score
    conf = score_confidence(fields, method)
    # Boost: canonical name is more reliable than a heuristic extraction
    if _used_canonical_name(fields, vendor_rule):
        conf = min(1.0, conf + 0.10)
    log.info("  Confidence: %.2f (threshold: %.2f)", conf, config.CONFIDENCE_THRESHOLD)

    # 5. Route the file
    all_present = all([fields.company, fields.invoice_number, fields.amount])

    if conf >= config.CONFIDENCE_THRESHOLD and all_present:
        filename = build_filename(
            fields.company,       # type: ignore[arg-type]
            fields.invoice_number,  # type: ignore[arg-type]
            fields.amount,        # type: ignore[arg-type]
        )
        _move(pdf_path, config.OUTPUT_DIR, filename, log)
        return "success"
    else:
        missing = [
            f for f, v in [
                ("company", fields.company),
                ("invoice_number", fields.invoice_number),
                ("amount", fields.amount),
            ]
            if not v
        ]
        reason = f"conf={conf:.2f}" + (f", missing={missing}" if missing else "")
        log.warning("  LOW CONFIDENCE (%s) — routing to needs_review/", reason)
        nr_name = f"NEEDS_REVIEW_{pdf_path.stem}_conf{conf:.2f}.pdf"
        _move(pdf_path, config.NEEDS_REVIEW_DIR, nr_name, log)
        _save_debug_txt(pdf_path, extraction, fields, conf, log)
        return "needs_review"


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    log = _setup_logging()
    _ensure_dirs()

    if config.DRY_RUN:
        log.info("=== DRY RUN MODE — no files will be moved ===")

    pdf_files = sorted(config.INPUT_DIR.glob("*.pdf"))
    if not pdf_files:
        log.info("No PDF files found in %s", config.INPUT_DIR)
        return

    log.info("Found %d PDF file(s) to process", len(pdf_files))

    totals = {"success": 0, "needs_review": 0, "error": 0}

    for pdf_path in pdf_files:
        try:
            outcome = process_pdf(pdf_path, log)
            totals[outcome] += 1
        except Exception:
            log.error(
                "UNHANDLED ERROR processing %s:\n%s",
                pdf_path.name, traceback.format_exc(),
            )
            # Copy (not move) to needs_review so original is preserved
            error_name = f"ERROR_{pdf_path.name}"
            if not config.DRY_RUN:
                safe_name = resolve_collision(config.NEEDS_REVIEW_DIR, error_name)
                shutil.copy2(str(pdf_path), str(config.NEEDS_REVIEW_DIR / safe_name))
                log.error("  Copied to needs_review/ as %s", safe_name)
            totals["error"] += 1

    log.info(
        "\n--- SUMMARY ---\n"
        "  Total processed : %d\n"
        "  Successes       : %d\n"
        "  Needs review    : %d\n"
        "  Errors          : %d",
        sum(totals.values()), totals["success"], totals["needs_review"], totals["error"],
    )


if __name__ == "__main__":
    main()
