"""Builds photosynthesis.pdf, a Shiftora demo lesson for Class 10 and 11 biology.

Run:  python content/shiftora-demo/photosynthesis.py
It draws the rate chart (images/photosynthesis-rate.png), writes the PDF next to this
script in the house style of class_notes.py, then re-reads it and checks it.

The leaf picture is Zephyris's "Leaf Tissue Structure" from Wikimedia Commons, CC BY-SA
3.0, flattened onto white and scaled to 1600 pixels wide (SOURCES.md says how).
"""

from __future__ import annotations

import sys
from pathlib import Path

from class_notes import (
    GOAL,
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
OUT = HERE / "photosynthesis.pdf"
LEAF = HERE / "images" / "leaf-tissue-structure.png"
CHART = HERE / "images" / "photosynthesis-rate.png"

#: Sample readings for a pondweed, shaped like a school experiment's (not a published data
#: set): light intensity (lux) and oxygen bubbles per minute. The rate doubles from 2,000
#: to 4,000 lux, rises by less to 8,000 lux, and levels off: light stops being limiting.
LUX = ["2,000", "4,000", "6,000", "8,000", "10,000"]
RATE = [10, 20, 28, 32, 32]


def chart() -> Path:
    return bar_chart(
        CHART,
        title="Rate of photosynthesis at five light intensities",
        subtitle="Sample readings from a pondweed; temperature and carbon dioxide kept the same",
        categories=LUX,
        series=[("Rate", "#008300", RATE)],
        y_max=40,
        y_step=5,
        y_title="Bubbles per minute",
        x_title="Light intensity (lux)",
        size=(1500, 720),
    )


def story() -> list:
    s: list = []
    s.append(header("BIOLOGY", "LIFE PROCESSES", "CLASS 10 AND 11", "CBSE AND NEET"))
    s.append(para("Photosynthesis", TITLE))
    s.append(
        para(
            "Goal: by the end of this lesson the learner can write the equation of "
            "photosynthesis, say where in a leaf it happens, and read from a chart how light "
            "intensity changes its rate.",
            GOAL,
        )
    )

    # 1 -------------------------------------------------------------------------
    s.append(section("1. The idea in one line"))
    s += bullets(
        "Green plants make their own food, glucose, from carbon dioxide and water.",
        "The energy comes from sunlight, trapped by the green pigment chlorophyll.",
        "Oxygen is released as a by-product. It is the source of the oxygen in the air we breathe.",
        "Everyday picture: on a sunny day a water plant in an aquarium gives off a stream of "
        "tiny bubbles. They are mostly oxygen made by photosynthesis.",
    )

    # 2 -------------------------------------------------------------------------
    s.append(section("2. The process"))
    # Both equations are bullets of the section: set on a line of their own, the lesson's
    # reader took each for a heading, and "6 CO2 ..." for section 6 (Shiftora prepare,
    # 12 Nov 2026).
    s += bullets(
        "In words: carbon dioxide + water → glucose + oxygen. Light energy, absorbed by "
        "chlorophyll, drives the change.",
        "As a balanced equation: 6 CO2 + 12 H2O → C6H12O6 + 6 O2 + 6 H2O.",
        "First, chlorophyll absorbs light energy.",
        "Next, the light energy is changed into chemical energy, and water molecules are "
        "split into hydrogen and oxygen. The oxygen is released.",
        "Then carbon dioxide is reduced to glucose, using that chemical energy and the hydrogen.",
        "The first two steps take place in the grana, the stacks of thylakoids inside the "
        "chloroplast. The last takes place in the stroma, the fluid around them.",
        "Many books cancel the water and write 6 CO2 + 6 H2O → C6H12O6 + 6 O2. The "
        "longer form shows that all the oxygen released comes from water.",
    )
    s.append(
        figure(
            LEAF,
            108,
            # The credit is part of the caption: a line of its own under the picture is a
            # block no lesson target teaches, and the lesson fails its checks.
            "Figure 1. Inside a leaf: where photosynthesis happens. "
            '<font name="Helvetica" size="8.5" color="#5a5a57">Picture: Leaf Tissue Structure '
            "by Zephyris (commons.wikimedia.org/wiki/File:Leaf_Tissue_Structure.svg), CC BY-SA "
            "3.0 (creativecommons.org/licenses/by-sa/3.0); background made white.</font>",
        )
    )
    s += bullets(
        "Most photosynthesis happens in the palisade mesophyll, packed with chloroplasts.",
        "The spongy mesophyll has air spaces, so carbon dioxide reaches every cell.",
        "Stomata, opened and closed by guard cells, let carbon dioxide in and oxygen out.",
        "The clear cuticle and epidermis let light through; the waxy cuticle cuts water loss.",
    )

    # 3 -------------------------------------------------------------------------
    s.append(section("3. What goes in and what comes out"))
    s.append(
        table(
            [
                ["What", "In or out", "From or to", "How it gets there"],
                ["Carbon dioxide", "In", "The air", "Diffuses in through the stomata"],
                ["Water", "In", "The soil", "Absorbed by the roots, up the xylem"],
                ["Light energy", "In", "The Sun", "Trapped by chlorophyll"],
                ["Glucose", "Out", "The plant", "Used for energy or stored as starch"],
                ["Oxygen", "Out", "The air", "Diffuses out through the stomata"],
            ],
            [32, 20, 28, 76],
            left_columns=(3,),
        )
    )
    s.append(gap(6))
    s.append(
        para(
            "Takeaway: carbon dioxide and water go in; glucose and oxygen come out; light is "
            "the energy."
        )
    )

    # 4 -------------------------------------------------------------------------
    s.append(section("4. Worked example"))
    s.append(
        para(
            "A potted money plant has variegated leaves, green with white patches. Use the "
            "starch test to find which parts of a leaf make starch, and write down what that "
            "shows."
        )
    )
    s += steps(
        "Step 1. Keep the plant in the dark for three days, so the leaves use up their starch.",
        "Step 2. Put it in sunlight for six hours, then pluck a leaf and trace its green areas.",
        "Step 3. Boil the leaf, then heat it in alcohol in a water bath to remove the chlorophyll.",
        "Step 4. Rinse the leaf and dip it in dilute iodine solution.",
        "Step 5. Compare it with the tracing: only the areas that were green turn blue-black.",
        "Answer: starch was made only where there was chlorophyll, so chlorophyll is needed "
        "for photosynthesis. The white areas stay yellowish-brown, the colour of iodine.",
    )

    # 5 -------------------------------------------------------------------------
    s.append(section("5. What limits the rate: light intensity"))
    s.append(
        para(
            "The rate depends on light intensity, carbon dioxide and temperature. The one in "
            "shortest supply holds it back: it is the limiting factor (Blackman's law, 1905)."
        )
    )
    s.append(
        figure(
            chart(), 128, "Figure 2. Rate of photosynthesis of a pondweed at five light intensities"
        )
    )
    s.append(
        para(
            "The sample readings: 10 bubbles per minute at 2,000 lux, 20 at 4,000 lux, 28 at 6,000 "
            "lux, 32 at 8,000 lux and still 32 at 10,000 lux."
        )
    )
    s.append(gap(4))
    s += bullets(
        "From 2,000 to 4,000 lux the rate doubles, from 10 to 20: light is the limiting "
        "factor. Up to 8,000 lux it still rises, but by less each time, up 8 and then up 4.",
        "From 8,000 to 10,000 lux the rate stays at 32. More light no longer helps: carbon "
        "dioxide or temperature is now the limiting factor.",
        "So greenhouse growers of tomatoes and bell peppers add carbon dioxide to the air: "
        "when it is the limit, more of it raises the rate and the yield.",
    )

    # 6 -------------------------------------------------------------------------
    s.append(section("6. Check questions"))
    s += check_question(
        "Q1. Name the two raw materials of photosynthesis and say how each reaches the leaf cells.",
        "Answer: carbon dioxide, which diffuses in from the air through the stomata, and "
        "water, which comes up from the roots in the xylem.",
    )
    s += check_question(
        "Q2. Read Figure 2. By how much does the rate rise from 2,000 lux to 6,000 lux?",
        # Two lines ending in a short one, like every other answer: the lesson's reader
        # ran a one-line answer on into the next question (12 Nov 2026: Q3 was read as
        # part of this answer).
        "Answer: from 10 to 28 bubbles per minute, a rise of 18 bubbles per minute, so the "
        "rate almost triples.",
    )
    s += check_question(
        "Q3. In Figure 2, why does the rate stay at 32 bubbles per minute from 8,000 to "
        "10,000 lux?",
        "Answer: light is no longer the limiting factor. Something else, such as the amount "
        "of carbon dioxide or the temperature, now limits the rate.",
    )
    s += check_question(
        "Q4. Exam style. In the starch test, why is the leaf heated in alcohol, and why in a "
        "water bath rather than over a flame?",
        "Answer: alcohol removes the chlorophyll, so the blue-black colour shows clearly. "
        "Alcohol catches fire easily, so it is heated in a water bath.",
    )
    s += check_question(
        "Q5. Where does the oxygen released in photosynthesis come from?",
        "Answer: from water, split using light energy, not from carbon dioxide.",
    )

    # 7 -------------------------------------------------------------------------
    s.append(section("7. Common mistakes"))
    s += bullets(
        "Saying plants take their food from the soil. The soil gives water and minerals; "
        "the food, glucose, is made in the leaves.",
        "Saying the oxygen comes from carbon dioxide. It comes from water.",
        "Thinking plants photosynthesise instead of respiring. Plants respire all the "
        "time, day and night; they photosynthesise only in light.",
        "Thinking warmer is always faster. The reactions are run by enzymes, and above "
        "their best temperature the rate falls.",
    )

    # 8 -------------------------------------------------------------------------
    s.append(section("8. Summary"))
    s.append(
        para(
            "Photosynthesis: carbon dioxide + water → glucose + oxygen, driven by light "
            "absorbed by chlorophyll in the chloroplasts. The rate is set by whichever factor "
            "is in shortest supply: light, carbon dioxide or temperature."
        )
    )
    return s


if __name__ == "__main__":
    build(
        OUT,
        story(),
        title="Photosynthesis",
        subject="Biology class notes: photosynthesis, Class 10 and 11",
        keywords="photosynthesis, chlorophyll, limiting factor, leaf structure",
    )
    sys.exit(check(OUT, questions=5))
