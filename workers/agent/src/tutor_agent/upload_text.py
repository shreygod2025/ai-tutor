"""Resource-bounded child process for extracting text from a learner's short PDF."""

from __future__ import annotations

import io
import json
import sys

from tutor_agent.limits import UPLOAD


def main() -> None:
    if sys.platform != "win32":
        import resource

        # Linux deployment enforces the address-space cap. macOS exposes RLIMIT_AS
        # but rejects this limit; local extraction still has CPU, wall-time,
        # input-size and page-count bounds.
        if sys.platform.startswith("linux"):
            resource.setrlimit(resource.RLIMIT_AS, (UPLOAD["extractionMemoryBytes"],) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (UPLOAD["extractionTimeoutSeconds"],) * 2)
    from pypdf import PdfReader

    data = sys.stdin.buffer.read(UPLOAD["maxBytes"] + 1)
    if len(data) > UPLOAD["maxBytes"]:
        raise ValueError("upload too large")
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted or len(reader.pages) > UPLOAD["maxPdfPages"]:
        raise ValueError("PDF outside upload policy")
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if not text.strip():
        raise ValueError("PDF has no selectable text; provide a screenshot or text")
    print(json.dumps(text[: UPLOAD["maxExtractedChars"]]))


if __name__ == "__main__":
    main()
