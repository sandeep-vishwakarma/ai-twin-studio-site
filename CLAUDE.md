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
1. identification — free signals every scan (`sources/feeds.py`: Google Trends RSS per channel-language country +
   each channel's `rss_feeds` → Signal) + YouTube trends when quota allows (charts + each channel's own niche searches
   `search:<slug>:<q>`) → `router.py` sends every SHARED trend (Google Trends, charts) to at most ONE channel
   (`topic_include`/`topic_exclude` first, then LLM fit ≥ 6) → LLM → Topic ideas per channel
2. reels — per channel in priority order (top 3 every 2 h, next 4 every 6 h, rest 12 h): benchmark creators' uploads
   (1 unit) + keyword search for top channels when quota allows + routed chart Shorts → keep Shorts ≤ 3 min, ≤ 7 days,
   channel language → `breakout_score` (views/h × views÷subscribers × engagement × acceleration) → LLM reads metadata
   only (hook, format, original angle) → Topic for that channel; a reel never feeds two channels. Hook/format counts
   become the channel's `playbook()` in its writing prompt (`learning.prompt_block`)
3. planning — `scheduler.py` shares the Mac's `daily_compute_hours` by channel priority (guaranteed Shorts → due long
   videos → extra Shorts → community) using Settings' work-minutes per item; plans within each channel's targets
4. post_maker — LLM writes sentences → fact-check pass → `_fit_length` → segmenter → shots. Voices `verified` items
   (`ctx.tts_for(channel)`: your clone via shared `MlxVoiceClone` + per-channel `VoiceStyle` energy, or Kokoro; Whisper
   QA with automatic rewording `_rephrase`; intro "I'm Sandeep" inserted after the hook by `add_intro`) and renders
   (stock clips unique across the network for 60 days; channel name corner bug + intro name card + end card via
   `brand_for` / `compose.add_branding`)
5. content_verify — cross-channel duplicate guard first (`safety/similarity.py`, 5-word-shingle Jaccard ≥ 0.3 vs any
   script in 60 days → one rewrite with a new angle, then blocked); then `safety/policy.py` rules + grounded LLM review
6. uploader — only `approved`, skips paused channels; per-channel token (`channels.token_path`);
   `containsSyntheticMedia` from the voice actually used (`is_synthetic`: own cloned voice → False)
7. guardian — pauses a channel (sets `paused_reason`) on 3+ blocks in 24 h or a rejected/removed upload (6-hourly check)
8. maintenance (daily) — deletes working files 3 days after publishing (final.mp4 after 30), DB backup (14 kept), log rotation
9. manager — cycle under a cross-process lock; publish lock for `quick()` (every minute): Telegram taps and typed
   commands (/channels /pause /resume /stop /start), veto-window auto-approval (`auto_approve_due`, spaced by
   `min_upload_gap_hours`), upload, send finished items (with the auto-publish time)

Status flow: planned → scripted → verified|blocked → voiced → rendered → awaiting_approval → approved → published.
Every status change is a VideoEvent with an actor (agent name or "you (phone|portal|cli)" or "autopilot (…)").

## Channels (`src/channels.py`, table `channels`; portal › Channels; `twin channel list|add|set|rank|lang|pause|resume`)
- The unit of everything: niche, language (new channels default to Hindi), priority_rank, volume, voice (own|ai),
  intro, branding, publish_mode (veto_window default | auto | manual), trend/reel settings, pause. Seeded from the old
  per-language settings: `main-en` (English channel) and `aiguru-hi` (AIguruHindi). All edits go through
  `channels.update` (validates; a language change needs a voice sample and sets old-language ideas aside).
- `src/languages.py` keeps only language traits (writing style, fonts, Whisper, Kokoro lang, disclosure wording).
- Videos/Topics/TrendItems carry `channel` (slug); legacy rows were backfilled from `language` (db.migrate).

## Autopilot & portal
- `twin autopilot on|off|status` installs launchd jobs com.aitwinstudio.{manager (30 min), approvals (1 min), portal}.
- Portal = FastAPI `src/portal/api.py` (+ settings_store.py: whitelisted .env editing, stats.py: charts/health) and
  React app `portal/` (Vite + Tailwind + TanStack Query + Recharts). Heavy jobs started from the portal run as
  separate `twin` processes. Rebuild UI with `cd portal && npm run build`; restart: `launchctl kickstart -k gui/$UID/com.aitwinstudio.portal`.

## Self-improvement (`src/learning.py`, `src/finetune.py`, agents `analytics` + `finetune`)
- Signals: your approve/reject (+ reason via Telegram follow-up buttons or portal), guardrail/verify/voice-QA
  failures, YouTube stats (analytics agent every 6 h, OAuth per channel so Private uploads count too).
- Used immediately: `learning.prompt_block` (top scripts as examples + lessons) in writer prompts, lessons in
  planning, `topic_boost` (0.7–1.3×) in topic scoring. Writer checks also run Content Verify's hard rules.
- Fine-tuning: accepted writing steps are saved per item (`training_pairs.jsonl`); approved items become data.
  At ≥ FINETUNE_MIN_EXAMPLES (60) the Manager trains a LoRA with `mlx_lm lora` on Qwen/Qwen3-8B-MLX-4bit
  (≤ every 3 days, 20+ new examples), evaluates base vs tuned on held-out prompts and promotes only if better.
  Ollama can't load LoRA adapters any more (removed in 0.34.1), so the tuned writer runs in-process via MLX
  (`llm.RoutedLLM`: trained kinds → tuned, everything else/failures → Ollama). `twin learn status|train|use-base`.

## Conventions
- Small local model: code owns structure (segment lengths, alternation, counts, shot fields), the LLM only writes
  content. Every LLM call has an output cap + timeout (`src/llm.py`; thinking disabled for qwen3 & co.).
- Columns added to existing tables go in `db.ADDED_COLUMNS`; datetimes are timezone-aware UTC; JSON columns edited
  in place are saved via `flag_modified` in `set_video_status`.
- Text that will be spoken goes through `segmenter.speakable` (strips emoji/hashtags, keeps Devanagari vowel signs).
- `seeds/`, `data/`, `secrets/`, `.env` are git-ignored personal data. Never print or commit keys/tokens.
