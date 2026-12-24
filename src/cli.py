"""Command line entry point: `twin <command>` (or `python -m src.cli <command>`)."""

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


@app.command()
def run(
    loop: Annotated[bool, typer.Option(help="keep running, one cycle every --every minutes")] = False,
    every: Annotated[float, typer.Option(help="minutes between cycles")] = 30,
) -> None:
    """Manager: run one full cycle of all agents (or loop forever)."""
    m = _manager()
    if loop:
        console.print(f"Manager running every {every:g} min — Ctrl-C to stop")
        m.run_forever(every)
    for line in m.cycle():
        console.print(line)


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


@app.command("auth-youtube")
def auth_youtube() -> None:
    """Sign in to the channel's Google account once (opens your browser)."""
    from src.services.youtube import YouTubeConfigError, YouTubePublisher

    s = get_settings()
    pub = YouTubePublisher.from_settings(s)
    try:
        pub.authorize(interactive=True)
        ch = pub.channel()
    except YouTubeConfigError as e:
        console.print(f"[red]✗[/] {e}")
        raise typer.Exit(1) from e
    console.print(f"[green]✓[/] signed in — uploads will go to “{ch['snippet']['title']}”")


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
            f"  {name:<15} last ok run: {r.started_at:%Y-%m-%d %H:%M} UTC" if r else f"  {name:<15} never run"
        )
    table = Table("status", "items")
    for st in db.VideoStatus:
        if st in counts:
            table.add_row(st.value, str(counts[st]))
    console.print(table if counts else "Content: none yet")


if __name__ == "__main__":
    app()
