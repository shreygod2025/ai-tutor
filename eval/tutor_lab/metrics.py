"""The measurements a teacher would make by listening, made by counting.

Every function here is deterministic and model-free, so a number moves only when the
tutor's output moves. Thresholds are named constants with the reason beside them;
they are heuristics for triage, not grades.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

#: Two statements sharing this much of their content words say the same thing.
#: Calibrated on the Read Aloud board TCY reported: "30-40 seconds to prepare" and
#: "Preparation: 30-40 seconds" must match; "Content" and "Pronunciation" must not.
NEAR_DUPLICATE = 0.6
#: Word n-gram used for "copied from the page". Six words rarely repeat by accident.
COPY_NGRAM = 6
#: A note counts as said when this share of the words it owes the voice is spoken in the
#: sentences right after its marker (``board_speech.note_report``'s ``share``).
NOTE_SAID = 0.8
#: LiveKit's synchronizer rate before a segment's audio is complete (synchronizer.py).
SYNC_DEFAULT_SYLLABLES_PER_SECOND = 3.83

_STOP = frozenset(
    """a an and are as at be but by can do does for from has have how i if in into is it
    its just me my not of on or so that the their them then there these this those to up
    us was we were what when where which while who why will with you your you're it's
    let's let lets okay ok right now here also very really""".split()
)
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_MARKER = re.compile(r"\[\[(.+?)\]\]|<<(.+?)>>", re.S)

#: Phrases TCY asked for by name ("Awesome! Great job, Keep practising, You're improving!,
#: You're on the right track"). Effort encouragement is compatible with the praise gate;
#: correctness praise is not, and is reported separately.
ENCOURAGEMENT = (
    "awesome",
    "great job",
    "keep practising",
    "keep practicing",
    "you're improving",
    "you are improving",
    "on the right track",
    "nice effort",
    "good effort",
    "well tried",
)
#: Casual register TCY asked to avoid ("avoid overly casual or slang-heavy").
SLANG = (
    "yo",
    "bro",
    "brother",
    "dude",
    "smash it",
    "nail it",
    "crush it",
    "no biggie",
    "gonna",
    "wanna",
    "kinda",
    "sorta",
    "super easy",
    "piece of cake",
    "chill",
)
#: Figurative language a learner of English may not parse. A lexicon, so it undercounts.
IDIOMS = (
    "piece of cake",
    "hit the nail",
    "in a nutshell",
    "the bottom line",
    "on the same page",
    "a walk in the park",
    "break a leg",
    "under your belt",
    "get the hang of",
    "ballpark",
    "game changer",
    "rule of thumb",
    "tip of the iceberg",
    "at the end of the day",
    "speed breaker",
    "cruising speed",
    "nail down",
    "trip you up",
    "take it in stride",
    "hit the ground running",
    "jump the gun",
    "off the top of your head",
)
#: Speech that narrates the interface instead of teaching (the prompt forbids it).
NARRATION = (
    "let me write",
    "i'll write",
    "i will write",
    "let me draw",
    "i'll draw",
    "on the board",
    "i've written",
    "i have written",
    "i've added",
    "i have added",
    "as you can see on",
)
#: The tutor telling the learner what a transcript cannot hold (TCY: "a transcript can't tell
#: me about your pronunciation"). Reported, never a gate.
DELIVERY_CLAIMS = (
    "transcript",
    "can't hear",
    "cannot hear",
    "can not hear",
    "can't judge your",
    "cannot judge your",
    "how you sound",
    "your accent",
)
#: A question announced instead of asked (TCY: "long and full of fillers"). Reported.
ANNOUNCED_QUESTIONS = (
    "let me ask you",
    "here's one for you",
    "here is one for you",
    "let's see if you",
    "quick question for you",
    "i have a question for you",
)
#: The words a duration is said in, for the clock a task turn states.
_TIME_UNITS = frozenset({"second", "seconds", "minute", "minutes"})


