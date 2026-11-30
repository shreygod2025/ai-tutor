"""What a lesson's recording says and what its image shows, worked out once at prepare time.

The tutor's model reads text. A recording is transcribed by the speech provider and an
image is described by the preparation model's vision input
(``LIMITS.session.providers.prepare``, Claude Opus 5.5), each once per document version, and
the result is stored with the lesson as tutor-only context. A chart's features are located
the same way, so the tutor can ring one (``locate``, ``chart_rings``): code finds where each
feature is, and the model only names it.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import wave
from typing import Any

from tutor_agent.chart_rings import (
    BAR,
    CHART_KINDS,
    KEY_PART,
    LINE_KIND,
    NONE_PART,
    RINGS,
    SLICE,
    Located,
    called_a_chart,
    checked_features,
    confirmed,
    ink_in,
    overlay,
    picture_size,
    solid_regions,
)
from tutor_agent.config import PREPARE, PROVIDERS
from tutor_agent.limits import LESSON, SESSION
from tutor_agent.plugins.llm_selection import FALLBACK_BETA

log = logging.getLogger("tutor-agent")
#: ``LIMITS.lesson.prepare``: how a lesson's files are looked at.
LOOK = LESSON["prepare"]

SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"
#: The synchronous endpoint's spelling of "detect the language".
SARVAM_AUTO_LANGUAGE = "unknown"

#: The tutor teaches from this description and judges answers about the picture against it
#: (a check built on a chart): it says what the picture shows, not only what
#: is written on it.
DESCRIBE_PROMPT = (
    "This image is part of a lesson, in whatever subject it teaches. Describe it for a tutor "
    "who cannot see it, in at most {words} words: what kind of image it is; what it shows, in "
    "plain words: for a chart or a graph its main features and how they compare (which bars, "
    "lines, slices or points are highest or lowest, rise or fall, and any that break the "
    "pattern, and what each axis measures); for a process, cycle, map or diagram its stages "
    "or parts in order and how they connect (what each arrow joins and which way it points, "
    "a force's direction and what it acts on, an angle, a measurement, which shapes overlap); "
    "for a worked figure or a table, what it sets out; and every label, number, symbol, "
    "equation and piece of text in it, exactly as written. Say only what is visible: no value "
    "the image does not print, no opinion and no advice."
)

_CHOICES = " | ".join(f'"{kind}"' for kind in CHART_KINDS)
_BOX_PARTS = " | ".join(f'"{part}"' for part in (BAR, SLICE, KEY_PART, NONE_PART))

#: The first look for rings (``chart_rings``): code has drawn a numbered box around every
#: area of one solid colour, and the model says whether the picture is a chart whose
#: features can be ringed and what each box holds, by the text the picture prints for it
#: (code names the feature from it, ``chart_rings.feature_name``). A line has no solid area,
#: so for a line graph the model places its points. The description is given so the labels
#: are the ones the tutor is told.
LOCATE_PROMPT = (
    'This image is part of a lesson. A reader described it so: "{about}"\n'
    "Numbered magenta boxes are drawn on it, each around an area of one solid colour. If it "
    "is a bar chart, a pie chart or a line graph, say for each numbered box what it holds: "
    '"bar" for one bar, "slice" for one slice of the pie, "key" for the colour swatch of one '
    'item of the key or legend, "none" for anything else (the background, a label, part of '
    "a line, more than one bar or slice). For each bar, slice and key item, copy the text "
    "the image prints for it, exactly as printed: its category (the axis label the bar "
    "stands on, or the name a slice is given beside it or in the key; never a value) and "
    "its series (the key label of a bar's colour when bars of several colours share a "
    'category, else ""). A key item has its label as its series, and no category. For a '
    "line graph, also give the points a teacher points to: the highest and the lowest point "
    "of each line and any point where a line turns, each with its category (the axis label "
    "it sits above) and its series (its line's key label, else \"\"), and a small box around "
    "the point as fractions of the image's width and height: [x0, y0, x1, y1] from the "
    "top-left corner (0, 0) to the bottom-right corner (1, 1).\n"
    'Return JSON only: {{"kind": ' + _CHOICES + ' | "other", "boxes": [{{"number": 1, '
    '"part": ' + _BOX_PARTS + ', "category": "...", "series": "..."}}], "points": '
    '[{{"category": "...", "series": "...", "box": [x0, y0, x1, y1]}}]}}, one entry in boxes '
    "for every number. For any other kind of image (a table, a diagram, a map, a process, a "
    'photo): {{"kind": "other", "boxes": [], "points": []}}.'
)

#: The second look: each kept box drawn and numbered on a copy of the picture, the numbers
#: shuffled, and the model names the feature each one is drawn around (``chart_rings``).
CONFIRM_PROMPT = (
    "This chart is part of a lesson. Numbered magenta boxes are drawn on it, each "
    "around one of its features. Look at where each box actually is on the chart, and say "
    "which feature it is drawn around, choosing only from these names: {names}. Answer "
    '"none" for a box drawn around none of them, around empty space, or around more than '
    "one of them. The numbers are in no particular order.\n"
    'Return JSON only: {{"boxes": [{{"number": 1, "feature": "..."}}]}}, one entry for '
    "every number."
)


def json_reply(text: str) -> dict[str, Any]:
    """The JSON object a vision reply holds (a fenced block or text around it allowed)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("the reply holds no JSON object")
    found = json.loads(text[start : end + 1])
    if not isinstance(found, dict):
        raise ValueError("the reply's JSON is not an object")
    return found


