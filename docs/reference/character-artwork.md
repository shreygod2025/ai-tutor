# Viseme Sheet — AI Language Tutor Character

**For:** the artist drawing the tutor character at TCY Online
**From:** Shiftora
**Artwork due:** Friday 11 September
**Questions:** reply on this thread — please do not guess on anything in section 4.

---

## What we are asking you for, in one paragraph

The tutor is a **2D character on a phone screen** who talks. There is no video of a
person — the character is drawn artwork, and our code moves its mouth in time with the
speech it generates.

To do that we need **fifteen static mouth shapes**, drawn once each, plus the rest of the
face. We do **not** need you to animate the talking. Our code picks a mouth shape every
few hundredths of a second and swaps it in. Your job is to draw the fifteen shapes and
hand them over in a way that lets us swap them cleanly. Section 4 is how you do that.

> **Please read section 4 even if you skim everything else.** Sections 1–3 tell you what
> to draw. Section 4 tells you how to hand it over, and that is the part that decides
> whether the artwork works on the first try or costs a week of rework.

---

## 1. The viseme set

A **viseme** is a mouth shape. Several different speech sounds look identical on the
mouth — the mouth does the same thing for /p/, /b/ and /m/ — so fifteen shapes cover all
of English and Hindi. Each row below is one drawing.

| # | Viseme ID | Sounds it covers | Mouth in one line |
|---|-----------|------------------|-------------------|
| 1 | `rest` | silence | Closed, neutral, relaxed |
| 2 | `A` | /ɑ/, /æ/, /ʌ/ — *father, cat, cup* | Wide open |
| 3 | `E` | /ɛ/, /eɪ/, /i/ — *bed, day, see* | Mid-open, corners spread |
| 4 | `I` | /ɪ/, /iː/ — *sit, meet* | Narrow, corners spread |
| 5 | `O` | /ɔ/, /oʊ/, /ɒ/ — *thought, go, hot* | Round, medium open |
| 6 | `U` | /uː/, /ʊ/, /u/ — *food, book* | Round, small |
| 7 | `MBP` | /m/, /b/, /p/ — *my, big, pen* | Lips pressed closed |
| 8 | `FV` | /f/, /v/ — *fan, van* | Lower lip tucked under upper teeth |
| 9 | `L` | /l/ — *look* | Open, tongue tip raised and visible |
| 10 | `WQ` | /w/, /kw/ — *we, quick* | Round and pushed forward |
| 11 | `TDN` | /t/, /d/, /n/ — *top, dog, no* | Small opening, tongue behind upper teeth |
| 12 | `SZ` | /s/, /z/ — *see, zoo* | Narrow slit, teeth nearly touching |
| 13 | `CH` | /tʃ/, /dʒ/, /ʃ/ — *chair, jam, shoe* | Rounded, pushed forward, slightly open |
| 14 | `TH` | /θ/, /ð/ — *think, this* | Tongue tip between the teeth |
| 15 | `R` | /r/, /ɹ/ — *red* | Slightly rounded, corners drawn in |

**The IDs in column two are file names.** They are case-sensitive and they are how our
code finds your artwork. `MBP` is not `mbp`, and `rest` is not `Rest`. Please copy them
exactly.

**Hindi note.** Hindi retroflex sounds (ट, ड, ण) and dental sounds (त, द, न) both use
`TDN`. Aspirated pairs (क/ख, प/फ) look the same on the mouth as their unaspirated
partners. You do not need extra shapes for Hindi — this set covers both languages.

---

## 2. Reference mouth shapes

Each sketch below is a **diagram of the shape, not a style reference.** Draw them in the
character's own style. What matters is that the fifteen silhouettes stay clearly
different from each other, for the reason in section 3: some of them are on screen for
under a tenth of a second, and a viewer only ever perceives the outline.

**Colour key used in the sketches:** dark red = inside the mouth · white = teeth ·
pink = tongue · outline = lip edge.

---

### 1. `rest` — closed, neutral

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="rest viseme"><rect width="120" height="80" fill="none"/><path d="M 28 40 Q 60 47 92 40" fill="none" stroke="#B4505E" stroke-width="4" stroke-linecap="round"/><path d="M 28 40 Q 60 33 92 40" fill="none" stroke="#B4505E" stroke-width="2.5" stroke-linecap="round" opacity="0.5"/></svg>

