# AI Twin Studio

Local Apple Silicon pipeline: seed recordings → digital twin → scripted videos → approval → YouTube / Instagram / Facebook.

## Setup
```bash
conda create -n aitwin_env -c conda-forge python=3.11 ffmpeg
conda activate aitwin_env
pip install -r requirements.txt
cp .env.example .env        # set NICHE; API keys come in later phases
python -m src.cli doctor
```

## Phase 1: build your twin
1. Record **5–10 videos**, each 30 s to 2 min, and put them in `seeds/`:
   - soft front light at eye level; head and shoulders centred; phone in portrait (9:16)
   - quiet room, mic close, **no music**
   - **1–2 s closed-mouth pauses between sentences**, which is where face loops get cut
   - 2–3 different shirts or slightly different camera angles across the takes
2. `python -m src.cli ingest`
3. Check `data/twin/`: listen to `voice_ref.wav`, watch `face_loops/`, and read the warnings in `twin_manifest.json`.

## Roadmap
- [x] Phase 1: foundation, SQLite state, seed ingestion
- [ ] Phase 2: Claude script planner + Chatterbox voice clone + mlx-whisper QA/timestamps
- [ ] Phase 3: MuseTalk-MLX lip-sync, ComfyUI B-roll, FFmpeg 9:16 compositor with captions
- [ ] Phase 4: Telegram approval bot, YouTube Data API v3 + Meta Graph API publishers
- [ ] Phase 5: launchd scheduling, weekly 8–15 min long-form compilation
