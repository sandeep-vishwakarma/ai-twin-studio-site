# AI Twin Studio

A local, multi-agent YouTube content studio for an Apple Silicon Mac. It finds what's trending,
plans original videos, writes and fact-checks scripts, voices them, edits them with stock footage,
checks everything against safety and Indian IT rules, and uploads only what **you** approve, from
your phone (Telegram) or the web portal.

Two channels, two language lanes: **English** and **Hindi (Hinglish, AIguruHindi)**.

## How it works

```
Identification ─► Planning ─► Post Maker (write) ─► Content Verify ─► Post Maker (voice + render) ─► You approve ─► Uploader
   trends            plans        script, fact-check      safety + law        AI voice, captions, stock        Telegram /       YouTube
   → topic ideas     per lane     community posts         (blocks unsafe)     footage, hook, CTA, label        portal           (private first)
                                   ▲                                                                                        
                         Manager runs the cycle every 30 min (autopilot) and coordinates everything
```

| Agent | What it does |
|---|---|
| **Identification** | Scans YouTube (charts for US/IN/GB + niche searches in English and Hindi), scores momentum, filters spam, and turns trends into *original* topic ideas per language |
| **Planning** | Meets your targets (Shorts/day, long videos and community posts/week, per language) using the best unused ideas |
| **Post Maker** | Writes the voice-over, fact-checks claims and rewrites shaky ones, splits it into 5–8 s sections, picks a stock shot per section, voices it (Kokoro), checks every section with Whisper, renders 1080×1920 (Shorts) or 1920×1080 (long) with word-highlighted captions, a hook title, an end call-to-action and a permanent AI label |
| **Content Verify** | Blocks content involving children, nudity, violence, gambling/real-money games, piracy, hacking, personal data or fake endorsements (English + Hindi rules), plus an evidence-grounded AI review with a second-opinion check |
| **Uploader** | Uploads approved videos to the right channel, with YouTube's synthetic-content flag, AI disclosure, language tags and chapters |
| **Manager** | Runs the cycle, sends finished items to your phone, applies your taps, reports problems (without spamming) |

## Daily use

* **Approve videos** on Telegram (✅ Approve / ❌ Reject) or in the portal.
* **Portal:** http://127.0.0.1:8100: dashboard and charts, every post with its full history, trends, the topic library (add your own topics), the control room (run agents, pause autopilot, logs, health) and settings.
* **Autopilot:** `twin autopilot status | on | off`. It survives reboots; your Mac must be awake.

## Commands

```bash
conda activate aitwin_env312
twin doctor                 # check setup
twin status                 # pipeline at a glance
twin run                    # one full cycle now
twin agent <name>           # identification | planning | post_maker | content_verify | uploader
twin trends | library       # research
twin approve|reject|unblock <id>
twin auth-youtube [--lang hi]
twin telegram-setup
twin autopilot on|off|status
twin portal
```

## Setup (already done on this Mac)

1. `conda create -n aitwin_env312 -c conda-forge python=3.12 ffmpeg uv`, then
   `UV_PROJECT_ENVIRONMENT=$CONDA_PREFIX uv sync --all-extras`
2. Ollama with `qwen3:8b` (or `qwen2.5:7b`) at `~/ollama`
3. `.env` (see `.env.example`): YouTube API key, Pixabay key, Telegram bot token
4. `secrets/youtube_client_secret.json` (Google Cloud OAuth, Desktop app), then `twin auth-youtube` and `twin auth-youtube --lang hi`
5. `twin telegram-setup`, then `twin autopilot on`
6. `cd portal && npm install && npm run build`

## Optional extras

* **Background music:** put royalty-free tracks (`.mp3`/`.m4a`/`.wav`) in `data/music/`. They're mixed quietly under the voice and duck automatically while it speaks. Volume is set in Settings.
* **Your own face and voice (twin mode):** record 5–10 seed videos in `seeds/`, run `twin ingest`, then set the presenter to `twin` (lip-sync rendering is still to be built).

## Safety and compliance

Nothing is uploaded without your approval, and uploads start **private**. Every video carries
YouTube's altered/synthetic flag, an AI disclosure in the description and a visible on-screen AI label
(India IT Rules 2026). Content Verify blocks categories under IT Act s.67/67A/67B, 66D, 66E, 69A,
IT Rules 2021 r.3(1)(b) and the Online Gaming Act 2025. This is an automated safety net, not legal
advice: you remain the final reviewer.

## Development

`python -m pytest` (fast, uses fakes) · `python -m pytest -m mlx` (real voice models) ·
`ruff check . && ruff format .` · portal: `cd portal && npm run dev` (proxies to :8100)
