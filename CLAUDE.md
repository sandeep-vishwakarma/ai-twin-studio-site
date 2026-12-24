# CLAUDE.md — AI Twin Studio

Local-first pipeline that turns 5–10 seed recordings of the owner into a digital twin (cloned voice +
lip-synced face), generates short/long videos with AI B-roll, and publishes to YouTube, Instagram and
Facebook after human approval. Source plan: AI_Digital_Twin_Automation_Plan.pdf.

## Environment
- Apple M5, 16 GB unified memory → plan tier "16–18 GB": Chatterbox TTS, MuseTalk 1.5 MLX, FLUX.2 Klein 4B,
  LTX-2.3 int4 --low-ram. One heavy model at a time — `llm.unload()` frees Ollama before MLX stages.
- Conda env `aitwin_env312` (Python 3.12 + FFmpeg 9 from conda-forge); deps via uv into it:
  `source ~/miniconda3/etc/profile.d/conda.sh && conda activate aitwin_env312 && UV_PROJECT_ENVIRONMENT=$CONDA_PREFIX uv sync --all-extras`
- Agents' brain: local Ollama (`~/ollama`, shared with the healthcare project), model `qwen2.5:7b` (OLLAMA_MODEL).
- Channel Google account: mysocialsiteincome@gmail.com (OAuth sign-in via `twin auth-youtube`; secrets/ is git-ignored).

## Commands (run from the project root)
- `twin doctor` · `twin ingest` · `twin status` · `twin run [--loop --every 30]` · `twin agent <name>`
- `twin trends` · `twin library` · `twin blocked` · `twin approve|reject|unblock <id>` · `twin auth-youtube`
- Portal: `twin portal` → http://127.0.0.1:8100 (FastAPI `src/portal/api.py` + React app in `portal/`, `npm run build`)
- Tests: `python -m pytest` (fakes for LLM / YouTube / Telegram / MLX; `-m mlx` runs the real voice models)
- Lint: `ruff check . && ruff format .`

## Agents (`src/agents/`, run in order by the Manager; each reads/writes DB state, never calls another)
1. identification — YouTube Data API trends (metadata only) → momentum score → TrendItem → LLM → Topic ideas
2. planning — tops up quotas (shorts/day, long & community/week) from best ideas → Video(planned, plan)
3. post_maker — LLM writes sentences; `planner/segmenter.py` builds 11–20-word avatar/b_roll segments; LLM writes
   one shot per b_roll; community posts; thumbnails; later voices `verified` items (mlx-audio + mlx-whisper QA)
4. content_verify — `safety/policy.py` hard rules block (children, nudity, violence, gambling/money games, piracy,
   hacking, personal data, fake endorsements); LLM review blocks only with a quote found in the content, otherwise
   warns; requires AI disclosure. India: IT Act 67/67A/67B/66D/66E/69A, IT Rules 2021 r.3(1)(b) + 2026 SGI labels,
   Online Gaming Act 2025.
5. uploader — only `approved` items; `CONTAINS_SYNTHETIC_MEDIA = True` is a constant
6. manager — cycle with a cross-process lock, Telegram approvals, reports; logs AgentRun + VideoEvent (actor)

Status flow: planned → scripted → verified|blocked → voiced → rendered → awaiting_approval → approved → published.
Not built yet: Phase 3 renderer (MuseTalk lip-sync, FLUX/LTX B-roll with `policy.NEGATIVE_PROMPT`, FFmpeg
compositor with a visible on-screen AI label, frame-level safety check), launchd scheduling.

## Conventions
- Small local model: code owns structure (segment lengths, alternation, counts), the LLM only writes content.
  Every LLM call has an output cap + timeout (`src/llm.py`); validate everything with Pydantic + guardrails.
- Schema changes to existing tables go in `db.MIGRATIONS`; datetimes are timezone-aware UTC.
- `seeds/`, `data/`, `secrets/`, `.env` are git-ignored personal data.
