"""Agent 2 — Planning: picks the best ideas from the library and writes a complete content plan.

Keeps output on schedule: tops up each format to its quota (shorts per day, long videos
and community posts per week) using the highest-scoring unused ideas of that format.
"""

import json
from datetime import timedelta

from sqlmodel import col, func, select

from src import channels, db, learning, scheduler, stories
from src.agents.base import Agent, AgentResult
from src.db import Channel
from src.llm import LLMError
from src.planner.schema import ContentPlan

SYSTEM = """\
You are the content planner for a YouTube channel. Niche: {niche}. Audience: {audience}.
The presenter is an AI digital twin of the channel owner and videos are labelled AI-assisted.
Plans must be original, accurate, practical and honest: no invented statistics, features or
prices, no clickbait the content doesn't deliver, and no medical, legal or investment advice.
"""

FORMAT_BRIEF = {
    "short": "a 30–55 second vertical YouTube Short: one idea, a hook in the first 2 seconds, "
    "3–4 quick key points, one clear takeaway. Leave chapters and thumbnail fields empty.",
    "long": "an 8–15 minute YouTube video (480–900 seconds): 6–10 chapters that each teach one "
    "step or idea, plus a thumbnail (2–4 words of text and a background image prompt).",
    "community": "a YouTube Community post: a short engaging text that sparks comments, usually "
    "with a poll. target_seconds is 0; leave chapters and thumbnail fields empty.",
}


class PlanError(RuntimeError):
    pass


def check_plan(plan: ContentPlan, fmt: str) -> list[str]:
    problems = []
    if fmt == "long":
        if not 6 <= len(plan.chapters) <= 12:
            problems.append(
                f"a long video needs 6–10 chapter titles in `chapters` — you gave {len(plan.chapters)}"
            )
        if not 480 <= plan.target_seconds <= 900:
            problems.append(
                f"target_seconds must be 480–900 for a long video — you gave {plan.target_seconds}"
            )
        if not plan.thumbnail_text.strip():
            problems.append("give 2–4 words of thumbnail_text")
    elif fmt == "short" and not 25 <= plan.target_seconds <= 60:
        problems.append(f"target_seconds must be 30–55 for a short — you gave {plan.target_seconds}")
    if len(plan.key_points) < 2:
        problems.append("give at least 3 key_points")
    return problems


class PlanningAgent(Agent):
    name = "planning"

    def needed(self, fmt: str, ch: Channel) -> int:
        quota, days = channels.quotas(ch)[fmt]
        with db.session(self.s.db_path) as ses:
            return max(
                0, quota - db.count_videos_since(ses, fmt, db.utcnow() - timedelta(days=days), ch.slug)
            )

    def plan_topic(self, topic: db.Topic, ch: Channel) -> ContentPlan:
        """Plan, check the plan's shape, and send problems back (up to two fixes)."""
        messages = [{"role": "user", "content": self._prompt(topic, ch)}]
        system = SYSTEM.format(
            niche=ch.niche or self.s.niche, audience=ch.audience or channels.language(ch).audience
        )
        problems: list[str] = []
        for _ in range(3):
            plan = self.ctx.llm.structured(system, messages, ContentPlan)
            problems = check_plan(plan, topic.format)
            if not problems:
                plan.working_title = plan.working_title.replace("**", "").strip("*_# ").strip()
                return plan
            messages += [
                {"role": "assistant", "content": plan.model_dump_json()},
                {
                    "role": "user",
                    "content": "Fix these problems and return the full plan:\n"
                    + "\n".join(f"- {p}" for p in problems),
                },
            ]
        raise PlanError("; ".join(problems))

    def _prompt(self, topic: db.Topic, ch: Channel) -> str:
        lane = channels.language(ch)
        prompt = (
            f"Plan {FORMAT_BRIEF[topic.format]}\n\n"
            f"Topic: {topic.title}\nAngle: {topic.angle}\nWhy it's trending: {topic.why_trending}\n"
            f"Channel: {ch.name} ({ch.niche or self.s.niche}). The finished content will be in {lane.name} "
            f"for {ch.audience or lane.audience}; write this plan in English."
        )
        if lessons := learning.lessons(self.s, ch.slug):
            prompt += "\n\nLessons from earlier videos — plan around them:\n" + "\n".join(
                f"- {x}" for x in lessons
            )
        return prompt

    def plan_story(self, ch: Channel, n: int, notes: list[str]) -> list[str]:
        """The next chapter(s) of the channel's serial — one at a time, so each continues the last."""
        out = []
        with db.session(self.s.db_path) as ses:  # a chapter still in production must be written first
            unfinished = ses.exec(
                select(func.count()).where(
                    db.Video.channel == ch.slug,
                    col(db.Video.status).in_([db.VideoStatus.planned]),
                )
            ).one()
        if not n or unfinished:
            return out
        try:
            series = stories.active_series(self.s, ch, self.ctx.llm)
            plan, chapter = stories.plan_chapter(self.s, ch, series, self.ctx.llm)
        except LLMError as e:
            notes.append(f"[{ch.name}] could not plan the next chapter: {e}")
            return out
        with db.session(self.s.db_path) as ses:
            video = db.create_video(ses, None, "short", plan.model_dump(), ch.language, ch.slug)
            v = ses.get(db.Video, video.id)
            v.artifacts = {
                "series_id": series.id,
                "chapter": chapter,
                "cliffhanger": plan.angle.split("Ends on: ", 1)[-1],
            }
            ses.add(v)
        (self.ctx.item_dir(video.id) / "plan.json").write_text(json.dumps(plan.model_dump(), indent=2))
        out.append(f"[{ch.name}] story #{video.id}: {plan.working_title}")
        return out

    def run(self) -> AgentResult:
        planned, notes = [], []
        sched = scheduler.build(self.s)  # your priority order × the Mac's capacity today
        notes += [f"[{name}] {why}" for name, why in sched.skipped]
        for ch in scheduler.ordered(self.s):
            tag = f"[{ch.name}]"
            if ch.content_type == "story":  # serial chapters instead of trend topics
                n = min(self.needed("short", ch), sched.plan.get(ch.slug, {}).get("short", 0))
                planned += self.plan_story(ch, n, notes)
                continue
            for fmt in ("short", "long", "community"):
                n = min(self.needed(fmt, ch), sched.plan.get(ch.slug, {}).get(fmt, 0))
                if not n:
                    continue
                with db.session(self.s.db_path) as ses:
                    ideas = db.best_ideas(ses, fmt, n, ch.slug)
                if len(ideas) < n:
                    notes.append(
                        f"{tag} library has only {len(ideas)}/{n} {fmt} ideas — Identification will refill it"
                    )
                for topic in ideas:
                    try:
                        plan = self.plan_topic(topic, ch)
                    except (PlanError, LLMError) as e:
                        notes.append(f"{tag} could not plan “{topic.title}”: {e}")
                        continue
                    with db.session(self.s.db_path) as ses:
                        video = db.create_video(ses, topic.id, fmt, plan.model_dump(), ch.language, ch.slug)
                        t = ses.get(db.Topic, topic.id)
                        t.status = db.TopicStatus.planned
                        ses.add(t)
                    (self.ctx.item_dir(video.id) / "plan.json").write_text(
                        json.dumps(plan.model_dump(), indent=2)
                    )
                    planned.append(f"{tag} {fmt} #{video.id}: {plan.working_title}")
        return AgentResult(
            summary=f"planned {len(planned)} item(s)" + ("".join(f"\n  • {p}" for p in planned)),
            produced=len(planned),
            notes=notes,
        )
