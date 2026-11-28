"""The house style of Shiftora's demo lessons, shared by their generators.

The demo lessons follow the owner's ``newtons-second-law.pdf`` in shape and look: a
CLASS NOTES line, a title, a Goal line, numbered sections, and the footer "Demo lesson
prepared by Shiftora" with the page number. The sizes, colours and spacing here are
measured from that PDF.

Text is set in Helvetica, as there. A glyph Helvetica does not have (the rupee sign, an
arrow) is set in DejaVu Sans, found on the machine by ``dejavu()``. Every chart is drawn
by code with Pillow (``bar_chart``) and embedded as a PNG, so the web reader takes it as a
picture and the tutor can ring its bars.

ReportLab writes each page as a plain object under a plain ``/Type /Pages`` node, which is
what the web reader's page count (``apps/web/lib/storage/pdfInspect.ts``) reads.

What the tutor's lesson reader (``workers/agent/src/tutor_agent/lesson/task_extract.py``)
needs, as Newton's PDF gives it: the worked example's problem has a sentence that opens
with an instruction word it knows ("Use the formula to find..."), its "Step 1." asks to
write something, its steps are "Step n." lines with no "you", "answer" or "minutes" in
them, and one "Answer:" line closes it; it is then read as the document's worked example,
demonstrated with its answer. A table's header cells never wrap: a wrapped header comes
out as broken lines, some of them taken for headings. A picture's caption sits just above
it, since the web reader anchors a picture to the line nearest its top edge.
"""

from __future__ import annotations

import importlib.util
import os
import re
from collections.abc import Sequence
from pathlib import Path

from PIL import Image as PILImage
from PIL import ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
    XPreformatted,
)

# ---------------------------------------------------------------- colours (Newton's)
INK = colors.HexColor("#0b0b0c")
MUTED = colors.HexColor("#5a5a57")
HEAD_FILL = colors.HexColor("#f4f3ef")
RULE = colors.HexColor("#d9d9d4")

FOOTER = "Demo lesson prepared by Shiftora"
MARGIN = 20 * mm

# ---------------------------------------------------------------- the glyph font


def dejavu(bold: bool = False) -> Path:
    """DejaVu Sans, for the glyphs Helvetica lacks (the rupee sign, arrows) and for the
    charts' labels. Looked for where it is usually installed: $DEJAVU_DIR, the copy that
    ships with matplotlib, the Linux font folders, and the user's and Windows' fonts."""
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    folders: list[Path] = []
    if os.environ.get("DEJAVU_DIR"):
        folders.append(Path(os.environ["DEJAVU_DIR"]))
    spec = importlib.util.find_spec("matplotlib")
    if spec and spec.submodule_search_locations:
        for location in spec.submodule_search_locations:
            folders.append(Path(location) / "mpl-data" / "fonts" / "ttf")
    folders += [
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/dejavu"),
        Path("/usr/share/fonts/TTF"),
        Path.home() / ".fonts",
        Path.home() / "Library" / "Fonts",
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
    ]
    for folder in folders:
        if (folder / name).is_file():
            return folder / name
    raise SystemExit(
        f"{name} not found: install DejaVu Sans (pip install matplotlib, or apt install "
        "fonts-dejavu-core) or set DEJAVU_DIR to the folder that holds it"
    )


pdfmetrics.registerFont(TTFont("Glyphs", str(dejavu())))
pdfmetrics.registerFont(TTFont("Glyphs-Bold", str(dejavu(bold=True))))
#: Characters Helvetica cannot draw.
_GLYPHS = re.compile("([\u20b9\u2192])")

# ---------------------------------------------------------------- styles (Newton's)
BODY = ParagraphStyle(
    "Body",
    fontName="Helvetica",
    fontSize=11,
    leading=16,
    textColor=INK,
    spaceBefore=0,
    spaceAfter=0,
    alignment=TA_LEFT,
)
HEADER = ParagraphStyle(
    "Header",
    parent=BODY,
    fontSize=8.5,
    leading=12,
    textColor=MUTED,
    spaceAfter=4,
)
TITLE = ParagraphStyle(
    "Title",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=24,
    leading=29,
    spaceAfter=4,
)
GOAL = ParagraphStyle("Goal", parent=BODY, textColor=MUTED)
H1 = ParagraphStyle(
    "Section",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=13.5,
    leading=18,
    spaceBefore=13,
    spaceAfter=5,
    keepWithNext=1,
)
LAW = ParagraphStyle(
    "Law",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=17,
    leading=24,
    spaceAfter=5,
)
LAW_SMALL = ParagraphStyle(
    "LawSmall",
    parent=LAW,
    fontSize=13,
    leading=19,
    spaceBefore=2,
    spaceAfter=5,
)
BULLET = ParagraphStyle(
    "Bullet",
    parent=BODY,
    leftIndent=14,
    bulletIndent=2,
    bulletFontName="Helvetica",
    bulletFontSize=10,
    spaceAfter=2,
)
TEXT = ParagraphStyle("Text", parent=BODY, spaceAfter=0)
STEP = ParagraphStyle("Step", parent=BODY, leftIndent=14, spaceAfter=2)
QUESTION = ParagraphStyle("Q", parent=BODY, spaceBefore=4)
ANSWER = ParagraphStyle("A", parent=BODY, leftIndent=14, textColor=MUTED)
CAPTION = ParagraphStyle(
    "Caption",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=10.5,
    leading=14,
    spaceBefore=6,
    spaceAfter=4,
)
CREDIT = ParagraphStyle(
    "Credit",
    parent=BODY,
    fontSize=8,
    leading=10.5,
    textColor=MUTED,
    spaceBefore=3,
    spaceAfter=4,
    alignment=TA_CENTER,
)
CELL = ParagraphStyle("Cell", parent=BODY, fontSize=10.5, leading=13.5, alignment=TA_CENTER)
CELL_LEFT = ParagraphStyle("CellLeft", parent=CELL, alignment=TA_LEFT)
CELL_HEAD = ParagraphStyle("CellHead", parent=CELL, fontName="Helvetica-Bold")


