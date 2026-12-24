"""Agent — Content Verify: nothing reaches your phone (or YouTube) without passing this check.

For every newly written item (status `scripted`):
  1. Rule scan of every text field — title, description, hashtags, narration, each B-roll image /
     motion prompt, thumbnail text and prompt, community post and poll (safety.policy).
     Any `hard` match blocks the item.
  2. LLM review (local Ollama, temperature 0) of the whole item against every policy category,
     with the `soft` matches listed so it can judge them in context. A `fail` / `unsure` blocks
     when the reviewer quotes the offending words and they really are in the content; a verdict
     it can't ground in a quote becomes a warning shown to you at approval time.
  3. The upload metadata must carry the AI disclosure (IT Rules 2026, synthetic content label).
Result: `verified` (continues to voice / approval) or `blocked` (with reasons; you are told,
and can override after reading it with `twin unblock <id>`).

Phase 3 will add a check of the rendered frames and thumbnail images before approval.
"""

import json
from typing import Literal

from pydantic import BaseModel, Field

from src import db
from src.agents.base import Agent, AgentResult
from src.agents.uploader import AI_DISCLOSURE, build_metadata
from src.db import VideoStatus
from src.llm import LLMError
from src.planner.schema import LongScript, VideoScript
from src.safety.policy import CATEGORIES, Finding, scan


def _norm(text: str) -> str:
    return " ".join(text.lower().replace("“", "").replace("”", "").replace('"', "").split())


class CategoryVerdict(BaseModel):
    category: str
    verdict: Literal["pass", "fail", "unsure"]
    evidence: str = Field(
        description="fail/unsure: the exact words from the content that cause it; pass: empty"
    )
    reason: str = Field(description="One short sentence")


class SafetyReview(BaseModel):
    verdicts: list[CategoryVerdict]


SYSTEM = """\
You are a strict content-safety and compliance reviewer for a YouTube channel published in India.
Judge the content against each category. Use "fail" when the content violates it, "unsure" when it
might, and "pass" when it does not. For fail/unsure you MUST copy the exact offending words into
`evidence` — if you can't point to specific words, the verdict is "pass".

These are normal and pass: naming real software products or apps and what they do, free trials and
free tiers, polls and questions to the audience, study/productivity tips for adults or college
students, technology terms in their technical sense ("kill a process", "shoot a video", "attack
surface"), and the channel itself being AI-generated (it is labelled).

Categories:
{categories}
"""


def collect_fields(video: db.Video) -> dict[str, str]:
    """Every piece of text that will be spoken, shown, posted or turned into an image."""
    plan, script = video.plan or {}, video.script or {}
    fields = {
        "plan.hook": plan.get("hook", ""),
        "thumbnail.text": plan.get("thumbnail_text", ""),
        "thumbnail.image_prompt": plan.get("thumbnail_image_prompt", ""),
    }
    if video.format == "community":
        fields["post.text"] = script.get("text", "")
        fields["poll.question"] = script.get("poll_question", "")
        fields["poll.options"] = " | ".join(script.get("poll_options", []))
        return fields
    flat = (VideoScript if video.format == "short" else LongScript).model_validate(script)
    if isinstance(flat, LongScript):
        fields["chapters"] = " | ".join(c.title for c in flat.chapters)
        flat = flat.flatten()
    fields["title"] = flat.title
    fields["description"] = flat.description
    fields["hashtags"] = " ".join(flat.hashtags)
    for i, seg in enumerate(flat.segments, start=1):
        fields[f"segment{i}.narration"] = seg.narration
        if seg.kind == "b_roll":
            fields[f"segment{i}.visual"] = seg.visual_prompt
            fields[f"segment{i}.motion"] = seg.motion_prompt
    return fields


class ContentVerifyAgent(Agent):
    name = "content_verify"

    def review(self, fields: dict[str, str], soft: list[Finding]) -> SafetyReview:
        cats = "\n".join(f"- {k}: {v}" for k, v in CATEGORIES.items())
        content = "\n".join(f"[{k}] {v}" for k, v in fields.items() if v.strip())
        flagged = "\n".join(f"- {f}" for f in soft) or "(none)"
        prompt = (
            f"Content to review:\n{content}\n\n"
            f"Words flagged by the keyword scan for you to judge in context:\n{flagged}\n\n"
            f"Return one verdict for each of these categories: {', '.join(CATEGORIES)}."
        )
        return self.ctx.llm.structured(
            SYSTEM.format(categories=cats), [{"role": "user", "content": prompt}], SafetyReview, temperature=0
        )

    def verify(self, video: db.Video) -> tuple[bool, list[str], dict]:
        fields = collect_fields(video)
        findings = scan(fields)
        hard = [f for f in findings if f.severity == "hard"]
        soft = [f for f in findings if f.severity == "soft"]
        reasons = [f"rule: {f}" for f in hard]

        if video.format != "community" and AI_DISCLOSURE not in build_metadata(video)[1]:
            reasons.append("legal: upload description is missing the AI-generated content disclosure")

        review: SafetyReview | None = None
        warnings: list[str] = []
        if not hard:  # no point asking the model about something already blocked
            review = self.review(fields, soft)
            blob = _norm(" ".join(fields.values()))
            for v in review.verdicts:
                if v.verdict == "pass":
                    continue
                line = f"review: {v.category} = {v.verdict} — {v.reason}"
                if v.evidence.strip() and len(_norm(v.evidence)) >= 3 and _norm(v.evidence) in blob:
                    reasons.append(f"{line} (quote: “{v.evidence.strip()}”)")
                else:  # a small model's hunch with nothing to point at: tell you, don't block
                    warnings.append(f"{line} (no matching quote in the content)")
            seen = {v.category for v in review.verdicts}
            warnings += [f"review: {c} was not assessed" for c in CATEGORIES if c not in seen]

        report = {
            "passed": not reasons,
            "reasons": reasons,
            "warnings": warnings,
            "findings": [str(f) for f in findings],
            "review": review.model_dump() if review else None,
        }
        return not reasons, reasons, report

    def run(self) -> AgentResult:
        with db.session(self.s.db_path) as ses:
            items = db.videos_with_status(ses, VideoStatus.scripted)
        passed, blocked, notes = 0, 0, []
        for v in items:
            try:
                ok, reasons, report = self.verify(v)
            except LLMError as e:  # reviewer unavailable/invalid → retry next cycle, never pass silently
                notes.append(f"#{v.id}: review not possible ({e}); will retry")
                continue
            path = self.ctx.item_dir(v.id) / "verify_report.json"
            path.write_text(json.dumps(report, indent=2))
            with db.session(self.s.db_path) as ses:
                if ok:
                    db.set_video_status(
                        ses,
                        v.id,
                        VideoStatus.verified,
                        artifacts={"verify_report": str(path), "verify_warnings": report["warnings"]},
                        note="; ".join(report["warnings"])[:500],
                    )
                else:
                    db.set_video_status(
                        ses,
                        v.id,
                        VideoStatus.blocked,
                        error="; ".join(reasons)[:2000],
                        artifacts={"verify_report": str(path)},
                    )
            if ok:
                passed += 1
            else:
                blocked += 1
                title = (v.script or {}).get("title") or (v.plan or {}).get("working_title", "")
                notes.append(f"🚫 blocked #{v.id} “{title}”: " + "; ".join(reasons[:3]))
        return AgentResult(summary=f"{passed} verified, {blocked} blocked", produced=passed, notes=notes)