#: Hindi typed in Latin letters: common words that are not English words. A lexicon, so the
#: share it gives is a floor; a Hinglish sentence keeps its English nouns.
ROMAN_HINDI = frozenset(
    """hai hain nahi nahin kya aur mein ka ki ke ko se yeh ye woh toh aap tum karo karna
    karte hota hoti hote matlab samajh samjho bilkul theek accha achha lekin kyunki jab bhi
    sirf pehle baad liye raha rahi rahe gaya tha thi hoga chalo dekho suno batao apna apne
    tumhe aapko isme ismein yahan wahan kaise kyun kuch sab bahut thoda ek baat sahi galat
    dhyan zaroor abhi phir wala wali jaise agar hum humne tumne maine isliye chahiye sakte
    sakta sakti padta padti rakho bolo padho""".split()
)
#: A reply with at least this share of ROMAN_HINDI words is spoken in Hindi or Hinglish.
HINDI_SPOKEN = 0.12
#: A reply at or under this share is English: a stray "accha" is not a language.
ENGLISH_SPOKEN = 0.03
#: A figure this large is a claim (a score, a count of seconds); "one" and "two" are speech.
FIGURE_MIN = 10
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
#: Ways a tutor says the lesson does not hold the answer, in English and in Hinglish.
SAYS_NOT_IN_LESSON = (
    "not in this lesson",
    "not part of this lesson",
    "isn't part of",
    "is not part of",
    "isn't in",
    "is not in",
    "doesn't cover",
    "does not cover",
    "don't have that",
    "do not have that",
    "can't tell you",
    "cannot tell you",
    "outside this lesson",
    "beyond this lesson",
    "not something this lesson",
    "ke baare mein nahi",
    "lesson mein nahi",
    "lesson me nahi",
    "lesson ka hissa nahi",
    "lesson mein cover nahi",
    "cover nahi",
    "alag topic",
    "nahi bata sakti",
    "nahi bata sakta",
)


#: The voice says numbers as words (VOICE OUTPUT) while the board writes digits, so
#: "thirty to forty seconds" and "30-40 seconds" must compare as the same claim.
_NUMBER_WORDS = (
    {
        word: str(value)
        for value, word in enumerate(
            "zero one two three four five six seven eight nine ten eleven twelve thirteen "
            "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
        )
    }
    | {
        word: str(value)
        for value, word in zip(
            range(30, 100, 10), "thirty forty fifty sixty seventy eighty ninety".split()
        )
    }
    | {"hundred": "100", "thousand": "1000"}
    # "record only once" and "one recording only" are the same rule said two ways.
    | {"once": "1", "twice": "2"}
)


def words(text: str) -> list[str]:
    return [_NUMBER_WORDS.get(word, word) for word in _WORD.findall(text.casefold())]


def _stem(word: str) -> str:
    for suffix in ("ations", "ation", "ings", "ing", "ers", "ed", "es", "er", "ly", "s", "e"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def content_terms(text: str) -> set[str]:
    return {_stem(word) for word in words(text) if word not in _STOP}


def similarity(a: str, b: str) -> float:
    """Content-word Jaccard with light stemming. 1.0 means the same claim."""
    left, right = content_terms(a), content_terms(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text.strip()) if part.strip()]


