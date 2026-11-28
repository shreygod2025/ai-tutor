# Week 1 — TCY live demo runbook

**Audience:** TCY product and engineering stakeholders.  
**Duration:** ~5 minutes talking, ~2 minutes lesson playback.  
**Bar:** Walking skeleton on a phone — not the 9 Oct client acceptance checklist.

Prerequisites: Sarvam + Gemini keys in `.env`, Docker Desktop running, phone on the same Wi‑Fi as the dev machine.

---

## Before the call (30 minutes)

### 1. Gates (desktop)

```powershell
cd <repo-root>
npm run bootstrap          # once
npm run verify
npm run typecheck
npm run test
workers/agent/.venv/Scripts/python.exe -m eval
```

All must pass. If `npm run agent` segfaults on Windows, use the Docker agent (step 2).

### 2. Infrastructure

```powershell
docker compose up -d
docker compose --profile agent up -d --build
```

Confirm: `docker compose ps` shows `livekit`, `agent` (healthy), `redis`, `postgres`, `minio`.

### 3. Real voice in `.env`

```env
TUTOR_MOCK_PROVIDERS=0
STT_PROVIDER=sarvam
TTS_PROVIDER=sarvam
LLM_PROVIDER=gemini

SARVAM_API_KEY=<sarvam key>
SARVAM_TTS_SPEAKER=shubh
GEMINI_API_KEY=<gemini key>

LIVEKIT_URL=ws://127.0.0.1:7880
LIVEKIT_API_KEY=devkey
LIVEKIT_API_SECRET=secret
NEXT_PUBLIC_LIVEKIT_URL=wss://<YOUR_LAN_IP>:8443
DEMO_HOST=<YOUR_LAN_IP>
```

Find LAN IP: `ipconfig`.

**Why `NEXT_PUBLIC_LIVEKIT_URL`:** the phone cannot use `127.0.0.1`, and an HTTPS page must not open an insecure WebSocket. The Caddy edge proxies LiveKit's `/rtc` WebSocket on the same secure origin.

Rebuild the agent after changing provider env:

```powershell
docker compose --profile agent up -d --build
```

### 4. Phone HTTPS (W1-T04)

Microphone requires a **secure context**. Plain `http://192.168.x.x:3000` will **not** prompt for mic.

**Option A — Caddy edge (recommended on LAN)**

```powershell
npm run web
docker compose --profile edge up -d
```

Set `DEMO_HOST=<YOUR_LAN_IP>` in `.env`, then use `https://<YOUR_LAN_IP>:8443`. Install and trust Caddy's local root certificate on the handset first; merely bypassing a certificate warning is not a dependable secure context.

**Option B — ngrok**

```powershell
npm run web
ngrok http 3000
ngrok http 7880
```

Open the web tunnel's `https://….ngrok-free.app` URL on the phone and set `NEXT_PUBLIC_LIVEKIT_URL` to the LiveKit tunnel's `wss://…` URL. A single free ngrok agent may require a configuration file with both tunnels.

### 5. Rehearsal checklist

On the phone:

- [ ] Home page loads over HTTPS
- [ ] Mic permission prompt appears
- [ ] Tutor speaks (Sarvam Bulbul v3, not the mock synth)
- [ ] Board writes while speaking
- [ ] Mouth moves with audio
- [ ] At an **ask** step, speak English or Hindi — tutor should hear you (Sarvam Saaras)
- [ ] Wrong answer is **not** praised

Worker log: `official LiveKit AgentSession started room=tenant_tcy-local__sess_<uuid> …`

---

## During the demo (script)

| Time | You say / do |
|------|----------------|
| 0:00 | “This is the AI English tutor embedded in TCY — browser on the student’s phone, no app install.” |
| 0:30 | Open HTTPS link → **Start mock teach session** → allow microphone. |
| 1:00 | Let unit 1 play: point out **voice + board + mouth** in sync. |
| 2:30 | When asked a question, **answer in English** (live STT). |
| 3:30 | If time: give a wrong answer — tutor corrects, does not congratulate. |
| 4:30 | Close: “Week 1 skeleton is live. We still need TCY production keys, Hindi bake-off sign-off, and viseme artwork by 11 Sep.” |

**Do not claim:** band scores, full Hindi lesson, TCY curriculum beyond the fixture pack, or all ten acceptance checks.

---

## What still needs TCY / humans

| Item | Owner | Action |
|------|--------|--------|
| W1-T04 / T24 phone rehearsal | You | Run checklist above; tick when mic works on handset |
| W1-T15 Hindi bake-off | TCY + native Hindi speaker | See [`HINDI-BAKEOFF.md`](HINDI-BAKEOFF.md) |
| W1-T16 viseme sheet | You → TCY | Email `docs/reference/character-artwork.md` to artist contact |
| Production provider accounts | TCY | Client-owned keys for VM deployment |
| TCY JWKS + lesson-plan API | TCY | Week 2 (`docs/integration/launch-and-jwt.md`) |

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| No mic prompt on phone | Use HTTPS, not HTTP LAN URL |
| Phone connects but no tutor | With Caddy, use `wss://<LAN_IP>:8443`; with ngrok, use the LiveKit tunnel's `wss://` URL |
| Worker exits code 2 | Missing `SARVAM_API_KEY` or `GEMINI_API_KEY`; or set `TUTOR_MOCK_PROVIDERS=1` for mock demo |
| `npm run agent` segfaults | Use `docker compose --profile agent up -d --build` |
| Agent still on mocks | Set `TUTOR_MOCK_PROVIDERS=0` and rebuild agent image |
| Silence | Check Sarvam key/speaker and worker logs for TTS errors |

Full acceptance loop: [`docs/quality/verification.md`](../../../quality/verification.md).
