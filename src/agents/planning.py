"""Agent 2 — Planning: picks the best ideas from the library and writes a complete content plan.

Keeps output on schedule: tops up each format to its quota (shorts per day, long videos
and community posts per week) using the highest-scoring unused ideas of that format.
"""

import json
from datetime import timedelta

from src import db
from src.agents.base import Agent, AgentResult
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


class PlanningAgent(Agent):
    name = "planning"

    def needed(self, fmt: str) -> int:
        now = db.utcnow()
        quota, since = {
            "short": (self.s.shorts_per_day, now - timedelta(days=1)),
            "long": (self.s.long_per_week, now - timedelta(days=7)),
            "community": (self.s.community_per_week, now - timedelta(days=7)),
        }[fmt]
        with db.session(self.s.db_path) as ses:
            return max(0, quota - db.count_videos_since(ses, fmt, since))

    def plan_topic(self, topic: db.Topic) -> ContentPlan:
        prompt = (
            f"Plan {FORMAT_BRIEF[topic.format]}\n\n"
            f"Topic: {topic.title}\nAngle: {topic.angle}\nWhy it's trending: {topic.why_trending}"
        )
        system = SYSTEM.format(niche=self.s.niche, audience=self.s.audience)
        return self.ctx.llm.structured(system, [{"role": "user", "content": prompt}], ContentPlan)

    def run(self) -> AgentResult:
        planned, notes = [], []
        for fmt in ("short", "long", "community"):
            n = self.needed(fmt)
            if not n:
                continue
            with db.session(self.s.db_path) as ses:
                ideas = db.best_ideas(ses, fmt, n)
            if len(ideas) < n:
                notes.append(f"library has only {len(ideas)}/{n} {fmt} ideas — Identification will refill it")
            for topic in ideas:
                plan = self.plan_topic(topic)
                with db.session(self.s.db_path) as ses:
                    video = db.create_video(ses, topic.id, fmt, plan.model_dump())
                    t = ses.get(db.Topic, topic.id)
                    t.status = db.TopicStatus.planned
                    ses.add(t)
                (self.ctx.item_dir(video.id) / "plan.json").write_text(
                    json.dumps(plan.model_dump(), indent=2)
                )
                planned.append(f"{fmt} #{video.id}: {plan.working_title}")
        return AgentResult(
            summary=f"planned {len(planned)} item(s)" + ("".join(f"\n  • {p}" for p in planned)),
            produced=len(planned),
            notes=notes,
        )
