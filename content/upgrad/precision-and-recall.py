"""Builds precision-and-recall.pdf, the upGrad demo lesson, with reportlab.

Run:  python content/upgrad/precision-and-recall.py
It writes the PDF next to this script, then re-reads it with pypdf and
checks page count, word count, selectable text and the strings the
exam-task extractor must never see.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

HERE = Path(__file__).resolve().parent
OUT = HERE / "precision-and-recall.pdf"

FORBIDDEN = [
    "task",
    "practice task",
    "worked example",
    "model answer",
    "tutor feedback key",
    "ai tutor only",
    "read aloud",
    "describe image",
    "pte",
    "ielts",
]

# ---------------------------------------------------------------- styles
base = getSampleStyleSheet()
BODY = ParagraphStyle(
    "Body",
    parent=base["Normal"],
    fontName="Helvetica",
    fontSize=11,
    leading=15.5,
    spaceAfter=7,
    alignment=TA_LEFT,
)
TITLE = ParagraphStyle(
    "LessonTitle",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=19,
    leading=23,
    spaceAfter=4,
)
SUBTITLE = ParagraphStyle(
    "LessonSubtitle",
    parent=BODY,
    fontSize=10.5,
    leading=14,
    textColor=colors.HexColor("#555555"),
    spaceAfter=12,
)
H1 = ParagraphStyle(
    "SectionHeading",
    parent=BODY,
    fontName="Helvetica-Bold",
    fontSize=13.5,
    leading=17,
    spaceBefore=11,
    spaceAfter=5,
)
RATIO = ParagraphStyle(
    "Ratio",
    parent=BODY,
    fontName="Helvetica-Oblique",
    leftIndent=14,
    spaceBefore=1,
    spaceAfter=8,
)
STEP = ParagraphStyle(
    "Step",
    parent=BODY,
    leftIndent=22,
    firstLineIndent=-16,
    spaceAfter=4,
)
QUESTION = ParagraphStyle(
    "Question",
    parent=BODY,
    fontName="Helvetica-Bold",
    spaceBefore=3,
)
CELL = ParagraphStyle("Cell", parent=BODY, fontSize=10.5, leading=13.5, spaceAfter=0)
CELL_B = ParagraphStyle("CellBold", parent=CELL, fontName="Helvetica-Bold")


def p(text: str, style: ParagraphStyle = BODY) -> Paragraph:
    return Paragraph(text, style)


def grid(rows: list[list], col_widths: list[float], header_rows: int = 1) -> Table:
    t = Table(rows, colWidths=col_widths, hAlign="LEFT")
    style = [
        ("GRID", (0, 0), (-1, -1), 0.6, colors.HexColor("#8a8a8a")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 7),
        ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("BACKGROUND", (0, 0), (-1, header_rows - 1), colors.HexColor("#e9eef5")),
    ]
    t.setStyle(TableStyle(style))
    return t


# ---------------------------------------------------------------- content
story = []

story.append(p("Precision and Recall", TITLE))
story.append(
    p(
        "Two honest questions to ask any yes-or-no model. "
        "A short lesson for working professionals starting out in data science.",
        SUBTITLE,
    )
)

story.append(
    p(
        "You have trained a model that answers a yes-or-no question. Is this email spam? "
        "Is this transaction fraud? Does this scan show a tumour? The first thing anyone "
        "asks is how accurate it is. That is a trap, and this lesson gives you two better "
        "questions to ask instead."
    )
)

# 1 -----------------------------------------------------------------
story.append(p("1. What a classifier gets wrong", H1))
story.append(
    p(
        "Every yes-or-no prediction lands in one of four boxes. The model said yes and it "
        "was right: that is a true positive. The model said yes and it was wrong: a false "
        "positive. The model said no, but the answer was really yes: a false negative. "
        "The model said no and it was right: a true negative. Data scientists arrange "
        "these four counts in a small grid called the confusion matrix."
    )
)

confusion = [
    [p("", CELL_B), p("Predicted yes", CELL_B), p("Predicted no", CELL_B)],
    [p("Actual yes", CELL_B), p("True positive", CELL), p("False negative", CELL)],
    [p("Actual no", CELL_B), p("False positive", CELL), p("True negative", CELL)],
]
t = grid(confusion, [38 * mm, 42 * mm, 42 * mm])
t.setStyle(TableStyle([("BACKGROUND", (0, 1), (0, -1), colors.HexColor("#e9eef5"))]))
story.append(t)
story.append(Spacer(1, 8))

story.append(
    p(
        "Notice that the two kinds of mistake are not the same. A false positive is a false "
        "alarm. A false negative is a miss. In most real jobs one of those costs far more "
        "than the other. Accuracy lumps them together, so it hides the thing you most need "
        "to know. If one email in a hundred is spam, a filter that calls everything genuine "
        "is ninety-nine percent accurate and completely useless. Precision and recall each "
        "look at one kind of mistake on its own."
    )
)

# 2 -----------------------------------------------------------------
story.append(p("2. Precision: when the model says yes, how often is it right?", H1))
story.append(
    p(
        "Precision looks only at the pile of things the model called positive and asks how "
        "clean that pile is. Precision is the number of true positives divided by everything "
        "the model called positive. In other words, true positives over true positives plus "
        "false positives."
    )
)
story.append(
    p("Precision = true positives divided by (true positives plus false positives)", RATIO)
)
story.append(
    p(
        "Think of a spam filter. Every message it sends to the spam folder is a yes. If it "
        "flags fifty messages and forty-five of them really are spam, its precision is "
        "forty-five out of fifty, which is ninety percent. The other five are real emails "
        "that a person may never see. High precision means the filter rarely cries wolf. "
        "When precision drops, people stop trusting the spam folder and start digging "
        "through it, and the filter has lost its point."
    )
)

# 3 -----------------------------------------------------------------
story.append(p("3. Recall: of the real yeses, how many did we catch?", H1))
story.append(
    p(
        "Recall looks at the other pile. Of all the real positives out there, how many did "
        "the model find? Recall is the number of true positives divided by everything that "
        "was actually positive. That is true positives over true positives plus false "
        "negatives."
    )
)
story.append(
    p("Recall = true positives divided by (true positives plus false negatives)", RATIO)
)
story.append(
    p(
        "Think of a screening test for cancer. The real yeses are the patients who actually "
        "have the disease. If two hundred patients have it and the test catches one hundred "
        "and eighty of them, its recall is one hundred and eighty out of two hundred, which "
        "is ninety percent. The twenty it missed walked out believing they were healthy. For "
        "a screening test a miss is the mistake you fear most, so recall is the number you "
        "watch."
    )
)

# small example --------------------------------------------------------
story.append(p("A small example", H1))
story.append(
    p(
        "Imagine a mailbox with one hundred emails. Twenty are spam and eighty are genuine. "
        "You run a filter over them and it flags twenty-five emails as spam. Of those "
        "twenty-five, eighteen really are spam and seven are genuine messages caught by "
        "mistake."
    )
)
story.append(
    p(
        "Now fill the grid. True positives: eighteen. False positives: seven. False "
        "negatives are the spam it missed, which is twenty minus eighteen, so two. True "
        "negatives are the genuine emails it left alone, which is eighty minus seven, so "
        "seventy-three. All four boxes add back up to one hundred."
    )
)
story.append(
    p(
        "Precision is eighteen divided by twenty-five, which is seventy-two percent. When "
        "this filter says spam, it is right about seven times in ten. Recall is eighteen "
        "divided by twenty, which is ninety percent. It catches nine spam messages out of "
        "every ten. Same model, same hundred emails, two different scores, because they "
        "measure two different mistakes."
    )
)
story.append(
    p(
        "Question: A fraud model flags 100 transactions, 40 are real fraud, and 60 more "
        "frauds slipped through. What is its precision and what is its recall?",
        QUESTION,
    )
)
story.append(
    p(
        "Start with the flagged pile. The model said yes one hundred times and was right "
        "forty times, so precision is forty divided by one hundred, which is forty percent. "
        "Now count the real frauds. Forty were caught and sixty were missed, so there were "
        "one hundred real frauds in total. Recall is forty divided by one hundred, which is "
        "also forty percent. The model is weak on both counts, and the two numbers only "
        "match by coincidence."
    )
)

# 4 -----------------------------------------------------------------
story.append(p("4. The trade-off and the threshold", H1))
story.append(
    p(
        "Most classifiers do not actually say yes or no. They produce a score, such as the "
        "probability that an email is spam. You choose a threshold, and anything above it "
        "becomes a yes. That threshold is a dial you control, and turning it moves precision "
        "and recall in opposite directions. Here is what happens as you lower it."
    )
)
steps = [
    "1.  The model needs less evidence to say yes, so it says yes more often and the "
    "pile of predicted positives grows.",
    "2.  More of the real positives clear the lower bar, so recall rises.",
    "3.  More borderline cases are swept in too, so false positives grow and precision "
    "usually falls.",
    "4.  Raise the threshold instead and the dial turns the other way: fewer yeses, fewer "
    "false alarms and higher precision, but more misses, so recall falls.",
]
for s in steps:
    story.append(p(s, STEP))
story.append(Spacer(1, 3))
story.append(
    p(
        "You cannot have both for free. A better model pushes the whole trade-off outward, "
        "so that any threshold gives you more of each. But for a given model the threshold "
        "only trades one for the other. Where to set it is a business decision, not a "
        "maths decision, and it starts with asking which mistake hurts more."
    )
)

# 5 -----------------------------------------------------------------
story.append(p("5. Choosing the metric", H1))
story.append(
    p(
        "So which number should you report? It depends on the cost of a false alarm "
        "compared with the cost of a miss. Here are four common situations."
    )
)
choose = [
    [p("Scenario", CELL_B), p("Matters more", CELL_B), p("Why", CELL_B)],
    [
        p("Fraud detection", CELL),
        p("Recall", CELL),
        p("A missed fraud costs real money. A flagged transaction costs a phone call.", CELL),
    ],
    [
        p("Spam filter", CELL),
        p("Precision", CELL),
        p("A lost genuine email is worse than one spam message slipping through.", CELL),
    ],
    [
        p("Medical screening", CELL),
        p("Recall", CELL),
        p("A missed disease can be fatal. A false alarm leads to a second test.", CELL),
    ],
    [
        p("Recommendation feed", CELL),
        p("Precision", CELL),
        p(
            "People see only a few items, so each one shown should be a good pick. "
            "The good items it never showed are invisible to them.",
            CELL,
        ),
    ],
]
story.append(grid(choose, [40 * mm, 30 * mm, 95 * mm]))
story.append(Spacer(1, 9))

story.append(
    p(
        "Question: A hospital wants to screen thousands of people for a rare disease, and "
        "anyone flagged will be sent for a second, more careful test. Should the first test "
        "favour precision or recall, and why?",
        QUESTION,
    )
)
story.append(
    p(
        "It should favour recall. The first test is a wide net, and the cost of a false "
        "alarm is one extra appointment. The cost of a miss is a patient who goes "
        "untreated. So the hospital sets a low threshold, catches nearly every real case, "
        "and lets the second test clean up the false alarms."
    )
)
story.append(
    p(
        "When neither mistake clearly dominates, the F1 score blends the two: it is the "
        "harmonic mean of precision and recall, so it is only high when both are high."
    )
)


# ---------------------------------------------------------------- build
def build() -> None:
    doc = SimpleDocTemplate(
        str(OUT),
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title="Precision and Recall",
        author="Shiftora",
        subject="Classification metrics for a first data science course",
    )
    doc.build(story)


def check() -> int:
    from pypdf import PdfReader

    reader = PdfReader(str(OUT))
    pages = len(reader.pages)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    words = len(re.findall(r"\S+", text))
    lowered = text.lower()
    hits = [s for s in FORBIDDEN if re.search(r"\b" + re.escape(s) + r"\b", lowered)]
    questions = [ln for ln in text.splitlines() if ln.strip().startswith("Question:")]

    print(f"path:      {OUT}")
    print(f"pages:     {pages}")
    print(f"words:     {words}")
    print(f"questions: {len(questions)}")
    print(f"forbidden: {hits or 'none'}")
    ok = pages < 4 and words > 200 and not hits and len(questions) == 2
    print("RESULT:", "ok" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    build()
    sys.exit(check())