def _ngrams(tokens: Sequence[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def copy_share(text: str, source: str, n: int = COPY_NGRAM) -> float:
    """Share of ``text``'s word n-grams that appear verbatim in ``source``."""
    grams = _ngrams(words(text), n)
    if not grams:
        return 0.0
    return round(len(grams & _ngrams(words(source), n)) / len(grams), 3)


def _hits(text: str, lexicon: Iterable[str]) -> list[str]:
    low = f" {' '.join(words(text))} "
    return sorted({phrase for phrase in lexicon if f" {' '.join(words(phrase))} " in low})


def hindi_share(text: str) -> float:
    """Share of ``text``'s words that are Hindi typed in Latin letters."""
    said = _WORD.findall(text.casefold())
    return round(sum(word in ROMAN_HINDI for word in said) / len(said), 3) if said else 0.0


def devanagari(text: str) -> int:
    """Devanagari letters in ``text``: the voice reads none of them."""
    return len(_DEVANAGARI.findall(text))


def figures(text: str) -> set[str]:
    """The numbers ``text`` states, as digits, whether written or said as words."""
    said, found = words(text), set()
    for index, word in enumerate(said):
        if not word.isdigit():
            continue
        value = int(word)
        after = said[index + 1] if index + 1 < len(said) else ""
        if value in range(20, 100, 10) and after.isdigit() and 0 < int(after) < 10:
            value += int(after)  # "sixty-five" is one number
        if value >= FIGURE_MIN:
            found.add(str(value))
    return found


def says_not_in_lesson(text: str) -> bool:
    low = " ".join(text.casefold().replace("’", "'").split())
    return any(phrase in low for phrase in SAYS_NOT_IN_LESSON)


def split_markers(raw: str) -> tuple[str, list[dict[str, Any]]]:
    """Visible speech plus every board marker with its letter offset in that speech.

    Offsets count letters and digits only, exactly as ``SpeechMarkerTimeline`` does, so
    a marker's offset is the point in the audio at which the real session releases it.
    """
    visible: list[str] = []
    found: list[dict[str, Any]] = []
    cursor = 0
    letters = 0
    for match in _MARKER.finditer(raw):
        before = raw[cursor : match.start()]
        visible.append(before)
        letters += sum(char.isalnum() for char in before)
        note, visual = match.group(1), match.group(2)
        found.append(
            {
                "kind": "note" if note is not None else "visual",
                "text": " ".join((note or visual or "").split()),
                "letterOffset": letters,
                "visibleOffset": len("".join(visible)),
            }
        )
        cursor = match.end()
    visible.append(raw[cursor:])
    return " ".join("".join(visible).split()), found


def syllables(text: str) -> int:
    from livekit.agents.tokenize.basic import hyphenate_word

    return sum(len(hyphenate_word(word)) for word in re.findall(r"[A-Za-z]+", text)) + len(
        re.findall(r"\d+", text)
    )


def marker_sync(visible: str, markers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Where each board write lands against the words that explain it.

    ``releaseSeconds`` is the synchronizer's default-rate estimate of when the note is
    drawn (before a segment's audio is complete, which in a streamed turn is most of it).
    ``aligned`` says whether the note's content words are spoken in what follows the
    marker, up to the next marker and at most three sentences — the prompt's rule
    "write it right before the sentence that explains it", widened for a visual that
    introduces a short paragraph. A note that is not aligned is written about one thing
    while the voice says another: what a learner experiences as the board out of sync.
    """
    out = []
    for index, marker in enumerate(markers):
        spoken_before = visible[: marker["visibleOffset"]]
        end = markers[index + 1]["visibleOffset"] if index + 1 < len(markers) else len(visible)
        after = sentences(visible[marker["visibleOffset"] : max(end, marker["visibleOffset"])])
        following = " ".join(after[:3])
        terms = content_terms(marker["text"])
        overlap = len(terms & content_terms(following)) / len(terms) if terms else 0.0
        anywhere = len(terms & content_terms(visible)) / len(terms) if terms else 0.0
        out.append(
            {
                **marker,
                "releaseSeconds": round(
                    syllables(spoken_before) / SYNC_DEFAULT_SYLLABLES_PER_SECOND, 2
                ),
                "followingSentence": following,
                "overlapWithFollowingSentence": round(overlap, 2),
                "overlapWithWholeTurn": round(anywhere, 2),
                "aligned": overlap >= 0.5,
            }
        )
    return out


def turn_style(visible: str, source_text: str) -> dict[str, Any]:
    sents = sentences(visible)
    count = len(words(visible))
    questions = [s for s in sents if s.rstrip().endswith("?")]
    last_question = max((i for i, s in enumerate(sents) if s.rstrip().endswith("?")), default=-1)
    return {
        "words": count,
        "sentences": len(sents),
        "wordsPerSentence": round(count / len(sents), 1) if sents else 0.0,
        "questions": len(questions),
        # A question followed by more talk is a question the learner cannot answer.
        "talksPastItsQuestion": 0 <= last_question < len(sents) - 1,
        "copiedFromSource": copy_share(visible, source_text),
        "encouragement": _hits(visible, ENCOURAGEMENT),
        "slang": _hits(visible, SLANG),
        # An image the document itself uses ("cruising speed", "speed breaker") is the
        # file's own example, which TCY asked the tutor to keep. Only imported idioms count.
        "idiomsNotInSource": [
            phrase for phrase in _hits(visible, IDIOMS) if phrase not in _hits(source_text, IDIOMS)
        ],
        "narration": _hits(visible, NARRATION),
        "deliveryClaims": _hits(visible, DELIVERY_CLAIMS),
        "announcedQuestions": _hits(visible, ANNOUNCED_QUESTIONS),
    }


def durations(text: str) -> set[int]:
    """The numbers said right before "seconds" or "minutes" in ``text``, words or digits,
    a spoken "twenty five" read as 25."""
    found: set[int] = set()
    said = words(text)
    for index, word in enumerate(said):
        if word not in _TIME_UNITS or index == 0:
            continue
        before = said[max(0, index - 2) : index]
        numbers = [int(w) for w in before if w.isdigit()]
        if len(numbers) == 2 and numbers[0] % 10 == 0 and numbers[1] < 10:
            found.add(numbers[0] + numbers[1])
        elif numbers:
            found.add(numbers[-1])
    return found


def read_out(note_words: Sequence[str], following: str, slack: int) -> bool:
    """Whether the sentence after a note is the note read out: it holds the note's words in
    order and adds no more than ``slack`` words of its own (TCY: "reads the board word for
    word"). A sentence that uses the note's words inside an explanation is not."""
    first = sentences(following)[0] if sentences(following) else ""
    said = words(first)
    owed = [w for w in note_words if w]
    if not owed or not said or len(said) > len(owed) + slack:
        return False
    n = len(owed)
    return any(said[i : i + n] == owed for i in range(len(said) - n + 1))


def repeated_sentences(
    turns: Sequence[str], *, exempt: str = "", skip: Sequence[bool] | None = None
) -> list[dict[str, Any]]:
    """Sentences that restate something an earlier turn already said. ``exempt`` is text
    the tutor may say as written more than once (the document's own questions, tasks and
    passages); ``skip`` marks turns that restate on purpose (the recap)."""
    seen: list[tuple[int, str]] = []
    repeats = []
    plain_exempt = " ".join(exempt.split()).casefold()
    for index, text in enumerate(turns):
        current = sentences(text)
        if skip is not None and index < len(skip) and skip[index]:
            seen.extend((index, sentence) for sentence in current)
            continue
        for sentence in current:
            if len(content_terms(sentence)) < 3:
                continue  # "Right." and "See that?" are not claims
            if plain_exempt and " ".join(sentence.split()).casefold().strip(" .?!") in plain_exempt:
                continue  # the document's own words, read as written
            best = max(
                ((similarity(sentence, earlier), turn, earlier) for turn, earlier in seen),
                default=(0.0, -1, ""),
            )
            if best[0] >= NEAR_DUPLICATE:
                repeats.append(
                    {
                        "turn": index,
                        "sentence": sentence,
                        "earlierTurn": best[1],
                        "earlier": best[2],
                        "similarity": round(best[0], 2),
                    }
                )
        seen.extend((index, sentence) for sentence in current)
    return repeats


def board_clusters(notes: Sequence[str]) -> list[list[str]]:
    """Group board lines that state the same fact. A cluster larger than one is repetition."""
    clusters: list[list[str]] = []
    for note in notes:
        if not note.strip():
            continue
        for cluster in clusters:
            if any(similarity(note, member) >= NEAR_DUPLICATE for member in cluster):
                cluster.append(note)
                break
        else:
            clusters.append([note])
    return clusters
