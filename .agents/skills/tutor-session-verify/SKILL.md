---
name: tutor-session-verify
description: Verify the real PDF tutor from authenticated launch through speech, board, questions and records. Keep synthetic transport tests separate from learner acceptance.
---

# Tutor session verification

Read `AGENTS.md`, `docs/integration/launch-and-jwt.md` and `docs/integration/README.md` first.

## Automated gates

Run `npm run typecheck`, `npm run verify`, `npm run verify:docs`, the contracts and web tests, and the Linux agent suite. Run `npm run verify:tcy-handoff` when the lesson contract or its handoff examples changed. Use the project venv; on Windows, run agent tests in the Docker image if LiveKit native inference crashes the local Python process. Do not count skipped service integration tests as passes.

## Real learner acceptance

1. Start Postgres, Redis, MinIO and LiveKit. Start Next.js and the worker using the documented deployment configuration. The stack is Sarvam STT, DeepSeek and Rumik TTS. Supply configured provider credentials; never print them.
2. Confirm the worker registers as `tutor` and its HTTP readiness endpoint succeeds. A reachable SFU alone does not prove the worker is ready. Do not start a second worker for the same test.
3. Prepare the PDF once, inspect the candidate and rendered pages, then approve its exact digests through the authenticated review endpoint. The flagship fixture uses local source bytes in place of its illustrative HTTPS URL; label that seam explicitly.
4. Open the homepage and upload the PDF (the one way in locally). This uses v3 initialization, a one-use entry ticket and the authenticated bootstrap cookie. Direct navigation without valid access must fail clearly. A lesson compiled before a `compilerVersion` bump recompiles on open; upload again when in doubt.
5. Join the lesson. Confirm the actual worker uses `run_livekit_agent_session` and the configured official speech and language-model plugins. Listen to intelligible speech; provider names or captions alone are not audio-quality evidence.
6. Observe progressive, nonoverlapping notes over several turns. Check speaking state, audio sync, character cue and strokes retain their required ordering and shared segment/epoch.
7. Test spoken follow-ups (typed chat skips the lesson path), a pause and resume mid-explanation (it continues from what you heard and acknowledges you are back), silence (the tutor waits; nothing re-asked), and Hinglish (the tutor mirrors each turn; the board stays Latin). A question about a later part is answered from that part now; a side question outside the PDF is answered as beyond today's material.
8. Submit a wrong answer: one short hint naming only the missing piece, never the whole question again; a second miss gets the answer and the lesson moves on. Submit a right answer and confirm advancement. A task attempt gets: acknowledgement, what was good, what to fix, then the document's model response written as it is read; never a line about what a transcript cannot show. Check each question family separately. Open its passage and play associated media where present.
9. Test upload grounding, download notes, end the session, and verify durable outcomes and administrator cost export. Distinguish independent correctness from assisted/explained/deferred outcomes.
10. After the session read `board-<session>.md` and `transcript-<session>.md` in `TUTOR_DEV_TRANSCRIPT_DIR`, and `python scripts/brain-trace.py <worker log> --session <id> --speech`: every heading with nothing under it, every refused board item and every stop in speech is named there. A complaint that is not in those files is not reproduced yet.
11. Record exactly which acceptance checks were observed, which were automated only, and which remain unverified. Do not call the whole tutor accepted after only launch or transport checks.

## Failure interpretation

- Startup exits: inspect missing credentials or mixed provider configuration; fix the configuration for real acceptance.
- Worker not registered: inspect its readiness and inference initialization, transport credentials and dispatch name.
- PDF session fails: inspect authenticated checkpoint connectivity, the published lesson's status and configured model pricing.
- Tone-like audio: first verify actual provider mode. Do not infer a sample-rate fault from the voice label in a screenshot.
- Repeated or overlapping board notes: reproduce across several utterances and examine allocated wrapped bounds, not just one frame.
- A heading with nothing under it, a list missing rows, a spoken header word, a question asked again and again, a stop mid-sentence: the ledger and the speech trace name the mechanism; then the `tutor-behaviour-fix` skill. Do not add a code rule from the symptom.
- Browser access failure: relaunch from the authorized TCY entry flow; v3 does not depend on sessionStorage.

Microphone access requires HTTPS outside localhost. Do not run a production Next build against the same `.next` directory while a development session is active.