def _markup(text: str, bold: bool) -> str:
    font = "Glyphs-Bold" if bold else "Glyphs"
    return _GLYPHS.sub(rf'<font name="{font}">\1</font>', text)


def para(text: str, style: ParagraphStyle = TEXT, **kw) -> Paragraph:
    return Paragraph(_markup(text, "Bold" in style.fontName), style, **kw)


def header(*parts: str) -> XPreformatted:
    """The CLASS NOTES line, its parts two spaces either side of each bar, as Newton's."""
    return XPreformatted("  |  ".join(["CLASS NOTES", *parts]), HEADER)


def section(text: str) -> Paragraph:
    return para(text, H1)


def bullets(*items: str) -> list[Paragraph]:
    return [para(item, BULLET, bulletText="\u2022") for item in items]


def steps(*items: str) -> list[Paragraph]:
    return [para(item, STEP) for item in items]


def check_question(question: str, answer: str) -> list[Paragraph]:
    return [para(question, QUESTION), para(answer, ANSWER)]


def table(
    rows: Sequence[Sequence[str]], widths_mm: Sequence[float], left_columns: Sequence[int] = ()
) -> Table:
    """Newton's table: a tinted header row, light rules, cells centred (or left, by
    column)."""
    cells = []
    for r, row in enumerate(rows):
        line = []
        for c, value in enumerate(row):
            style = CELL_HEAD if r == 0 else (CELL_LEFT if c in left_columns else CELL)
            line.append(para(value, style))
        cells.append(line)
    t = Table(cells, colWidths=[w * mm for w in widths_mm], hAlign="CENTER")
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEAD_FILL),
                ("GRID", (0, 0), (-1, -1), 0.6, RULE),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return t


def figure(path: Path, width_mm: float, caption: str, credit: str = "") -> KeepTogether:
    """A picture with its caption above it (the web reader anchors a picture to the line
    nearest its top edge) and, when it is someone else's, its credit under it."""
    with PILImage.open(path) as im:
        w, h = im.size
    width = width_mm * mm
    parts = [para(caption, CAPTION), Image(str(path), width=width, height=width * h / w)]
    if credit:
        parts.append(para(credit, CREDIT))
    else:
        parts.append(Spacer(1, 4))
    return KeepTogether(parts)


def gap(points: float) -> Spacer:
    return Spacer(1, points)


# ---------------------------------------------------------------- page and build


def _footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(MUTED)
    canvas.drawString(MARGIN, 12 * mm, FOOTER)
    canvas.drawRightString(A4[0] - MARGIN, 12 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build(out: Path, story: list, *, title: str, subject: str, keywords: str = "") -> None:
    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
        title=title,
        author="Shiftora",
        subject=subject,
        keywords=keywords,
        creator="Shiftora demo lessons",
        invariant=1,
    )
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)


#: Words that open a learner task in the tutor's lesson reader
#: (``LIMITS.lesson.tasks.labels.practice``) when followed by a number, or alone.
_TASK_OPENERS = re.compile(
    r"\b(?:Practice|Exercise|Activity|Drill|Task|Question)\s+\d+|\btask\b|"
    r"\b(?:Quick Check|Your Turn|Try It|Try This|Model answer|Answer key)\b",
    re.IGNORECASE,
)


