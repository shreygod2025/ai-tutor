# W1-T15 — Hindi / Hinglish acceptance

**Provider decision:** ADR-042 selects Sarvam Saaras realtime STT, DeepSeek and the Rumik `mulberry` voice; ADR-012 runs Hindi and Hinglish on that same stack. This check validates the selected stack; it is not a supplier bake-off.

## Recognition check

The learner speaks Hinglish and Hindi to the tutor in a live lesson on a phone, with `SARVAM_STT_LANGUAGE=auto` and `SARVAM_STT_MODE=codemix`. Code-switched words must remain intelligible and the learner's meaning must survive transcription. Example utterances:

| Kind | Content |
|---|---|
| Hinglish | “Main usually go there on weekends, kyunki it is peaceful.” |
| Hinglish | “Mera hometown is Chandigarh and I like the gardens.” |
| Hindi | One full Hindi sentence from the lesson |

## Voice check

A native Hindi speaker listens to the tutor's English, Hindi and mixed speech in the same lesson and judges naturalness, clarity and code-switch handling. A failure blocks the demo; it does not silently reopen the runtime to an undocumented provider.

## Sign-off

```text
Recorded: 2026-09-30
Evaluator (native Hindi): Priyanshu Pattnaik, project lead
Method: live end-to-end lesson on a physical phone, real providers
STT verdict: pass
TTS verdict: pass
Demo verdict: proceed
```

The word-error-rate figure on held-out learner recordings is a separate measurement: [debt.md](../../../debt.md) item 35.
