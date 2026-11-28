"""Builds compound-interest.pdf, a Shiftora demo lesson from school maths to first savings.

Run:  python content/shiftora-demo/compound-interest.py
It works out the year-by-year table, draws the grouped bar chart from the same numbers
(images/compound-interest-balances.png), writes the PDF next to this script in the house
style of class_notes.py, then re-reads it and checks it.
"""

from __future__ import annotations

import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from class_notes import (
    GOAL,
    LAW,
    TITLE,
    bar_chart,
    build,
    bullets,
    check,
    check_question,
    figure,
    gap,
    header,
    para,
    section,
    steps,
    table,
)

HERE = Path(__file__).resolve().parent
OUT = HERE / "compound-interest.pdf"
CHART = HERE / "images" / "compound-interest-balances.png"

PRINCIPAL = Decimal(10000)
RATE = Decimal(10)
YEARS = 5
PAISE = Decimal("0.01")


def rupees(value: Decimal) -> str:
    """Indian grouping (1,00,000), with paise only when there are any."""
    value = value.quantize(PAISE, rounding=ROUND_HALF_UP)
    whole, _, paise = f"{value:.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    text = ",".join([*groups, tail]) if groups else tail
    return f"{text}.{paise}" if paise != "00" else text


def years() -> list[tuple[int, Decimal, Decimal, Decimal]]:
    """Each year's simple balance, compound balance and the compound interest that year,
    exactly (to the paisa)."""
    rows = []
    compound = PRINCIPAL
    for year in range(1, YEARS + 1):
        earned = compound * RATE / 100
        compound += earned
        simple = PRINCIPAL + PRINCIPAL * RATE * year / 100
        rows.append((year, simple, compound, earned))
    return rows


ROWS = years()
# The figures the text quotes, from the same arithmetic.
assert rupees(ROWS[-1][2]) == "16,105.10" and rupees(ROWS[-1][1]) == "15,000"
assert rupees(Decimal(50000) * Decimal("1.08") ** 3) == "62,985.60"
assert rupees(Decimal(10000) * Decimal("1.025") ** 4) == "11,038.13"
assert rupees(Decimal(100000) * Decimal("1.085") ** 3) == "1,27,728.91"


def chart() -> Path:
    return bar_chart(
        CHART,
        title="Simple against compound interest",
        subtitle="Balance of ₹10,000 at 10% a year, rounded to the nearest rupee",
        categories=[f"Year {year}" for year, *_ in ROWS],
        series=[
            ("Simple interest", "#2a78d6", [float(simple) for _, simple, _, _ in ROWS]),
            ("Compound interest", "#eb6834", [float(comp) for _, _, comp, _ in ROWS]),
        ],
        y_max=18000,
        y_step=3000,
        y_title="Balance (₹)",
        x_title="Years since the money was invested",
        size=(1500, 820),
    )