The default. Lips together, no tension, corners very slightly up so the character reads
as pleasant rather than blank. **This is the most important shape in the set** — it is on
screen more than any other, including every moment the character is listening to the
student. Give it the most attention.

---

### 2. `A` — wide open

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="A viseme"><ellipse cx="60" cy="40" rx="28" ry="25" fill="#4A2130" stroke="#B4505E" stroke-width="4"/><path d="M 36 26 L 84 26 L 80 33 L 40 33 Z" fill="#FFF8F2"/><path d="M 42 60 Q 60 48 78 60 Z" fill="#D4737F"/></svg>

The widest opening in the set. Jaw dropped, lips relaxed and roughly oval — **not** a
circle, it is taller than `O` and wider than `U`. Upper teeth show as a band across the
top. A little tongue sits low at the back. This is the loudest, most expressive shape;
let it be genuinely big or the character will look like it is mumbling.

---

### 3. `E` — mid-open, spread

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="E viseme"><ellipse cx="60" cy="40" rx="34" ry="14" fill="#4A2130" stroke="#B4505E" stroke-width="4"/><path d="M 30 31 L 90 31 L 87 37 L 33 37 Z" fill="#FFF8F2"/><path d="M 34 50 Q 60 44 86 50 Z" fill="#D4737F" opacity="0.8"/></svg>

Half the height of `A`, noticeably wider. The corners pull **outward**, toward the ears —
that lateral stretch is what separates `E` from `O` at a glance. Upper teeth visible,
lower teeth just barely.

---

### 4. `I` — narrow, spread

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="I viseme"><ellipse cx="60" cy="40" rx="35" ry="8" fill="#4A2130" stroke="#B4505E" stroke-width="4"/><path d="M 29 34 L 91 34 L 91 39 L 29 39 Z" fill="#FFF8F2"/></svg>

The widest, flattest shape. Almost a slot. Teeth close together and clearly visible
across the whole width. Think of the mouth position in a held "eeee". Distinct from `SZ`
only by width — `I` is wider and more relaxed; `SZ` is tighter and tenser.

---

### 5. `O` — round, medium open

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="O viseme"><ellipse cx="60" cy="40" rx="20" ry="22" fill="#4A2130" stroke="#B4505E" stroke-width="4.5"/><path d="M 46 52 Q 60 45 74 52 Z" fill="#D4737F" opacity="0.7"/></svg>

A rounded opening, very slightly taller than it is wide. Lips form a soft ring with a
little forward push. **No teeth visible** — the lips cover them. The lip line reads
thicker here than in the spread shapes, because rounding bunches the lips.

---

### 6. `U` — round, small

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="U viseme"><ellipse cx="60" cy="40" rx="13" ry="14" fill="#4A2130" stroke="#B4505E" stroke-width="5"/></svg>

`O` made small and tight. A compact ring, lips pushed forward and visibly thickened by
the pucker. Nothing inside the mouth is visible. Keep the difference from `O` obvious —
`U` should be roughly **half** the width. If they look similar at phone size, make `U`
smaller.

---

### 7. `MBP` — lips closed

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="MBP viseme"><path d="M 30 40 L 90 40" fill="none" stroke="#9E4250" stroke-width="6" stroke-linecap="round"/><path d="M 32 34 Q 60 30 88 34" fill="none" stroke="#B4505E" stroke-width="3" opacity="0.6"/><path d="M 32 46 Q 60 50 88 46" fill="none" stroke="#B4505E" stroke-width="3" opacity="0.6"/></svg>

Lips **pressed** shut, not merely resting shut. This must read as different from `rest`
or the character will look like it is skipping every /p/ and /b/. Show the pressure: a
straighter, darker, slightly thicker lip line, the lips a touch compressed and wider than
in `rest`, and no upward curve at the corners. Side by side with `rest`, a viewer should
be able to tell which is which.

---

