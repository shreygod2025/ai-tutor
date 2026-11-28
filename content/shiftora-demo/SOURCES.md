# Sources of the demo lessons

Every picture in the demo lessons, where it comes from, its licence and the credit the PDF prints. The lessons' order and blurbs are in `catalogue.json`.

## photosynthesis.pdf, Figure 1: inside a leaf

File: `images/leaf-tissue-structure.png`

|               |                                                                                                                                                                                                                                                               |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Title         | Leaf Tissue Structure                                                                                                                                                                                                                                         |
| Author        | Zephyris                                                                                                                                                                                                                                                      |
| Source page   | https://commons.wikimedia.org/wiki/File:Leaf_Tissue_Structure.svg                                                                                                                                                                                             |
| Original file | https://upload.wikimedia.org/wikipedia/commons/0/06/Leaf_Tissue_Structure.svg                                                                                                                                                                                 |
| File used     | Wikimedia's 1920-pixel rendering, https://upload.wikimedia.org/wikipedia/commons/thumb/0/06/Leaf_Tissue_Structure.svg/1920px-Leaf_Tissue_Structure.svg.png, retrieved 12 Nov 2026, SHA-256 `346696eff8b06f590fc17eda7218b3580b4e6e65faad59ebc974dbdec009dca6` |
| Licence       | CC BY-SA 3.0, https://creativecommons.org/licenses/by-sa/3.0 (the Commons page also offers the GFDL; these lessons use CC BY-SA 3.0)                                                                                                                          |
| Changes       | Transparent background flattened to white, scaled to 1600 x 1067 pixels, reduced to 256 colours. The changed file is shared under the same licence, CC BY-SA 3.0.                                                                                             |

The licence allows commercial use with attribution. The author's Commons page asks anyone using the picture commercially to get in touch through their website.

Credit printed in the picture's caption, above it:

> Picture: Leaf Tissue Structure by Zephyris (commons.wikimedia.org/wiki/File:Leaf_Tissue_Structure.svg), CC BY-SA 3.0 (creativecommons.org/licenses/by-sa/3.0); background made white.

## photosynthesis.pdf, Figure 2: rate against light intensity

File: `images/photosynthesis-rate.png`, drawn by `photosynthesis.py`. The readings are sample readings written for the lesson in the shape of a school pondweed experiment, not a published data set, and the chart says so. No credit is needed.

## compound-interest.pdf, Figure 1: simple against compound balances

File: `images/compound-interest-balances.png`, drawn by `compound-interest.py` from the same arithmetic as the lesson's table (₹10,000 at 10% a year for 5 years). No credit is needed.

## newtons-second-law.pdf and precision-and-recall.pdf

No pictures. `newtons-second-law.pdf` is the owner's own lesson, copied unchanged. `precision-and-recall.pdf` is a copy of `content/upgrad/precision-and-recall.pdf`, built by `content/upgrad/precision-and-recall.py`.

## Font

The rupee sign and the arrow in the two generated PDFs, and every label in their charts, are set in DejaVu Sans, embedded as a subset. Licence: the DejaVu fonts licence, https://dejavu-fonts.github.io/License.html. The rest of the text is Helvetica, a PDF standard font, as in the Newton lesson.

## Rebuilding

`python content/shiftora-demo/photosynthesis.py` and `python content/shiftora-demo/compound-interest.py` redraw the charts and rewrite the PDFs, byte for byte with the same reportlab, Pillow and font versions. They need reportlab, Pillow, pypdf and DejaVu Sans (`class_notes.py` says where it looks for the font).
