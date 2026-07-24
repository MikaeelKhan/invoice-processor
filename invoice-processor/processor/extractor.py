"""
PDF text extraction — pdfplumber first, OCR fallback for image-based PDFs.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TypedDict

import config

log = logging.getLogger(__name__)


class ExtractionResult(TypedDict):
    pages: list[str]       # Per-page text (first page = index 0)
    all_text: str          # All pages joined with PAGE_BREAK sentinel
    method: str            # "pdfplumber" or "ocr"


PAGE_BREAK = "\n--- PAGE BREAK ---\n"

# Terms that should appear in a correctly-oriented invoice.
# Used to score OCR output quality when choosing between rotation candidates.
_INVOICE_TERMS = re.compile(
    r"\b(invoice|total|amount|cardinal|health|mckesson|medical|progressive|sterling|"
    r"due|balance|date|number|payment|please|quantity|price|order|account|"
    r"customer|ship|bill|remit|pay)\b",
    re.IGNORECASE,
)


def _invoice_text_score(text: str) -> int:
    """Count recognizable invoice/vendor terms in OCR text.
    Higher = text is more likely to be correctly oriented."""
    return len(_INVOICE_TERMS.findall(text))


def _normalize(text: str) -> str:
    """Strip artefacts common in pdfplumber/OCR output."""
    text = text.replace("\x00", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Normalize unicode punctuation to ASCII equivalents
    for src, dst in (
        ("\u2018", "'"), ("\u2019", "'"),   # smart single quotes
        ("\u201c", '"'), ("\u201d", '"'),   # smart double quotes
        ("\u2013", "-"), ("\u2014", "-"),   # en-dash, em-dash
        ("\u2022", "-"), ("\u00b7", "-"),   # bullet points
        ("\u00a0", " "),                    # non-breaking space
        ("\ufb01", "fi"), ("\ufb02", "fl"), # ligatures common in print PDFs
    ):
        text = text.replace(src, dst)
    text = re.sub(r" {2,}", " ", text)
    return text


def extract_with_pdfplumber(pdf_path: Path) -> ExtractionResult:
    import pdfplumber  # deferred so import error is caught gracefully

    pages: list[str] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            raw = page.extract_text(layout=True) or ""
            pages.append(_normalize(raw))

    all_text = PAGE_BREAK.join(pages)
    log.debug(
        "pdfplumber extracted %d page(s), %d chars from %s",
        len(pages), len(all_text), pdf_path.name,
    )
    return {"pages": pages, "all_text": all_text, "method": "pdfplumber"}


def _correct_rotation(img, pdf_name: str, page_num: int) -> tuple:
    """Use Tesseract OSD to detect page rotation.
    Returns (corrected_image, applied_angle_degrees)."""
    import pytesseract
    try:
        osd = pytesseract.image_to_osd(img, output_type=pytesseract.Output.DICT)
        angle = osd.get("rotate", 0)
        if angle != 0:
            log.info(
                "Page %d of %s is rotated %d° — correcting before OCR",
                page_num + 1, pdf_name, angle,
            )
            return img.rotate(angle, expand=True), angle
    except Exception as exc:
        log.debug("OSD failed on page %d of %s: %s", page_num + 1, pdf_name, exc)
    return img, 0


def extract_with_ocr(pdf_path: Path) -> ExtractionResult:
    import pytesseract
    from pdf2image import convert_from_path

    if config.TESSERACT_PATH:
        pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_PATH

    convert_kwargs: dict = {"dpi": config.OCR_DPI, "first_page": 1}
    if config.POPPLER_PATH:
        convert_kwargs["poppler_path"] = config.POPPLER_PATH

    # Only convert the first MAX_PAGES_OCR pages for performance
    convert_kwargs["last_page"] = config.MAX_PAGES_OCR

    images = convert_from_path(str(pdf_path), **convert_kwargs)

    pages: list[str] = []
    for i, img in enumerate(images):
        corrected, applied_angle = _correct_rotation(img, pdf_path.name, i)
        raw = pytesseract.image_to_string(corrected, lang="eng") or ""

        # If OCR output still looks garbled (score < 3 recognizable invoice terms),
        # try all remaining rotation angles and keep whichever scores highest.
        # This handles cases where OSD misidentifies the rotation (e.g. reports 270°
        # when the true fix is 180°) and when pdf2image already corrects for PDF
        # metadata rotation so the original 0° orientation is actually the best.
        if _invoice_text_score(raw) < 3:
            for angle in [0, 90, 180, 270]:
                if angle == applied_angle:
                    continue  # already tried this rotation
                rotated = img if angle == 0 else img.rotate(angle, expand=True)
                candidate = pytesseract.image_to_string(rotated, lang="eng") or ""
                if _invoice_text_score(candidate) > _invoice_text_score(raw):
                    log.info(
                        "Page %d of %s: rotation %d° improves readability — using it",
                        i + 1, pdf_path.name, angle,
                    )
                    raw = candidate

        pages.append(_normalize(raw))

    all_text = PAGE_BREAK.join(pages)
    log.debug(
        "OCR extracted %d page(s), %d chars from %s",
        len(pages), len(all_text), pdf_path.name,
    )
    return {"pages": pages, "all_text": all_text, "method": "ocr"}


def extract_with_ocr_secondary(pdf_path: Path, dpi: int | None = None) -> ExtractionResult:
    """
    High-resolution secondary OCR pass using Tesseract PSM 6 (uniform block).
    Recovers amounts from payment stubs and small-print areas that standard
    DPI / PSM 3 may garble.  Tries all four rotation angles and keeps the
    orientation with the highest _invoice_text_score.
    """
    import pytesseract
    from pdf2image import convert_from_path

    if config.TESSERACT_PATH:
        pytesseract.pytesseract.tesseract_cmd = config.TESSERACT_PATH

    target_dpi = dpi or config.OCR_DPI_SECONDARY
    convert_kwargs: dict = {"dpi": target_dpi, "first_page": 1}
    if config.POPPLER_PATH:
        convert_kwargs["poppler_path"] = config.POPPLER_PATH
    convert_kwargs["last_page"] = config.MAX_PAGES_OCR

    images = convert_from_path(str(pdf_path), **convert_kwargs)

    custom_config = r"--oem 3 --psm 6"
    pages: list[str] = []
    for i, img in enumerate(images):
        best_raw = pytesseract.image_to_string(img, lang="eng", config=custom_config) or ""
        best_score = _invoice_text_score(best_raw)
        for angle in [90, 180, 270]:
            rotated = img.rotate(angle, expand=True)
            candidate = pytesseract.image_to_string(rotated, lang="eng", config=custom_config) or ""
            score = _invoice_text_score(candidate)
            if score > best_score:
                best_raw = candidate
                best_score = score
        pages.append(_normalize(best_raw))

    all_text = PAGE_BREAK.join(pages)
    log.debug(
        "Secondary OCR (%d DPI PSM6) extracted %d page(s), %d chars from %s",
        target_dpi, len(pages), len(all_text), pdf_path.name,
    )
    return {"pages": pages, "all_text": all_text, "method": "ocr"}


def _meaningful_chars(text: str) -> int:
    """Return the number of non-whitespace chars after stripping PAGE_BREAK markers."""
    return len(text.replace(PAGE_BREAK, "").strip())


def extract_text(pdf_path: Path) -> ExtractionResult:
    """
    Public entry point.
    Tries pdfplumber; falls back to OCR if meaningful text is too sparse.
    PAGE_BREAK sentinels are excluded from the character count so that
    image-only PDFs (which produce only page-break markers) always trigger OCR.
    """
    try:
        result = extract_with_pdfplumber(pdf_path)
        n = _meaningful_chars(result["all_text"])
        if n >= config.MIN_TEXT_CHARS:
            log.info("Extraction method: pdfplumber (%d chars)", len(result["all_text"]))
            return result
        log.info(
            "pdfplumber yielded only %d chars — falling back to OCR", n,
        )
    except Exception as exc:
        log.warning("pdfplumber failed (%s) — trying OCR", exc)

    try:
        result = extract_with_ocr(pdf_path)
        log.info("Extraction method: OCR (%d chars)", len(result["all_text"]))
        return result
    except pytesseract.TesseractNotFoundError:
        raise RuntimeError(
            "Tesseract is not installed or not on PATH. "
            "Install from https://github.com/UB-Mannheim/tesseract/wiki "
            "and set TESSERACT_PATH in config.py if needed."
        )
    except Exception as exc:
        raise RuntimeError(f"Both pdfplumber and OCR failed: {exc}") from exc


# Lazy import guard for pytesseract used in the except clause above
try:
    import pytesseract
except ImportError:
    pytesseract = None  # type: ignore[assignment]