### 8. `FV` — lower lip under teeth

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="FV viseme"><path d="M 34 45 Q 60 55 86 45 L 84 40 Q 60 47 36 40 Z" fill="#B4505E"/><path d="M 34 33 L 86 33 L 84 41 L 36 41 Z" fill="#FFF8F2" stroke="#E0CFC4" stroke-width="1"/><path d="M 32 30 Q 60 26 88 30" fill="none" stroke="#B4505E" stroke-width="3.5" stroke-linecap="round"/></svg>

The upper teeth rest **on top of** the lower lip, which is drawn slightly back and under.
The upper lip lifts to expose them. This is a very recognisable shape and worth getting
right — it is the only one where teeth touch lip.

---

### 9. `L` — tongue tip raised

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="L viseme"><ellipse cx="60" cy="40" rx="26" ry="17" fill="#4A2130" stroke="#B4505E" stroke-width="4"/><path d="M 36 30 L 84 30 L 82 36 L 38 36 Z" fill="#FFF8F2"/><path d="M 50 52 Q 60 50 70 50 Q 66 34 58 33 Q 50 36 50 52 Z" fill="#D4737F" stroke="#B4505E" stroke-width="1.5"/></svg>

Mouth open a moderate amount, and the **tongue tip is up**, reaching toward the ridge
behind the upper teeth. The tongue is the whole point of this shape — draw it clearly
visible and clearly raised, not a vague pink smudge at the bottom.

---

### 10. `WQ` — round, pushed forward

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="WQ viseme"><ellipse cx="60" cy="40" rx="15" ry="16" fill="#4A2130" stroke="#B4505E" stroke-width="6"/><path d="M 40 40 Q 45 28 60 26" fill="none" stroke="#B4505E" stroke-width="2" opacity="0.45"/><path d="M 80 40 Q 75 28 60 26" fill="none" stroke="#B4505E" stroke-width="2" opacity="0.45"/></svg>

A pucker — a small ring like `U` but with a stronger forward projection. If the character
is drawn at a slight angle, this is the shape where you can show the lips actually coming
toward the viewer. If the character is dead-on front, distinguish it from `U` by making
the lip ring thicker and adding light cheek tension lines.

---

### 11. `TDN` — tongue behind the teeth

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="TDN viseme"><ellipse cx="60" cy="40" rx="27" ry="11" fill="#4A2130" stroke="#B4505E" stroke-width="4"/><path d="M 35 32 L 85 32 L 83 37 L 37 37 Z" fill="#FFF8F2"/><path d="M 48 47 Q 60 44 72 44 Q 68 38 60 37.5 Q 52 39 48 47 Z" fill="#D4737F" opacity="0.9"/></svg>

A small, mostly horizontal opening. Teeth close together and visible. The tongue is up
behind the upper teeth — you should see a hint of it through the gap, but much less than
in `L`. Between `I` and `L` in feel: narrower than `L`, more tongue than `I`.

---

### 12. `SZ` — narrow, teeth showing

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="SZ viseme"><rect x="30" y="34" width="60" height="12" rx="3" fill="#4A2130" stroke="#B4505E" stroke-width="4"/><path d="M 31 34 L 89 34 L 89 39 L 31 39 Z" fill="#FFF8F2"/><path d="M 31 41 L 89 41 L 89 45 L 31 45 Z" fill="#FFF8F2" opacity="0.9"/><path d="M 31 39.5 L 89 39.5" stroke="#C9B5A8" stroke-width="1"/></svg>

Teeth nearly clenched, both rows visible, lips drawn back tightly to expose them. Tenser
and narrower than `I`. The tension is the tell — the corners are pulled, the lips are
thin.

---

### 13. `CH` — rounded and forward, slightly open

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="CH viseme"><ellipse cx="60" cy="40" rx="22" ry="15" fill="#4A2130" stroke="#B4505E" stroke-width="5"/><path d="M 42 33 L 78 33 L 76 38 L 44 38 Z" fill="#FFF8F2"/></svg>

Lips rounded and pushed forward like `O`, but the opening is wider than it is tall and
the teeth peek through. The "shhh" mouth. Sits between `O` and `E`: rounder than `E`,
flatter and more open than `O`.

---

