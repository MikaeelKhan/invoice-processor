"""
Global configuration for invoice-processor.
Edit this file to change paths, thresholds, and OCR settings.
"""
import shutil
from pathlib import Path

# ── Directories ──────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent

INPUT_DIR        = BASE_DIR / "input"
OUTPUT_DIR       = BASE_DIR / "output"
NEEDS_REVIEW_DIR = BASE_DIR / "needs_review"
LOG_DIR          = BASE_DIR / "logs"

# ── Confidence ────────────────────────────────────────────────────────────────
# Files scoring below this threshold are moved to needs_review/
CONFIDENCE_THRESHOLD: float = 0.60

# ── OCR Settings ─────────────────────────────────────────────────────────────
OCR_DPI: int = 450
# Secondary OCR pass DPI — used when primary extraction misses the amount.
# Higher DPI + uniform-block PSM recovers small-print payment stubs.
OCR_DPI_SECONDARY: int = 600
# Maximum pages to convert to images for OCR (performance guard)
MAX_PAGES_OCR: int = 3
# Minimum characters from pdfplumber before OCR fallback is triggered
MIN_TEXT_CHARS: int = 50

# ── System tool paths (set if not on PATH) ───────────────────────────────────
# Leave as None if tesseract/poppler are already on your system PATH.
# Otherwise set an absolute path, e.g.:
#   Windows: r"C:\Program Files\Tesseract-OCR\tesseract.exe"
#   macOS (Homebrew): "/opt/homebrew/bin/tesseract"
TESSERACT_PATH: str | None = shutil.which("tesseract")

# Poppler is only required on Windows (macOS/Linux typically have it on PATH
# via the poppler-utils package). Set an absolute path to poppler's bin/ dir
# if pdf2image can't find it automatically, e.g.:
#   r"C:\tools\poppler\bin"
POPPLER_PATH: str | None = None

# ── Behaviour ────────────────────────────────────────────────────────────────
# Set True to log what WOULD happen without moving any files
DRY_RUN: bool = False
