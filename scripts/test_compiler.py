"""Directly test the lesson compiler model against the configured API."""

import asyncio
import os
import sys
from pathlib import Path

# Add worker src to path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "workers" / "agent" / "src"))

from tutor_agent.config import get_settings
from tutor_agent.lesson.compiler import CompileReport
from tutor_agent.plugins.compiler_llm import build_compiler_model

async def main():
    s = get_settings()
    print("=" * 60)
    print("AI TUTOR - COMPILER DIAGNOSTIC TEST")
    print("=" * 60)
    print(f"GROQ_API_KEY set:      {bool(s.groq_api_key)} (length: {len(s.groq_api_key)}, starts with gsk: {s.groq_api_key.startswith('gsk_')})")
    print(f"GROQ_MODEL:            {s.groq_model}")
    print(f"GROQ_BASE_URL:         {s.groq_base_url}")
    print(f"GEMINI_API_KEY set:    {bool(s.gemini_api_key)}")
    print(f"GEMINI_MODEL:          {s.gemini_model}")
    print(f"ANTHROPIC_API_KEY set: {bool(s.anthropic_api_key)}")
    print("-" * 60)

    try:
        model = build_compiler_model(s)
        provider = getattr(model, "provider", type(model).__name__)
        model_name = getattr(model, "model", "unknown")
        print(f"Active Compiler:       [{provider}] using model [{model_name}]")
        print("Sending test JSON completion request...")

        report = CompileReport()
        result = await model(
            system="You are a helpful assistant. You must output valid JSON.",
            messages=[{"role": "user", "content": 'Respond with JSON only: {"status": "success", "message": "compiler is working"}'}],
            stage="plan",
            report=report,
        )

        print("\n>>> TEST PASSED! <<<")
        print(f"Provider [{provider}] successfully replied: {result}")
        print("=" * 60)
    except Exception as exc:
        print("\n>>> TEST FAILED! <<<")
        print(f"Error Type:    {type(exc).__name__}")
        print(f"Error Message: {exc}")
        print("=" * 60)

if __name__ == "__main__":
    asyncio.run(main())