### 14. `TH` — tongue between the teeth

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="TH viseme"><ellipse cx="60" cy="40" rx="27" ry="13" fill="#4A2130" stroke="#B4505E" stroke-width="4"/><path d="M 35 31 L 85 31 L 83 36 L 37 36 Z" fill="#FFF8F2"/><path d="M 37 47 L 83 47 L 81 43 L 39 43 Z" fill="#FFF8F2" opacity="0.85"/><ellipse cx="60" cy="40" rx="15" ry="6" fill="#D4737F" stroke="#B4505E" stroke-width="1.5"/></svg>

The tongue tip protrudes **between** the upper and lower teeth and is plainly visible in
the middle of the opening. Slightly comic, and that is correct — it is meant to be
unmistakable. Do not soften it into `TDN`.

---

### 15. `R` — slightly rounded, corners in

<svg viewBox="0 0 120 80" width="150" role="img" aria-label="R viseme"><ellipse cx="60" cy="40" rx="19" ry="13" fill="#4A2130" stroke="#B4505E" stroke-width="4.5"/><path d="M 44 33 L 76 33 L 74 37 L 46 37 Z" fill="#FFF8F2" opacity="0.7"/></svg>

A modest, slightly rounded opening with the corners drawn **inward** rather than spread.
Less round than `O`, less wide than `E` — deliberately a mid-point shape. The tongue
bunches at the back and is not visible.

---

### Two things to check before you call the set done

1. **Print all fifteen at 20 mm wide, in greyscale, and look at them together.** Any two
   you cannot tell apart at that size will be indistinguishable on a phone. The usual
   collisions are `O`/`U`, `I`/`SZ`, `rest`/`MBP`, and `TDN`/`L`. Push those pairs apart.
2. **Flip through them quickly in order.** The jaw should look like it belongs to one
   head throughout. If the chin jumps, the anchor point has drifted — see section 4.

---

## 3. Timing — and what it means for you

**You are not animating the talking.** You draw the fifteen poses; our code sequences
them against the audio, live, from whatever the tutor happens to say. Please do not
deliver a lip-sync animation — we cannot use one, because the tutor's speech is generated
fresh in every session and no fixed animation could match it.

The numbers below are what our code does. They matter to you only because they tell you
how long a shape is on screen, and therefore how readable it has to be.

| What | Value | What it means for your drawing |
|---|---|---|
| Minimum time one shape is shown | **50 ms** | About 1.5 frames at 30 fps. Some shapes flash past. Silhouette is everything; interior detail will not be seen |
| Maximum time one shape is shown | **300 ms** | The longest any pose is held. This is the one a viewer actually studies, so shapes must survive close inspection too |
| Blend between two shapes | **30–50 ms** | We cross-fade or morph between poses over this window. It is short — see the note below |
| Return to `rest` after speech stops | **200 ms** | Every utterance ends by settling back to `rest`. Another reason `rest` is the shape to get right |
| Animation frame rate | **30 fps** | Design and export at 30 fps. Not 24, not 60 |

**About the 30–50 ms blend.** It is far too short to hide a big mismatch. Two consequences
for how you draw:

- Keep the **lip corners in roughly the same place** across all fifteen shapes, and let
  the opening do the work. Corners that wander from shape to shape produce a visible
  smear during the blend.
- If your delivery format supports **shape morphing between poses** (see section 4), draw
  every mouth with the **same number of points in the same order**, so one shape can morph
  into any other. If that is not practical, say so — we will hard-cut between poses
  instead, which is acceptable and is what a sprite-sheet delivery does anyway.

**Also needed, outside the mouth:** a **blink**, as 3–4 separate frames (open →
half → closed → half). It runs independently of speech and keeps the character alive
during the long stretches where it is listening rather than talking.

---

## 4. How to hand the artwork over

### 4.1 The honest status of this section

The session shows a portrait with a state ring and loads no animation runtime (ADR-020).
A lip-synced character needs the artwork this sheet describes, and the runtime is chosen
when that artwork arrives, because the sensible choice depends on what you deliver and how.

The three candidates are **Lottie** (After Effects export), **Rive**, and a **sprite
sheet** (plain images). We are not asking you to pick — and you should not wait for us to
pick either.

