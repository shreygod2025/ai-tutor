#!/usr/bin/env python3
"""Render a docs/ Markdown page to a PDF with headless Chrome.

Usage:
    python scripts/render-doc-pdf.py [docs/integration/production-pipeline.md] [out.pdf]

The PDF sits beside the Markdown by default. Long code lines (the canonical launch JSON,
the fingerprint, the PHP sample) wrap with `pre-wrap` so nothing is clipped at the page
edge; tables are full width with borders, and a code token inside a cell may wrap at any
character so a long URL cannot squeeze its neighbours. Needs the `markdown` package and
Chrome or Edge at its default Windows path.
"""
from __future__ import annotations

import os
import subprocess
import sys

import markdown

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = (
    os.path.abspath(sys.argv[1])
    if len(sys.argv) > 1
    else os.path.join(ROOT, "docs", "integration", "production-pipeline.md")
)
OUT_PDF = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 else os.path.splitext(SRC)[0] + ".pdf"
OUT_HTML = os.path.join(
    os.environ.get("TEMP", os.path.dirname(SRC)),
    os.path.splitext(os.path.basename(SRC))[0] + ".render.html",
)
BROWSERS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)

CSS = """
@page { size: A4; margin: 16mm 14mm 18mm 14mm; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font-family: "Segoe UI", Arial, Helvetica, sans-serif; font-size: 10.5pt;
       line-height: 1.45; color: #1a1a1a; margin: 0; }
h1 { font-size: 21pt; margin: 0 0 6pt; line-height: 1.2; }
h2 { font-size: 15pt; margin: 18pt 0 6pt; padding-bottom: 3pt; border-bottom: 1.5px solid #333;
     page-break-after: avoid; }
h3 { font-size: 12pt; margin: 12pt 0 4pt; page-break-after: avoid; }
p { margin: 5pt 0; orphans: 3; widows: 3; }
ul, ol { margin: 4pt 0 6pt; padding-left: 18pt; }
li { margin: 2pt 0; }
code { font-family: Consolas, "Courier New", monospace; font-size: 9pt; background: #f2f2f2;
       padding: 0 2px; border-radius: 2px; }
pre { font-family: Consolas, "Courier New", monospace; font-size: 8.6pt; line-height: 1.35;
      background: #f6f6f6; border: 1px solid #ccc; border-radius: 3px; padding: 7pt 8pt;
      margin: 6pt 0 8pt; white-space: pre-wrap; word-break: break-all; overflow-wrap: anywhere;
      page-break-inside: avoid; }
pre code { background: none; padding: 0; font-size: inherit; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 9.2pt;
        page-break-inside: auto; }
thead { display: table-header-group; }
tr { page-break-inside: avoid; }
th, td { border: 1px solid #bbb; padding: 3.5pt 5pt; text-align: left; vertical-align: top; }
th { background: #e9e9e9; font-weight: 600; white-space: nowrap; }
td { overflow-wrap: break-word; }
td code { white-space: normal; overflow-wrap: anywhere; }
td:first-child code { overflow-wrap: normal; }
td code, th code { font-size: 8.4pt; }
hr { border: 0; border-top: 1px solid #ccc; margin: 10pt 0; }
"""


def main() -> int:
    text = open(SRC, encoding="utf-8").read()
    body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
    headings = (line[2:].strip() for line in text.splitlines() if line.startswith("# "))
    title = next(headings, "Document")
    html = (
        f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{CSS}</style></head><body>{body}</body></html>"
    )
    # Markdown task-list boxes come through as literal "[ ]"; make them readable.
    html = html.replace("<li>[ ] ", "<li>&#9744; ")
    open(OUT_HTML, "w", encoding="utf-8").write(html)

    browser = next((path for path in BROWSERS if os.path.isfile(path)), None)
    if browser is None:
        print("render-doc-pdf: no Chrome or Edge found", file=sys.stderr)
        return 2
    command = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--run-all-compositor-stages-before-draw",
        "--no-pdf-header-footer",
        f"--print-to-pdf={OUT_PDF}",
        "file:///" + OUT_HTML.replace("\\", "/"),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    if not os.path.isfile(OUT_PDF):
        print(result.stdout[-2000:], result.stderr[-2000:], file=sys.stderr)
        print("render-doc-pdf: the browser did not write the PDF", file=sys.stderr)
        return 1
    written = os.path.relpath(OUT_PDF, ROOT)
    print(f"render-doc-pdf: wrote {written} ({os.path.getsize(OUT_PDF)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
