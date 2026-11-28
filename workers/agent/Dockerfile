FROM python:3.12-slim AS runtime
WORKDIR /app
COPY workers/agent/pyproject.toml ./pyproject.toml
# Cache provider dependencies independently of worker edits. Read requirements
# from the package authority rather than maintaining a second dependency list.
RUN python -c "import pathlib, subprocess, sys, tomllib; p = tomllib.loads(pathlib.Path('pyproject.toml').read_text()); subprocess.check_call([sys.executable, '-m', 'pip', 'install', '--no-cache-dir', *p['project']['dependencies'], *p['build-system']['requires']])"
# LiveKit's multilingual end-of-turn detector is a local model. Production
# workers must contain its weights and language manifest before they accept a
# job; downloading them on the session path is both fragile and high-latency.
RUN python -m livekit.agents download-files
# After the dependencies, so a changed limit or prompt rebuilds seconds of image, not all of it.
# AGENTS.md marks the repository root for the worker's configuration loader.
COPY AGENTS.md ./AGENTS.md
COPY packages/contracts/limits.json ./packages/contracts/limits.json
COPY workers/agent/src ./src
RUN pip install --no-cache-dir --no-deps --no-build-isolation .
# Provider mode comes from compose / operator env — do not hardcode mocks here.
CMD ["python", "-m", "tutor_agent", "start"]

# Native inference tests run in Linux; test dependencies never enter production.
FROM runtime AS verification
RUN pip install --no-cache-dir ".[dev]"

FROM runtime AS production