def wav_chunks(data: bytes, *, seconds: float, sample_rate: int) -> list[bytes]:
    """``data`` (any audio container) as mono 16-bit WAV pieces of at most ``seconds``."""
    import av

    pcm = bytearray()
    with av.open(io.BytesIO(data)) as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=sample_rate)
        for frame in container.decode(audio=0):
            for resampled in resampler.resample(frame):
                pcm.extend(bytes(resampled.planes[0])[: resampled.samples * 2])
        for resampled in resampler.resample(None):
            pcm.extend(bytes(resampled.planes[0])[: resampled.samples * 2])
    step = int(seconds * sample_rate) * 2
    pieces = []
    for start in range(0, len(pcm), step):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(sample_rate)
            out.writeframes(bytes(pcm[start : start + step]))
        pieces.append(buffer.getvalue())
    return pieces


#: Images are described by the model that prepares lessons, whatever model a session
#: teaches on (``LIMITS.session.providers.prepare``).
DESCRIBE_PROVIDER = PREPARE["provider"]


class ModelDeclined(RuntimeError):
    """The model's safeguards declined to look at the picture, and every fallback model
    did too: the picture is taught without what it shows, as one that could not be
    understood is."""


class MediaUnderstanding:
    """Transcribes a recording and describes an image with the worker's own providers."""

    def __init__(self, settings: Any, provider: str | None = None) -> None:
        self._settings = settings
        #: The ``LIMITS.enums.llmProvider`` member that describes images: the configured
        #: preparation provider (PREPARE_LLM_PROVIDER), unless the caller names one.
        self.provider = provider or getattr(settings, "prepare_provider", "") or (
            DESCRIBE_PROVIDER
        )
        #: What the two calls used, for the lesson's preparation record.
        self.usage = {"transcribedSeconds": 0.0, "describePromptTokens": 0,
                      "describeCompletionTokens": 0}

    def describe_row(self) -> dict[str, Any] | None:
        """The image descriptions so far as one model cost row; ``None`` when none ran."""
        if not self.usage["describePromptTokens"] and not self.usage["describeCompletionTokens"]:
            return None
        return {
            "provider": self.provider,
            "model": self._describe_model(),
            "inputTokens": int(self.usage["describePromptTokens"]),
            "cachedInputTokens": 0,
            "outputTokens": int(self.usage["describeCompletionTokens"]),
        }

    def _describe_model(self) -> str:
        if self.provider == "anthropic":
            if getattr(self._settings, "prepare_provider", "") == "anthropic":
                return getattr(self._settings, "prepare_model", "") or str(PREPARE["model"])
            return str(PREPARE["model"])
        return (
            getattr(self._settings, "deepseek_model", "") or PROVIDERS["llm"]["model"]
        )

    async def _look(
        self, prompt: str, data: bytes, mime_type: str, *, max_tokens: int, look: str
    ) -> str:
        """One call to the preparation model's vision input: ``prompt`` about the image
        ``data``, at ``look``'s effort (``lesson.prepare.effort``: describe, locate,
        confirm). On Claude thinking is adaptive, the call streams and a declined request
        runs again on the API's fallback model. Its tokens are counted with the
        descriptions (``describe_row``)."""
        if self.provider == "anthropic" and getattr(self._settings, "anthropic_api_key", ""):
            import anthropic

            key = getattr(self._settings, "anthropic_api_key", "")
            workspace = getattr(self._settings, "anthropic_workspace_id", "")
            headers = {"anthropic-workspace-id": workspace} if workspace else None
            claude = anthropic.AsyncAnthropic(
                api_key=key, default_headers=headers, max_retries=1
            )

            async def reply() -> Any:
                async with claude.beta.messages.stream(
                    model=self._describe_model(),
                    max_tokens=max_tokens,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": mime_type,
                                        "data": base64.b64encode(data).decode(),
                                    },
                                },
                                {"type": "text", "text": prompt},
                            ],
                        }
                    ],
                    thinking={"type": str(PREPARE["thinking"])},
                    output_config={"effort": str(LOOK["effort"][look])},
                    betas=[FALLBACK_BETA],
                    fallbacks=str(PREPARE["fallbacks"]),
                ) as stream:
                    return await stream.get_final_message()

            answer = await asyncio.wait_for(
                reply(), timeout=float(LOOK["describeTimeoutSeconds"])
            )
            usage = answer.usage
            read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
            written = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
            self.usage["describePromptTokens"] += int(usage.input_tokens or 0) + read + written
            self.usage["describeCompletionTokens"] += int(usage.output_tokens or 0)
            if answer.stop_reason == "refusal":
                raise ModelDeclined("the picture was declined by the model's safeguards")
            return " ".join(
                block.text for block in answer.content if getattr(block, "type", "") == "text"
            )
        from openai import AsyncOpenAI

        gemini_key = getattr(self._settings, "gemini_api_key", "")
        groq_key = getattr(self._settings, "groq_api_key", "")
        deepseek_key = getattr(self._settings, "deepseek_api_key", "")
        key = gemini_key or groq_key or deepseek_key
        if not key:
            raise ValueError("GEMINI_API_KEY, GROQ_API_KEY, DEEPSEEK_API_KEY, or ANTHROPIC_API_KEY is required to describe a lesson image")

        if gemini_key:
            is_gemini = True
            base_url = getattr(self._settings, "gemini_base_url", "https://generativelanguage.googleapis.com/v1beta/openai/")
            model = getattr(self._settings, "gemini_model", "gemini-2.5-flash")
            extra_body = None
        elif groq_key:
            is_gemini = False
            base_url = getattr(self._settings, "groq_base_url", "https://api.groq.com/openai/v1")
            model = "llama-3.2-11b-vision-preview"
            extra_body = None
        else:
            is_gemini = False
            base_url = PROVIDERS["llm"]["baseUrl"]
            model = self._describe_model()
            extra_body = {"thinking": {"type": PROVIDERS["llm"]["thinking"]}}
        response = await asyncio.wait_for(
            client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": image}},
                        ],
                    }
                ],
                max_tokens=min(max_tokens, int(PROVIDERS["llm"]["maxOutputTokens"])),
                extra_body=extra_body,
            ),
            timeout=float(LOOK["describeTimeoutSeconds"]),
        )
        if response.usage is not None:
            self.usage["describePromptTokens"] += int(response.usage.prompt_tokens or 0)
            self.usage["describeCompletionTokens"] += int(response.usage.completion_tokens or 0)
        return response.choices[0].message.content or ""

    async def transcribe(self, data: bytes, mime_type: str) -> str:
        import aiohttp

        key = getattr(self._settings, "sarvam_api_key", "")
        if not key:
            raise ValueError("SARVAM_API_KEY is required to transcribe a lesson recording")
        rate = int(SESSION["sarvam"]["sttSampleRateHz"])
        pieces = await asyncio.to_thread(
            wav_chunks, data, seconds=float(LOOK["transcribeChunkSeconds"]), sample_rate=rate
        )
        timeout = aiohttp.ClientTimeout(total=float(LOOK["transcribeTimeoutSeconds"]))
        heard: list[str] = []
        async with aiohttp.ClientSession(timeout=timeout) as http:
            for piece in pieces:
                form = aiohttp.FormData()
                form.add_field("file", piece, filename="audio.wav", content_type="audio/wav")
                form.add_field("language_code", SARVAM_AUTO_LANGUAGE)
                form.add_field("model", PROVIDERS["speechIn"]["batchModel"])
                async with http.post(
                    SARVAM_STT_URL, data=form, headers={"api-subscription-key": key}
                ) as response:
                    if response.status != 200:
                        raise RuntimeError(f"transcription failed with status {response.status}")
                    body = await response.json()
                heard.append(" ".join(str(body.get("transcript") or "").split()))
                # 44 bytes of WAV header; two bytes a sample.
                self.usage["transcribedSeconds"] += max(0, len(piece) - 44) / 2 / rate
        return " ".join(part for part in heard if part)[: int(LOOK["maxAboutChars"])]

    async def describe(self, data: bytes, mime_type: str) -> str:
        text = await self._look(
            DESCRIBE_PROMPT.format(words=LOOK["describeMaxWords"]), data, mime_type,
            max_tokens=int(LOOK["describeMaxOutputTokens"]), look="describe",
        )
        return " ".join(text.split())[: int(LOOK["maxAboutChars"])]

    async def locate(self, data: bytes, mime_type: str, about: str) -> Located | None:
        """Where the features of a chart picture are, so the tutor can ring one: ``None``
        for a picture its description (``about``) does not call a chart or a graph, or one
        the model says is not a bar, pie or line chart. Code finds every area of one solid
        colour (``chart_rings.solid_regions``) and draws them numbered on the picture; two
        calls at most follow. The first says what each numbered area is, by the labels the
        picture prints, and places a line graph's points (``LOCATE_PROMPT``); code keeps
        the features that hold together (``chart_rings.checked_features``). The second
        looks at the kept boxes drawn again in another order and names each
        (``CONFIRM_PROMPT``); a box it names as anything else is dropped
        (``chart_rings.confirmed``). A call that fails raises: the picture is then taught
        with no rings."""
        if not called_a_chart(about):
            return None
        width, height = await asyncio.to_thread(picture_size, data)
        regions = await asyncio.to_thread(solid_regions, data)
        seed = hashlib.sha256(data).hexdigest()
        picture, numbered = await asyncio.to_thread(
            overlay, data, [region.box for region in regions], seed=seed
        )
        reply = json_reply(
            await self._look(
                LOCATE_PROMPT.format(about=" ".join(about.split())), picture, "image/png",
                max_tokens=int(RINGS["locateMaxOutputTokens"]), look="locate",
            )
        )
        ink = None
        if str(reply.get("kind") or "").strip().casefold() == LINE_KIND:
            ink = await asyncio.to_thread(ink_in, data)
        kind, kept, rejected = checked_features(reply, regions, numbered, about, ink=ink)
        if not kind:
            return None
        if kept:
            second, renumbered = await asyncio.to_thread(
                overlay, data, [candidate.box for candidate in kept], seed=seed + "/second"
            )
            names = "; ".join(f'"{name}"' for name in sorted(c.name for c in kept))
            answer = json_reply(
                await self._look(
                    CONFIRM_PROMPT.format(names=names), second, "image/png",
                    max_tokens=int(RINGS["confirmMaxOutputTokens"]), look="confirm",
                )
            )
            kept, refused = confirmed(answer, renumbered, kept)
            rejected += refused
        return Located(kind, width, height, kept, rejected)


__all__ = [
    "CONFIRM_PROMPT",
    "LOCATE_PROMPT",
    "MediaUnderstanding",
    "ModelDeclined",
    "json_reply",
    "wav_chunks",
]
