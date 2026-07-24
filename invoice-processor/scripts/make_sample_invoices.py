"""
Generates synthetic, clearly-fake sample invoices into input/ so the
processor can be demoed/run without any real vendor data.

Run from the project root:
    python scripts/make_sample_invoices.py
"""
from pathlib import Path
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

OUT_DIR = Path(__file__).parent.parent / "input"
OUT_DIR.mkdir(exist_ok=True)

SAMPLES = [
    {
        "filename": "Acme_Supply_Co_INV-100234.pdf",
        "vendor": "Acme Supply Co.",
        "invoice_number": "INV-100234",
        "date": "2026-06-01",
        "amount": "$482.19",
        "lines": [
            ("Widget A x 40", "$210.00"),
            ("Widget B x 12", "$180.00"),
            ("Shipping & Handling", "$92.19"),
        ],
    },
    {
        "filename": "Northwind_Distribution_88213.pdf",
        "vendor": "Northwind Distribution",
        "invoice_number": "88213",
        "date": "2026-06-08",
        "amount": "$1,204.50",
        "lines": [
            ("Bulk Order - Item #4471", "$950.00"),
            ("Handling Fee", "$254.50"),
        ],
    },
    {
        "filename": "Contoso_Logistics_CR-55019.pdf",
        "vendor": "Contoso Logistics",
        "invoice_number": "CR-55019",
        "date": "2026-06-14",
        "amount": "$76.40",
        "lines": [
            ("Credit - Returned Item #2210", "-$76.40"),
        ],
    },
]


def make_invoice(sample: dict) -> None:
    path = OUT_DIR / sample["filename"]
    c = canvas.Canvas(str(path), pagesize=letter)
    width, height = letter

    c.setFont("Helvetica-Bold", 16)
    c.drawString(72, height - 72, sample["vendor"])

    c.setFont("Helvetica", 10)
    c.drawString(72, height - 92, "123 Fictional Ave, Sample City, TX 00000")
    c.drawString(72, height - 106, "(This is a synthetic demo invoice — not a real vendor)")

    c.setFont("Helvetica-Bold", 12)
    c.drawString(72, height - 140, f"Invoice #: {sample['invoice_number']}")
    c.drawString(72, height - 158, f"Date: {sample['date']}")

    c.setFont("Helvetica", 10)
    y = height - 190
    c.drawString(72, y, "Description")
    c.drawString(400, y, "Amount")
    y -= 14
    c.line(72, y + 10, 500, y + 10)
    for desc, amt in sample["lines"]:
        c.drawString(72, y, desc)
        c.drawString(400, y, amt)
        y -= 16

    y -= 10
    c.line(72, y + 10, 500, y + 10)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(72, y, "Total")
    c.drawString(400, y, sample["amount"])

    c.showPage()
    c.save()
    print(f"Created {path}")


if __name__ == "__main__":
    for sample in SAMPLES:
        make_invoice(sample)