def story() -> list:
    s: list = []
    s.append(
        header("MATHS AND MONEY", "COMPOUND INTEREST", "CLASS 8 AND UP", "YOUNG PROFESSIONALS")
    )
    s.append(para("Compound Interest", TITLE))
    s.append(
        para(
            "Goal: by the end of this lesson the learner can use A = P (1 + r/100)^n to find "
            "the amount and the compound interest, explain why compound interest grows faster "
            "than simple interest, and estimate how long money takes to double.",
            GOAL,
        )
    )

    # 1 -------------------------------------------------------------------------
    s.append(section("1. The idea in one line"))
    s += bullets(
        "Simple interest is paid only on the money you first put in, the principal.",
        "Compound interest is also paid on the interest already earned: interest on interest.",
        "So the balance grows a little faster every year, and the gap over simple interest "
        "keeps widening.",
        "Everyday picture: in a cumulative fixed deposit the bank adds the interest to your "
        "balance, so the next interest is worked out on a bigger amount.",
    )

    # 2 -------------------------------------------------------------------------
    s.append(section("2. The formula"))
    s.append(para("A = P (1 + r/100)^n", LAW))
    s += bullets(
        "P is the principal, the money you start with, in rupees (₹).",
        "r is the rate of interest per year, in per cent.",
        "n is the number of years, when interest is added once a year.",
        "A is the amount at the end: the principal plus all the interest.",
        "The compound interest is CI = A - P.",
        "For comparison, simple interest is SI = P x r x n / 100.",
    )

    # 3 -------------------------------------------------------------------------
    s.append(section("3. Simple against compound, year by year"))
    s.append(
        para(
            "₹10,000 is invested at 10% per year for 5 years. Simple interest adds "
            "₹1,000 every year. Compound interest adds 10% of the balance at the start of "
            "each year, shown as CI that year. The gap is how far compound is ahead."
        )
    )
    s.append(gap(5))
    # One line per header cell: a header that wraps is read as broken lines, not a row.
    rows = [["Year", "Simple balance (₹)", "Compound balance (₹)", "CI that year (₹)", "Gap (₹)"]]
    for year, simple, compound, earned in ROWS:
        rows.append(
            [str(year), rupees(simple), rupees(compound), rupees(earned), rupees(compound - simple)]
        )
    s.append(table(rows, [16, 39, 47, 33, 21]))
    s.append(gap(6))
    s.append(
        para(
            "Takeaway: after 5 years compounding has earned ₹6,105.10 of interest against "
            "₹5,000, which is ₹1,105.10 more, and the gap grows every year."
        )
    )
    s.append(figure(chart(), 140, "Figure 1. Simple and compound interest balances, year by year"))

    # 4 -------------------------------------------------------------------------
    s.append(section("4. Worked example"))
    s.append(
        para(
            "Meera puts ₹50,000 in a fixed deposit at 8% per year, compounded annually, for "
            "3 years. Use the formula to find the amount and the compound interest."
        )
    )
    s += steps(
        "Step 1. Write what is given: P = ₹50,000, r = 8, n = 3.",
        "Step 2. Substitute: A = 50,000 x (1 + 8/100)^3 = 50,000 x (1.08)^3.",
        "Step 3. Work out the growth factor: 1.08 x 1.08 = 1.1664, and 1.1664 x 1.08 = 1.259712.",
        "Step 4. Multiply: A = 50,000 x 1.259712 = ₹62,985.60.",
        "Step 5. Subtract the principal: CI = 62,985.60 - 50,000 = ₹12,985.60.",
        "Answer: the amount is ₹62,985.60 and the compound interest is ₹12,985.60, "
        "which is ₹985.60 more than the simple interest of ₹12,000.",
    )

    # 5 -------------------------------------------------------------------------
    s.append(section("5. Interest added more than once a year"))
    s += bullets(
        "Many banks add interest every half-year or every quarter. Divide the yearly rate by "
        "the number of times interest is added in a year, and multiply the number of years "
        "by it.",
        "Half-yearly: A = P (1 + r/200)^(2n). Quarterly: A = P (1 + r/400)^(4n).",
        "Example: ₹10,000 at 10% per year for 1 year. Added yearly it becomes ₹11,000; "
        "half-yearly, 10,000 x (1.05)^2 = ₹11,025; quarterly, 10,000 x (1.025)^4 = "
        "₹11,038.13.",
        "The more often interest is added, the more you earn, but each step adds less.",
        "Rule of 72: money doubles in about 72 / r years. At 8% a year that is about 9 years; "
        "at 12%, about 6 years.",
        "The same maths works against you on a loan: unpaid credit card interest is itself "
        "charged interest, so the debt compounds.",
    )

    # 6 -------------------------------------------------------------------------
    s.append(section("6. Check questions"))
    s += check_question(
        "Q1. Find the compound interest on ₹5,000 at 10% per year for 2 years, "
        "compounded annually.",
        "Answer: A = 5,000 x (1.1)^2 = ₹6,050, so CI = 6,050 - 5,000 = ₹1,050.",
    )
    s += check_question(
        "Q2. Read Figure 1. In which year is the gap between the compound and the simple "
        "balance largest, and how big is it?",
        "Answer: year 5. ₹16,105.10 - ₹15,000 = ₹1,105.10.",
    )
    s += check_question(
        "Q3. Use the rule of 72. Roughly how long does money take to double at 6% per year?",
        "Answer: about 72 / 6 = 12 years.",
    )
    s += check_question(
        "Q4. Exam style. Find the amount on ₹20,000 at 10% per year for 1 year, "
        "compounded half-yearly.",
        "Answer: 5% for each half-year, 2 half-years: A = 20,000 x (1.05)^2 = ₹22,050.",
    )
    s += check_question(
        "Q5. You have ₹1,00,000 to invest for 3 years. Which earns more: 9% simple "
        "interest, or 8.5% compounded annually?",
        "Answer: simple interest is 1,00,000 x 9 x 3 / 100 = ₹27,000. Compounded, A = "
        "1,00,000 x (1.085)^3 = ₹1,27,728.91, so CI = ₹27,728.91. The lower rate, "
        "compounded, earns ₹728.91 more.",
    )

    # 7 -------------------------------------------------------------------------
    s.append(section("7. Common mistakes"))
    s += bullets(
        "Using the simple interest formula when the question says compounded.",
        "Giving A when the question asks for the interest. CI = A - P.",
        "Writing 1 + 10 inside the bracket instead of 1 + 10/100. At 10% the growth factor "
        "is 1.10, not 11.",
        "For half-yearly interest, halving the rate but not doubling the number of periods.",
        "Rounding too early. 1.08^3 is 1.259712; rounding it to 1.26 turns ₹62,985.60 "
        "into ₹63,000.",
    )

    # 8 -------------------------------------------------------------------------
    s.append(section("8. Summary"))
    s.append(
        para(
            "Compound interest is interest on interest. Find A = P (1 + r/100)^n, then "
            "CI = A - P. The longer the money stays and the more often interest is added, "
            "the further compound interest pulls ahead of simple interest."
        )
    )
    return s


if __name__ == "__main__":
    build(
        OUT,
        story(),
        title="Compound Interest",
        subject="Maths and money class notes: compound interest",
        keywords="compound interest, simple interest, rule of 72, fixed deposit",
    )
    sys.exit(check(OUT, questions=5))
