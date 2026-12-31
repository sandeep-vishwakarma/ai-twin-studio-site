"""Command line entry point: `twin <command>` (or `python -m src.cli <command>`)."""

import contextlib
import logging
from typing import Annotated

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from src import db
from src.config import get_settings

app = typer.Typer(
    help="AI Twin Studio — multi-agent YouTube content pipeline (local, Apple Silicon).", no_args_is_help=True
)
console = Console()


@app.callback()
def _setup(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    db.current_actor.set("you (cli)")
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(message)s",
        handlers=[RichHandler(console=console, show_path=False)],
    )
    for noisy in ("httpx", "googleapiclient.discovery_cache"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


@app.command()
def doctor() -> None:
    """Check hardware tier, tools and configuration."""
    from src.doctor import run_doctor

    raise typer.Exit(run_doctor(console))


@app.command()
def ingest(max_loops: Annotated[int, typer.Option(help="face loops to keep")] = 10) -> None:
    """Phase 1: build voice_ref.wav + face_loops/ from seeds/."""
    from src.ingest.prepare_twin import prepare_twin

    s = get_settings()
    with console.status(f"Ingesting seeds from {s.seeds_path} …"):
        try:
            m = prepare_twin(s.seeds_path, s.twin_path, s.db_path, max_loops=max_loops)
        except (FileNotFoundError, ValueError) as e:
            console.print(f"[red]✗[/] {e}")
            raise typer.Exit(1) from e
    v = m["voice_ref"]
    console.print(
        f"[green]✓[/] voice_ref.wav  {v['duration_s']:.1f}s from {v['source']} @ {v['start_s']:.1f}s"
        f" ({v['meta']['speech_s']:.1f}s of speech)"
    )
    table = Table("face loop", "source", "seconds", title=f"{len(m['face_loops'])} face loops")
    for loop in m["face_loops"]:
        table.add_row(loop["path"].rsplit("/", 1)[-1], loop["source"], f"{loop['duration_s']:.1f}")
    console.print(table)
    for w in m["warnings"]:
        console.print(f"[yellow]![/] {w}")
    console.print(f"Manifest: {s.twin_path / 'twin_manifest.json'}")


def _manager():
    from src.agents.base import Context
    from src.agents.manager import Manager

    return Manager(Context(get_settings()))


def _stay_awake() -> None:
    """Keep the Mac awake while production runs: during this cycle and for 35 minutes after it, so the next
    cycle (every 30 min) starts and takes over. Uses macOS `caffeinate` (-i idle sleep; -s system sleep while on
    power). The display may still sleep; closing the lid on battery still sleeps the Mac."""
    import os
    import shutil
    import subprocess
    import sys

    if (
        sys.platform != "darwin"
        or not (exe := shutil.which("caffeinate"))
        or os.environ.get("AITWIN_NO_CAFFEINATE")
    ):
        return
    hold = f"{exe} -i -s -w {os.getpid()}; exec {exe} -i -s -t {STAY_AWAKE_AFTER_S}"
    with contextlib.suppress(OSError):
        subprocess.Popen(
            ["/bin/sh", "-c", hold],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # outlives this cycle
        )


STAY_AWAKE_AFTER_S = 35 * 60


@app.command()
def run(
    loop: Annotated[bool, typer.Option(help="keep running, one cycle every --every minutes")] = False,
    every: Annotated[float, typer.Option(help="minutes between cycles")] = 30,
) -> None:
    """Manager: run one full cycle of all agents (or loop forever)."""
    db.current_actor.set("manager")
    _stay_awake()
    m = _manager()
    if loop:
        console.print(f"Manager running every {every:g} min — Ctrl-C to stop")
        m.run_forever(every)
    for report in m.run_while_busy():  # back-to-back cycles while videos are being made
        for line in report:
            console.print(line)
    _thumbnail_backfill(m)


def _thumbnail_backfill(m) -> None:
    """After the cycles: a few new thumbnails / covers for older videos on verified channels (cloud writer
    only, and a large quota reserve so uploads never wait for it)."""
    from src import thumbnails as th

    try:
        for line in th.backfill(m.ctx, limit=THUMB_BACKFILL_PER_RUN, reserve_units=THUMB_BACKFILL_RESERVE):
            console.print(f"🖼 {line}")
    except Exception as e:  # never let it fail the run
        console.print(f"🖼 thumbnail backfill skipped: {e}")


THUMB_BACKFILL_PER_RUN = 4
THUMB_BACKFILL_RESERVE = 3000  # units of today's YouTube quota it never touches


@app.command()
def learn(action: Annotated[str, typer.Argument(help="status | train | use-base")] = "status") -> None:
    """Self-improvement: lessons learned, training data collected, fine-tuned model status."""
    from src import finetune, learning

    s = get_settings()
    if action == "train":
        db.current_actor.set("you (cli)")
        entry = finetune.run(s, log=console.print)
        console.print(entry)
        return
    if action == "use-base":
        finetune.use_base(s)
        console.print("[green]✓[/] writing with the base model again")
        return
    st = finetune.status(s)
    console.print(
        f"Training data: [bold]{st['examples']}[/] / {st['needed']} approved examples "
        f"({'ready' if st['ready'] else 'collecting'}) · base {st['base_model']}"
    )
    console.print(
        f"Active fine-tuned model: {st['active_adapter'] or 'none (Ollama ' + s.ollama_model + ')'}"
    )
    for h in st["history"]:
        console.print(
            f"  {h['version']}  base {h['base_score']:.2f} → tuned {h['tuned_score']:.2f}  promoted={h['promoted']}"
        )
    from src import channels

    for ch in channels.all_channels(s):
        if ls := learning.lessons(s, ch.slug):
            console.print(f"Lessons ({ch.name}):")
            for line in ls:
                console.print(f"  • {line}")


@app.command()
def approvals() -> None:
    """Quick pass (autopilot runs it every minute): your Telegram taps → upload approved videos."""
    db.current_actor.set("manager")  # automated, not you (taps are still recorded as "you (phone)")
    for line in _manager().quick():
        console.print(line)
    from src import autopilot as ap

    with contextlib.suppress(Exception):  # never let the watchdog break the approvals pass
        if ap.kick_manager_if_overdue(get_settings()):
            console.print("⏰ no Manager cycle for a while (timer lost after sleep?) — started one")


@app.command()
def autopilot(
    action: Annotated[str, typer.Argument(help="on | off | status")] = "status",
    every: Annotated[int, typer.Option(help="minutes between Manager cycles")] = 30,
) -> None:
    """Run the agents in the background with macOS launchd (survives closing the terminal and reboots)."""
    from src import autopilot as ap

    s = get_settings()
    if action == "on":
        jobs = ap.install(s, every)
        console.print(
            f"[green]✓[/] autopilot on: {', '.join(jobs)} — Manager every {every} min, approvals every minute"
        )
        console.print(
            f"  logs: {s.data_path / 'logs'} · portal: http://127.0.0.1:8100 · stop: twin autopilot off"
        )
    elif action == "off":
        removed = ap.uninstall()
        console.print(f"[green]✓[/] autopilot off ({', '.join(removed) or 'nothing was installed'})")
    else:
        for name, state in ap.status().items():
            console.print(f"  {name:<10} {state}")


@app.command()
def agent(
    name: Annotated[
        str, typer.Argument(help="identification | planning | post_maker | content_verify | uploader")
    ],
) -> None:
    """Run a single agent once."""
    from src.agents.manager import AGENTS

    if name not in AGENTS:
        console.print(f"[red]✗[/] unknown agent {name!r} — choose from {', '.join(AGENTS)}")
        raise typer.Exit(1)
    m = _manager()
    result = m.run_agent(name)
    for line in m.report:
        console.print(line)
    raise typer.Exit(0 if result.ok else 1)


@app.command()
def trends(limit: int = 20) -> None:
    """Top trending YouTube videos the Identification agent has seen."""
    from sqlmodel import col, select

    s = get_settings()
    with db.session(s.db_path) as ses:
        items = ses.exec(select(db.TrendItem).order_by(col(db.TrendItem.score).desc()).limit(limit)).all()
    table = Table("score", "views/h", "type", "title", "channel", title="Trending now")
    for it in items:
        kind = "short" if it.is_short else f"{it.duration_s // 60}m"
        table.add_row(
            f"{it.score:.2f}", f"{it.views_per_hour:,.0f}", kind, it.title[:60], it.channel_title[:20]
        )
    console.print(table)


@app.command()
def library(limit: int = 30) -> None:
    """Topic ideas in the content library, best first."""
    from sqlmodel import col, select

    s = get_settings()
    with db.session(s.db_path) as ses:
        topics = ses.exec(select(db.Topic).order_by(col(db.Topic.score).desc()).limit(limit)).all()
    table = Table("id", "score", "format", "status", "title", "why trending", title="Content library")
    for t in topics:
        table.add_row(
            str(t.id), f"{t.score:.2f}", t.format, t.status.value, t.title[:50], t.why_trending[:50]
        )
    console.print(table)


@app.command()
def approve(video_id: int) -> None:
    """Approve an item waiting for approval (same as tapping Approve / Posted on your phone)."""
    m = _manager()
    with db.session(get_settings().db_path) as ses:
        v = ses.get(db.Video, video_id)
    console.print(m.apply_decision("posted" if v and v.format == "community" else "approve", video_id))


@app.command()
def reject(video_id: int) -> None:
    """Reject an item waiting for approval."""
    console.print(_manager().apply_decision("reject", video_id))


@app.command()
def blocked() -> None:
    """Items Content Verify blocked, with the reasons."""
    s = get_settings()
    with db.session(s.db_path) as ses:
        items = db.videos_with_status(ses, db.VideoStatus.blocked)
    if not items:
        console.print("Nothing blocked.")
    for v in items:
        title = (v.script or {}).get("title") or (v.plan or {}).get("working_title", "")
        console.print(f"[red]#{v.id}[/] {v.format} “{title}”")
        for reason in (v.error or "").split("; "):
            console.print(f"    • {reason}")
        console.print(f"    report: {v.artifacts.get('verify_report', '-')}")


@app.command()
def unblock(video_id: int) -> None:
    """Override a Content Verify block after reading the report yourself (it still needs your approval)."""
    s = get_settings()
    with db.session(s.db_path) as ses:
        v = ses.get(db.Video, video_id)
        if v is None or v.status != db.VideoStatus.blocked:
            console.print(f"[red]✗[/] #{video_id} is not blocked")
            raise typer.Exit(1)
        db.set_video_status(ses, video_id, db.VideoStatus.verified, artifacts={"verify_override": "manual"})
    console.print(f"[green]✓[/] #{video_id} unblocked — it continues through voicing and your approval")


@app.command()
def portal(port: Annotated[int, typer.Option(help="port on localhost")] = 8100) -> None:
    """Open the web portal: live pipeline, full history and every detail of each post."""
    import uvicorn

    from src.portal.api import DIST, create_app

    if not DIST.exists():
        console.print("[yellow]![/] portal UI not built yet — run: cd portal && npm install && npm run build")
    console.print(f"Portal → [bold]http://127.0.0.1:{port}[/]  (Ctrl-C to stop)")
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


@app.command("telegram-setup")
def telegram_setup() -> None:
    """Link your Telegram: finds the chat you messaged your bot from, saves it to .env, sends a test."""
    import re

    import httpx

    from src.config import PROJECT_ROOT
    from src.services.telegram import Telegram

    s = get_settings()
    if not s.telegram_bot_token:
        console.print("[red]✗[/] put TELEGRAM_BOT_TOKEN=... in .env first (from @BotFather)")
        raise typer.Exit(1)
    api = f"https://api.telegram.org/bot{s.telegram_bot_token}/"
    me = httpx.get(api + "getMe", timeout=20).json()
    if not me.get("ok"):
        console.print(f"[red]✗[/] Telegram rejected the token: {me.get('description')}")
        raise typer.Exit(1)
    bot = me["result"]["username"]
    updates = httpx.get(api + "getUpdates", timeout=20).json().get("result", [])
    chats = [
        u["message"]["chat"] for u in updates if u.get("message", {}).get("chat", {}).get("type") == "private"
    ]
    if not chats:
        console.print(
            f"[yellow]![/] open https://t.me/{bot} in Telegram, tap Start (or send “hi”), then run this again"
        )
        raise typer.Exit(1)
    chat = chats[-1]
    env = PROJECT_ROOT / ".env"
    text = env.read_text()
    line = f"TELEGRAM_CHAT_ID={chat['id']}"
    text = (
        re.sub(r"^TELEGRAM_CHAT_ID=.*$", line, text, flags=re.M)
        if "TELEGRAM_CHAT_ID=" in text
        else text + f"\n{line}\n"
    )
    env.write_text(text)
    Telegram(s.telegram_bot_token, str(chat["id"])).send_text(
        "✅ AI Twin Studio is linked. Finished videos will arrive here with Approve / Reject buttons."
    )
    console.print(
        f"[green]✓[/] linked @{bot} to {chat.get('first_name', '')} (chat {chat['id']}) — check Telegram"
    )


@app.command("auth-youtube")
def auth_youtube(
    channel: Annotated[
        str, typer.Option("--channel", "--lang", help="channel slug (see `twin channel list`)")
    ] = "main-en",
) -> None:
    """Sign in once per channel (opens your browser — pick the right channel in Google's chooser)."""
    from src import channels
    from src.services.youtube import YouTubeConfigError, YouTubePublisher

    s = get_settings()
    pub = YouTubePublisher.from_channel(s, channels.get(s, channel))
    try:
        pub.authorize(interactive=True)
        ch = pub.channel()
    except YouTubeConfigError as e:
        console.print(f"[red]✗[/] {e}")
        raise typer.Exit(1) from e
    console.print(f"[green]✓[/] signed in — uploads will go to “{ch['snippet']['title']}”")


@app.command("clean-descriptions")
def clean_descriptions(
    extra: Annotated[
        list[str] | None, typer.Option("--id", help="also clean this video id (main-en channel)")
    ] = None,
) -> None:
    """Remove the 'AI-generated content: …' line from the descriptions of videos already on YouTube."""
    from sqlmodel import select

    from src.languages import LANGS
    from src.services.youtube import YouTubeConfigError, YouTubePublisher

    s = get_settings()
    with db.session(s.db_path) as ses:
        channel_of = {v.id: v.channel for v in ses.exec(select(db.Video))}
        pubs = ses.exec(
            select(db.Publication).where(
                db.Publication.platform == "youtube", db.Publication.status == "published"
            )
        ).all()
    ids: dict[str, list[str]] = {}
    for p in pubs:
        if p.external_id:
            ids.setdefault(channel_of.get(p.video_id) or "main-en", []).append(p.external_id)
    ids.setdefault("main-en", []).extend(extra or [])
    for code, vids in ids.items():
        pub = YouTubePublisher.from_settings(s, code)
        for vid in dict.fromkeys(vids):
            try:
                changed = pub.remove_from_description(vid, [lang.disclosure for lang in LANGS.values()])
            except YouTubeConfigError as e:
                console.print(f"[yellow]–[/] {vid} ({code}): {e}")
                continue
            except Exception as e:  # e.g. this channel's sign-in lacks the edit permission
                console.print(f"[red]✗[/] {vid} ({code}): {e} — run `twin auth-youtube --channel {code}`")
                continue
            console.print(f"[green]✓[/] {vid} ({code}): {'line removed' if changed else 'already clean'}")


@app.command()
def thumbnails(
    redraw: Annotated[bool, typer.Option(help="draw new-style thumbnails for older published videos")] = True,
    upload: Annotated[bool, typer.Option(help="set them on YouTube (verified channels only)")] = True,
    limit: Annotated[int, typer.Option(help="set at most N thumbnails")] = 20,
    channel: Annotated[str | None, typer.Option(help="only this channel (slug)")] = None,
) -> None:
    """Backfill: new thumbnails / Shorts covers for videos already on YouTube, on verified channels."""
    from src import thumbnails as th
    from src.agents.base import Context

    for line in th.backfill(Context(get_settings()), redraw, upload, limit, channel):
        console.print(line)


@app.command("memory-report")
def memory_report() -> None:
    """Send the Mac's memory status to Telegram (launchd runs this every 10 minutes)."""
    from src.memory_report import send

    console.print(send(get_settings()))


@app.command("channel-report")
def channel_report() -> None:
    """Send each channel's subscribers and views (with hourly and daily change) to Telegram (launchd: hourly)."""
    from src.channel_report import send

    console.print(send(get_settings()))


@app.command()
def status() -> None:
    """Twin, library and pipeline state at a glance."""
    from sqlmodel import func, select

    s = get_settings()
    with db.session(s.db_path) as ses:
        assets = db.twin_assets(ses)
        counts = db.status_counts(ses)
        ideas = ses.exec(select(func.count()).where(db.Topic.status == db.TopicStatus.idea)).one()
        trends_n = ses.exec(select(func.count()).select_from(db.TrendItem)).one()
        runs = {
            a: db.last_successful_run(ses, a)
            for a in ("identification", "planning", "post_maker", "uploader")
        }
    voice_ok = any(a.kind == "voice_ref" for a in assets)
    loops = sum(a.kind == "face_loop" for a in assets)
    console.print(f"Twin: voice {'[green]✓[/]' if voice_ok else '[red]✗[/]'}, {loops} face loops")
    console.print(f"Library: {trends_n} trending videos tracked, {ideas} unused topic ideas")
    for name, r in runs.items():
        console.print(
            f"  {name:<15} last ok run: {db.ist(r.started_at):%Y-%m-%d %H:%M} IST"
            if r
            else f"  {name:<15} never run"
        )
    table = Table("status", "items")
    for st in db.VideoStatus:
        if st in counts:
            table.add_row(st.value, str(counts[st]))
    console.print(table if counts else "Content: none yet")


if __name__ == "__main__":
    app()


# --- the channel network ---------------------------------------------------------------------

channel_app = typer.Typer(help="Your channels: list, add, rank, language, pause.", no_args_is_help=True)
app.add_typer(channel_app, name="channel")


@channel_app.command("list")
def channel_list() -> None:
    """Channels in priority order (1 = made first)."""
    from src import channels

    s = get_settings()
    table = Table("#", "slug", "name", "language", "on", "shorts/day", "long/wk", "voice", "status")
    for ch in channels.all_channels(s):
        table.add_row(
            str(ch.priority_rank), ch.slug, ch.name, ch.language, "✓" if ch.enabled else "–",
            f"{ch.min_shorts_per_day}–{ch.shorts_per_day}", str(ch.long_per_week), ch.voice_mode,
            f"paused: {ch.paused_reason}" if ch.paused_reason else "active",
        )  # fmt: skip
    console.print(table)


@channel_app.command("add")
def channel_add(
    slug: str,
    name: str,
    niche: Annotated[str, typer.Option(help="what the channel is about")],
    language: Annotated[str, typer.Option(help="hi (default) or en")] = "hi",
    rank: Annotated[int, typer.Option(help="priority, 1 = made first")] = 100,
) -> None:
    """Add a channel (off until you sign it in and enable it)."""
    from src import channels
    from src.languages import LANGS

    s = get_settings()
    if language not in LANGS:
        raise typer.BadParameter(f"language must be one of {', '.join(LANGS)}")
    channels.all_channels(s)  # seeds the original channels first
    with db.session(s.db_path) as ses:
        if ses.get(db.Channel, slug):
            raise typer.BadParameter(f"{slug} already exists")
        main = ses.get(db.Channel, "aiguru-hi")
        ses.add(db.Channel(
            slug=slug, name=name, niche=niche, language=language, priority_rank=rank, enabled=False,
            audience=LANGS[language].audience, presenter_name=main.presenter_name if main else "",
            intro=main.intro if main else "", token_file=f"youtube_token_{slug}.json",
        ))  # fmt: skip
    console.print(f"[green]✓[/] added {name} ({slug}) — sign it in: twin auth-youtube --channel {slug}")


@channel_app.command("set")
def channel_set(slug: str, field: str, value: str) -> None:
    """Change one setting, e.g. `twin channel set aiguru-hi shorts_per_day 2`."""
    from src import channels

    s = get_settings()
    if field not in channels.EDITABLE:
        raise typer.BadParameter(f"editable fields: {', '.join(sorted(channels.EDITABLE))}")
    msg = channels.update(s, channels.get(s, slug).slug, {field: value})
    console.print(f"[green]✓[/] {msg}")


@channel_app.command("rank")
def channel_rank(slug: str, rank: int) -> None:
    """Move a channel in your priority order (1 = made first)."""
    channel_set(slug, "priority_rank", str(rank))


@channel_app.command("lang")
def channel_lang(slug: str, language: str) -> None:
    """Change a channel's language (new videos only)."""
    channel_set(slug, "language", language)


@channel_app.command("pause")
def channel_pause(slug: str, reason: Annotated[str, typer.Argument()] = "paused by you") -> None:
    from src import channels

    s = get_settings()
    console.print(f"[yellow]⏸[/] {channels.update(s, channels.get(s, slug).slug, {'paused_reason': reason})}")


@channel_app.command("resume")
def channel_resume(slug: str) -> None:
    from src import channels

    s = get_settings()
    console.print(f"[green]▶[/] {channels.update(s, channels.get(s, slug).slug, {'paused_reason': ''})}")