def check(out: Path, *, max_pages: int = 3, questions: int) -> int:
    """Re-read the PDF: its page count, as the web reader's byte scan finds it and as a
    parser does; its words; its "Q1." questions; and no word that would open a learner
    task the document does not mean."""
    from pypdf import PdfReader

    data = out.read_bytes().decode("latin-1")
    counts = [
        int(c)
        for m in re.finditer(r"/Type\s*/Pages(?![A-Za-z0-9])", data)
        for c in re.findall(r"/Count\s+(\d+)", data[max(0, m.start() - 512) : m.start() + 512])
    ]
    scanned = max(counts) if counts else None
    reader = PdfReader(str(out))
    pages = len(reader.pages)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    words = len(re.findall(r"\S+", text))
    asked = re.findall(r"^Q\d+\. ", text, flags=re.MULTILINE)
    openers = sorted({m.group(0) for m in _TASK_OPENERS.finditer(text)})
    print(f"path:        {out}")
    print(f"pages:       {pages} (byte scan: {scanned})")
    print(f"words:       {words}")
    print(f"questions:   {len(asked)}")
    print(f"task words:  {openers or 'none'}")
    ok = (
        scanned == pages <= max_pages
        and words > 300
        and len(asked) == questions
        and not openers
        and FOOTER in text
    )
    print("RESULT:", "ok" if ok else "FAILED")
    return 0 if ok else 1


# ---------------------------------------------------------------- charts


CHART_INK = (11, 11, 11)
CHART_MUTED = (82, 81, 78)
CHART_GRID = (226, 225, 220)
CHART_AXIS = (120, 119, 114)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(dejavu(bold)), size)


def _number(value: float) -> str:
    return f"{value:,.0f}"


def bar_chart(
    out: Path,
    *,
    title: str,
    subtitle: str,
    categories: Sequence[str],
    series: Sequence[tuple[str, str, Sequence[float]]],
    y_max: float,
    y_step: float,
    y_title: str,
    x_title: str,
    size: tuple[int, int] = (1800, 1050),
) -> Path:
    """A bar chart as a PNG, drawn to be read and ringed: solid bars on a zero baseline,
    a value printed above each bar, category labels under the bars, light grid lines
    behind them, and a key (only when there is more than one series) whose swatches are
    the bars' own colours. ``series`` is ``(name, hex colour, values)``."""
    width, height = size
    im = PILImage.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(im)
    title_font, sub_font = _font(46, bold=True), _font(32)
    grouped = len(series) > 1
    # A grouped chart's bars are narrower, so its values are set smaller to stay apart.
    tick_font, label_font, value_font = _font(32), _font(34), _font(26 if grouped else 30)
    axis_font = _font(32)

    pad = 48
    draw.text((pad, pad), title, font=title_font, fill=CHART_INK)
    draw.text((pad, pad + 64), subtitle, font=sub_font, fill=CHART_MUTED)
    top = pad + 64 + 56

    if grouped:
        x = pad
        y = top + 4
        for name, colour, _values in series:
            draw.rectangle([x, y, x + 34, y + 34], fill=colour)
            draw.text((x + 48, y + 17), name, font=label_font, fill=CHART_INK, anchor="lm")
            x += 48 + int(draw.textlength(name, font=label_font)) + 64
        top = y + 34 + 40
    top += 30  # room for the value over the tallest bar

    ticks = [i * y_step for i in range(int(round(y_max / y_step)) + 1)]
    tick_width = max(draw.textlength(_number(t), font=tick_font) for t in ticks)
    left = pad + 56 + int(tick_width) + 18
    right = width - pad
    bottom = height - pad - 44 - 30 - 46

    # The y-axis title, turned on its side.
    turned = PILImage.new(
        "RGB", (int(draw.textlength(y_title, font=axis_font)) + 8, 44), (255, 255, 255)
    )
    ImageDraw.Draw(turned).text((4, 22), y_title, font=axis_font, fill=CHART_MUTED, anchor="lm")
    turned = turned.rotate(90, expand=True)
    im.paste(turned, (pad, (top + bottom) // 2 - turned.size[1] // 2))

    def y_of(value: float) -> float:
        return bottom - (bottom - top) * value / y_max

    for t in ticks:
        y = round(y_of(t))
        if t:
            draw.line([left, y, right, y], fill=CHART_GRID, width=2)
        draw.text((left - 16, y), _number(t), font=tick_font, fill=CHART_MUTED, anchor="rm")

    slot = (right - left) / len(categories)
    n = len(series)
    group = slot * (0.88 if grouped else 0.56)
    gap_px = 8
    bar = (group - gap_px * (n - 1)) / n
    for i, category in enumerate(categories):
        x0 = left + slot * i + (slot - group) / 2
        for k, (_name, colour, values) in enumerate(series):
            bx = x0 + k * (bar + gap_px)
            value = values[i]
            y = y_of(value)
            draw.rectangle([round(bx), round(y), round(bx + bar), bottom], fill=colour)
            draw.text(
                (bx + bar / 2, y - 10), _number(value), font=value_font, fill=CHART_INK, anchor="md"
            )
        draw.text(
            (left + slot * (i + 0.5), bottom + 18),
            category,
            font=label_font,
            fill=CHART_INK,
            anchor="ma",
        )
    draw.line([left, bottom, right, bottom], fill=CHART_AXIS, width=3)
    draw.text(
        ((left + right) / 2, height - pad), x_title, font=axis_font, fill=CHART_MUTED, anchor="md"
    )
    im.save(out, optimize=True)
    return out