**Everything in 4.2 and 4.3 below is required under all three candidates.** If you meet
those requirements, we can produce any of the three from what you send, and the pending
decision costs you nothing. What would hurt is receiving a flattened export in one
format's shape, because then a decision we have not made yet would already have been made
for us, badly.

### 4.2 Requirements — these are not negotiable under any runtime

**Send the source, not only the export.**
The layered, editable master file — the After Effects project, the Rive file, or the
layered PSD / AI / Figma document. An exported video, a flattened PNG, or a PDF cannot be
converted into any of the three runtimes. Send the export too if you have one; send the
source regardless.

**One mouth shape per layer or group, named exactly as in section 1.**
Fifteen layers or groups named `rest`, `A`, `E`, `I`, `O`, `U`, `MBP`, `FV`, `L`, `WQ`,
`TDN`, `SZ`, `CH`, `TH`, `R`. Case-sensitive, no prefixes, no spaces, no `_final`, no
`copy 2`. Our code looks these names up literally; a mismatch is a mouth that does not
move.

**The mouth must be separable from the face.**
Head, hair, eyes, brows and body on their own layers, the mouth in its own group. We
composite the mouth over a static face and swap it dozens of times a second. If the mouth
is merged into the face artwork, none of this works.

**All fifteen shapes share one anchor point.**
Same artboard size, same position on it, same registration. Put a temporary crosshair at
the mouth centre in every file while you work and delete it before sending. If the shapes
are not registered to each other, the mouth will visibly jump as it moves — this is the
single most common way character artwork fails, and it is invisible until animated.

**Transparent background.**
Everywhere. No background colour, no baked-in scene, no matte.

**Vector strongly preferred.**
Vector scales to every phone and keeps the file small. If you must supply raster, deliver
PNG with alpha at **3× final display size**, and tell us the intended display size.

**No effects that need rasterising.**
No Gaussian blur, drop shadows, glows, gradient meshes, or blend modes on the mouth
layers. They inflate the file and cost frame time on the mid-range Android phones this
has to run on. Flat fills and simple gradients are fine. If an effect is essential to the
look, bake it into the **static face** artwork, never into the fifteen mouth shapes.

**No text layers and no fonts.**
Nothing in the character artwork should depend on a font being installed.

**sRGB colour.**

### 4.3 Budgets

| Constraint | Limit | Why |
|---|---|---|
| Total character asset, exported | **≤ 500 KB** | It downloads on an Indian mobile connection before the lesson can start |
| Animation memory | **≤ 10 MB** | Shared with the lesson board and the audio pipeline |
| Frame rate | **30 fps** | The budget is 4 ms per frame on a mid-range Android |
| Readable at | **~96 × 96 px** | The character is a small element beside the lesson board on a phone. Test at that size |

The 500 KB is on the **exported runtime asset**, not your source file. Source can be as
large as it needs to be.

### 4.4 Delivery checklist

One zip, please, containing:

- [ ] The layered source file (AE project / Rive file / layered PSD, AI or Figma export)
- [ ] All fifteen mouth shapes, named exactly per section 1
- [ ] The static face: head, hair, eyes, brows, body — separate layers
- [ ] Blink frames (3–4)
- [ ] A single flat PNG preview of the character at rest, so we can confirm we are looking
      at the same thing you are
- [ ] A one-line note: intended display size, and whether the mouth shapes share point
      counts (the morph question in section 3)

### 4.5 If something here is impractical

Tell us before you build around it. Every requirement in 4.2 exists for a stated reason,
and a couple of them have workarounds we would rather agree in advance than discover in
integration. A five-minute message now is cheaper than a redraw in the week of 15
September.

---

## Summary — the five things that matter most

1. **Fifteen static mouth shapes**, named exactly as in section 1. Not an animation.
2. **All fifteen registered to one identical anchor**, or the mouth will jump.
3. **The mouth on its own layers**, separable from the face.
4. **Layered source file**, not just a flat export.
5. **`rest` is the shape to get right** — it is on screen more than the other fourteen
   combined.

Anything else in this document, we can work around. Those five, we cannot.
