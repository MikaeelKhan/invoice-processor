# invoice-processor

A Python pipeline that reads scanned/digital vendor invoice PDFs, extracts the
company name, invoice number, and billing amount, and renames each file to
`Company Name, Invoice Number, $Amount.pdf`. Files the pipeline isn't
confident about are routed to a `needs_review/` folder instead of being
silently mis-named.

Built to replace a manual, multi-hours-a-week invoice-sorting workflow with
an automated pipeline that only asks for human review on the files that
actually need it.

> **Note on sample data:** the invoices in `input/` are synthetic
> (`scripts/make_sample_invoices.py`) — fake vendors, fake numbers — so the
> pipeline is fully runnable without any real financial data. This repo
> intentionally never includes real processed invoices.

## Why it's not just "extract and rename"

A naive version of this reads text off a PDF and regexes out a dollar
amount. Two things break that immediately in practice:

- **Not every PDF has a text layer.** Scanned invoices are often just images
  wrapped in a PDF. Pulling `""` from `pdfplumber` and calling it done
  silently produces garbage filenames.
- **"The total" is ambiguous.** A single invoice can have a subtotal, a
  tax line, a previous balance, a payment, and a grand total all on one
  page — grabbing the first dollar amount on the page is wrong more often
  than it's right.

So the pipeline is built around two ideas: **fall back intelligently when
extraction is uncertain**, and **never guess silently** — score every
result and only auto-file the ones that clear a threshold.

## Pipeline

```
PDF → extract_text (pdfplumber)
        │
        ├─ enough text? ──► parse fields
        │
        └─ too little text (scanned page) ──► OCR fallback (450 DPI)
                                                     │
                                                     ▼
                                                parse fields
                                                     │
                        still missing invoice#/amount? ──► secondary OCR pass
                                                            (600 DPI, PSM6 —
                                                            recovers small-print
                                                            payment stubs)
                                                     │
                                                     ▼
                                          score_confidence(fields, method)
                                                     │
                                  ┌──────────────────┴──────────────────┐
                                  ▼                                     ▼
                          conf ≥ 0.60 AND                        below threshold
                          all fields present                            │
                                  │                                     ▼
                                  ▼                          needs_review/ + a
                          output/ (renamed)                  debug .txt sidecar
                                                              (extracted text,
                                                              confidence, what's
                                                              missing)
```

### Confidence scoring

Rather than a binary "did regex match," every result gets a score in
`processor/confidence.py`:

| Signal | Effect |
|---|---|
| Company name found | +0.30 |
| Invoice number found | +0.35 |
| Amount found (from a labeled line, e.g. "Total") | +0.25 |
| Amount found (from unlabeled fallback heuristic) | +0.20 |
| Extraction required OCR (vs. native text) | −0.10 |
| Company name is implausibly short/long | −0.10 |
| "Invoice number" looks like a date | −0.15 |
| Amount is exactly $0.00 | −0.20 |

Files scoring ≥ 0.60 **and** with all three fields present go to `output/`
already renamed. Everything else — plus the reason why — goes to
`needs_review/`, alongside a debug `.txt` with the full extracted text so a
human can see exactly what the parser saw.

### Vendor-specific rules

`processor/vendor_rules.py` holds a small registry of known vendor invoice
layouts (label patterns, where the invoice number sits relative to the
company name, canonical name normalization). When a vendor is recognized,
its canonical name is used instead of a fuzzy heuristic guess, and
confidence gets a further boost — a registry match is more trustworthy than
inferring a company name from raw text.

### Coverage guarantees

Every PDF that goes in is accounted for: it ends up in `output/`,
`needs_review/`, or (on an unhandled exception) copied — not moved — to
`needs_review/` with an `ERROR_` prefix, so the original is never lost even
if something goes wrong mid-run.

## Running it

```bash
pip install -r requirements.txt
python scripts/make_sample_invoices.py   # generates 3 synthetic sample PDFs into input/
python main.py
```

Requires Tesseract and Poppler installed system-side for the OCR fallback
path (`brew install tesseract poppler` on macOS, `apt install
tesseract-ocr poppler-utils` on Linux). `config.py` auto-detects Tesseract
on PATH; set `TESSERACT_PATH` / `POPPLER_PATH` manually if needed (see
comments in the file).

Check `output/` for the renamed files and `logs/` for a full run log.

## Testing

```bash
pip install pytest
python -m pytest tests/
```

107 tests covering field parsing across vendor formats, confidence scoring
edge cases, and regression tests for specific extraction bugs
(`test_batch_fixes.py`) found while processing real invoice batches.

## Stack

`pdfplumber` (native text extraction) · `pytesseract` + `pdf2image` (OCR
fallback) · `pathlib`/`shutil` (safe move + collision-resistant renaming) ·
`pytest`
