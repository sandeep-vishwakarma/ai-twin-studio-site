"""Agent 3 — Post Maker: turns content plans into finished assets.

planned  → scripted : short script, long script (chapter by chapter), community post, thumbnail
(Content Verify then moves scripted → verified | blocked)
verified → voiced   : cloned voice + Whisper QA + timeline + captions (shorts and long videos)
voiced   → rendered : lip-sync + B-roll + compositing — Phase 3, not built yet

The LLM writes plain sentences; code splits them into timed avatar / B-roll segments
(planner.segmenter) and the LLM then writes one shot per B-roll line. Everything passes the
deterministic guardrails; on violations the LLM gets the list and another attempt.
"""

import json
from collections.abc import Callable

from pydantic import BaseModel

from src import db
from src.agents.base import Agent, AgentResult
from src.agents.thumbnail import render_thumbnail
from src.audio.voice import VoiceQAError, voice_script
from src.db import VideoStatus
from src.llm import LLMError
from src.planner.guardrails import (
    WORDS_PER_SECOND,
    check_community,
    check_script,
    check_text,
    check_word_budget,
)
from src.planner.schema import (
    Chapter,
    ChapterNarration,
    CommunityPost,
    ContentPlan,
    LongScript,
    Narration,
    Segment,
    Shots,
    VideoScript,
)
from src.planner.segmenter import pack

FIX_ATTEMPTS = 2

RULES = """Hard rules: the presenter is never a doctor, lawyer, financial advisor or news anchor, gives no
medical, legal or investment advice, never promises income or returns, and never invents
statistics, features, prices or quotes. Original content only."""

SYSTEM_VOICEOVER = f"""You write spoken voice-over for a YouTube channel presented by an AI digital twin of the channel
owner (videos are labelled AI-assisted). Niche: {{niche}}. Audience: {{audience}}.
Write for the ear: one sentence per item, 10–16 words each, plain words, no emojis, no lists read
aloud, no stage directions or labels, numbers and symbols spelled the way they are spoken.
{RULES}"""

SYSTEM_SHOTS = """You are a visual director. For each numbered voice-over line, describe one B-roll shot that
illustrates it: a striking still image (subject, setting, lighting, style; vertical-friendly
composition) and how it moves (one camera move, one subject motion). Never include on-screen text,
logos, brand marks, real or famous people."""

SYSTEM_COMMUNITY = f"""You write YouTube Community tab posts (plain text, optionally with a poll) for a channel in this
niche: {{niche}}. Audience: {{audience}}. A post is 40–120 words, conversational, and ends with a
question that invites comments. A poll has one question and 2–5 short options.
{RULES}"""


class ScriptError(RuntimeError):
    pass


class PostMakerAgent(Agent):
    name = "post_maker"

    def _system(self, template: str) -> str:
        return template.format(niche=self.s.niche, audience=self.s.audience)

    def _write[T: BaseModel](
        self, system: str, prompt: str, schema: type[T], check: Callable[[T], list[str]]
    ) -> T:
        """Generate, run the guardrails, and feed violations back until it passes."""
        messages = [{"role": "user", "content": prompt}]
        problems: list[str] = []
        for _ in range(FIX_ATTEMPTS + 1):
            out = self.ctx.llm.structured(system, messages, schema)
            problems = check(out)
            if not problems:
                return out
            messages += [
                {"role": "assistant", "content": out.model_dump_json()},
                {
                    "role": "user",
                    "content": "That fails these checks:\n"
                    + "\n".join(f"- {p}" for p in problems)
                    + "\nReturn the full corrected JSON.",
                },
            ]
        raise ScriptError("still fails guardrails: " + "; ".join(problems))

    @staticmethod
    def _brief(plan: ContentPlan) -> str:
        points = "\n".join(f"- {p}" for p in plan.key_points)
        return (
            f"Title: {plan.working_title}\nHook: {plan.hook}\nAngle: {plan.angle}\n"
            f"Key points:\n{points}\nCall to action: {plan.call_to_action}"
        )

    def _segments(self, sentences: list[str], topic: str, first_index: int = 0) -> list[Segment]:
        """Code builds the structure: 12–20-word chunks alternating avatar / b_roll (global order),
        then the LLM writes one shot per b_roll chunk."""
        chunks = pack(" ".join(sentences))
        kinds = ["avatar" if (first_index + i) % 2 == 0 else "b_roll" for i in range(len(chunks))]
        broll = [c for c, k in zip(chunks, kinds, strict=True) if k == "b_roll"]
        shots = []
        if broll:
            lines = "\n".join(f"{n}. {c}" for n, c in enumerate(broll, start=1))
            shots = self._write(
                self._system(SYSTEM_SHOTS),
                f"Video topic: {topic}\n\nVoice-over lines:\n{lines}\n\nGive exactly {len(broll)} shots.",
                Shots,
                lambda s: (
                    []
                    if len(s.shots) == len(broll)
                    else [f"give exactly {len(broll)} shots, one per line — you gave {len(s.shots)}"]
                ),
            ).shots
        it = iter(shots)
        segs = []
        for chunk, kind in zip(chunks, kinds, strict=True):
            shot = next(it) if kind == "b_roll" else None
            segs.append(
                Segment(
                    kind=kind,
                    narration=chunk,
                    visual_prompt=shot.visual_prompt if shot else "",
                    motion_prompt=shot.motion_prompt if shot else "",
                )
            )
        return segs

    def _fit_length(self, sentences: list[str], lo: int, hi: int, context: str) -> list[str]:
        """Small models stop early and won't lengthen on request, so ask for *more sentences*
        (inserted before the closing call to action) instead of a rewrite; trim from the middle if long."""
        sentences = list(sentences)
        for _ in range(FIX_ATTEMPTS + 1):
            n = len(" ".join(sentences).split())
            if n >= lo:
                break
            k = max(2, -(-(round((lo + hi) / 2) - n) // 13))
            so_far = "\n".join(sentences)
            more = self._write(
                self._system(SYSTEM_VOICEOVER),
                f"{context}\n\nThe voice-over so far:\n{so_far}\n\n"
                f"Write {k} MORE sentences (10–16 words each) that add concrete detail on the key points. "
                "They go before the final call to action. Don't repeat what is already said.",
                ChapterNarration,
                lambda c: check_text(" ".join(c.sentences)),
            )
            sentences[-1:-1] = more.sentences
        while len(" ".join(sentences).split()) > hi and len(sentences) > 3:
            del sentences[-2]  # keep the hook (first) and the call to action (last)
        if problems := check_word_budget(" ".join(sentences), lo, hi):
            raise ScriptError("; ".join(problems))
        return sentences

    def write_short(self, plan: ContentPlan) -> VideoScript:
        prompt = (
            "Write the voice-over for a 35–50 second YouTube Short: 7–9 sentences, opening with the hook "
            f"and ending with the call to action.\n\n{self._brief(plan)}"
        )
        narr = self._write(
            self._system(SYSTEM_VOICEOVER),
            prompt,
            Narration,
            lambda n: check_text(f"{n.title} {n.description} {' '.join(n.sentences)}"),
        )
        sentences = self._fit_length(narr.sentences, 80, 140, self._brief(plan))
        script = VideoScript(
            title=narr.title,
            description=narr.description,
            hashtags=narr.hashtags,
            segments=self._segments(sentences, plan.working_title),
        )
        if problems := check_script(script, "short"):
            raise ScriptError("short script fails guardrails: " + "; ".join(problems))
        return script

    def write_long(self, plan: ContentPlan) -> LongScript:
        """Chapter by chapter: small local models write better in short pieces."""
        words = round(plan.target_seconds / max(len(plan.chapters), 1) * WORDS_PER_SECOND)
        chapters: list[Chapter] = []
        n_segments = 0
        for n, title in enumerate(plan.chapters, start=1):
            done = "\n".join(f"{i}. {c.title}" for i, c in enumerate(chapters, start=1)) or "(none yet)"
            prompt = (
                f"We are writing the voice-over of an 8–15 minute YouTube video.\n\n{self._brief(plan)}\n\n"
                f"Chapters already written:\n{done}\n\n"
                f"Now write chapter {n} of {len(plan.chapters)}: “{title}” — about {words} words "
                f"({max(4, words // 13)} sentences)."
                + (" Open with the hook." if n == 1 else " Continue naturally; don't re-introduce the video.")
                + (" End with the call to action." if n == len(plan.chapters) else "")
            )
            part = self._write(
                self._system(SYSTEM_VOICEOVER),
                prompt,
                ChapterNarration,
                lambda c: check_text(" ".join(c.sentences)),
            )
            chapter_sentences = self._fit_length(
                part.sentences,
                round(words * 0.7),
                round(words * 1.4),
                f"{self._brief(plan)}\nChapter: {title}",
            )
            segs = self._segments(
                chapter_sentences, f"{plan.working_title} — {title}", first_index=n_segments
            )
            n_segments += len(segs)
            chapters.append(Chapter(title=title, segments=segs))
        script = LongScript(
            title=plan.working_title,
            description=f"{plan.angle}\n\n" + "\n".join(f"• {p}" for p in plan.key_points),
            hashtags=[],
            chapters=chapters,
        )
        if problems := check_script(script.flatten(), "long"):
            raise ScriptError("long script fails guardrails: " + "; ".join(problems))
        return script

    def write_community(self, plan: ContentPlan) -> CommunityPost:
        prompt = f"Write one YouTube Community post (with a poll if it fits).\n\n{self._brief(plan)}"
        return self._write(
            self._system(SYSTEM_COMMUNITY),
            prompt,
            CommunityPost,
            lambda p: check_community(p.text, p.poll_question, p.poll_options),
        )

    def make(self, video: db.Video) -> None:
        plan = ContentPlan.model_validate(video.plan)
        folder = self.ctx.item_dir(video.id)
        artifacts: dict[str, str] = {}
        if video.format == "short":
            script = self.write_short(plan)
        elif video.format == "long":
            script = self.write_long(plan)
            artifacts["thumbnail"] = str(render_thumbnail(plan.thumbnail_text, folder / "thumbnail.jpg"))
            artifacts["thumbnail_prompt"] = plan.thumbnail_image_prompt
        else:
            script = self.write_community(plan)
        path = folder / "script.json"
        path.write_text(script.model_dump_json(indent=2))
        with db.session(self.s.db_path) as ses:
            db.set_video_status(
                ses,
                video.id,
                VideoStatus.scripted,
                script=script.model_dump(),
                artifacts={"script": str(path), **artifacts},
            )

    def voice(self, video: db.Video) -> None:
        script = (
            VideoScript.model_validate(video.script)
            if video.format == "short"
            else LongScript.model_validate(video.script).flatten()
        )
        res = voice_script(
            script,
            self.s.twin_path / "voice_ref.wav",
            self.ctx.item_dir(video.id),
            self.ctx.tts,
            self.ctx.asr,
            self.s.max_wer,
            self.s.tts_attempts,
        )
        # Chapter start times for the long-video description (YouTube chapters need 0:00 first).
        if video.format == "long":
            segs = json.loads(res.timeline.read_text())["segments"]
            starts, i = [], 0
            for ch in LongScript.model_validate(video.script).chapters:
                starts.append((0.0 if not starts else segs[i]["start"], ch.title))
                i += len(ch.segments)
            res_artifacts = {**res.artifacts(), "chapters": starts}
        else:
            res_artifacts = res.artifacts()
        with db.session(self.s.db_path) as ses:
            db.set_video_status(ses, video.id, VideoStatus.voiced, artifacts=res_artifacts)

    def run(self) -> AgentResult:
        made, failed, notes = 0, 0, []
        with db.session(self.s.db_path) as ses:
            planned = db.videos_with_status(ses, VideoStatus.planned)
        for v in planned:
            try:
                self.make(v)
                made += 1
            except (ScriptError, LLMError) as e:
                failed += 1
                with db.session(self.s.db_path) as ses:
                    db.set_video_status(ses, v.id, VideoStatus.failed, error=f"post maker: {e}")
                notes.append(f"#{v.id} script failed: {e}")

        voiced = 0
        with db.session(self.s.db_path) as ses:
            to_voice = [
                v for v in db.videos_with_status(ses, VideoStatus.verified) if v.format != "community"
            ]
        if to_voice and not (self.s.twin_path / "voice_ref.wav").exists():
            notes.append(
                f"{len(to_voice)} script(s) waiting for your digital twin — record seeds and run `twin ingest`"
            )
        elif to_voice:
            self.ctx.llm.unload()  # free memory for the MLX voice models
            for v in to_voice:
                try:
                    self.voice(v)
                    voiced += 1
                except VoiceQAError as e:
                    failed += 1
                    with db.session(self.s.db_path) as ses:
                        db.set_video_status(ses, v.id, VideoStatus.failed, error=f"voice QA: {e}")
                    notes.append(f"#{v.id} voice failed: {e}")

        with db.session(self.s.db_path) as ses:
            waiting_render = len(db.videos_with_status(ses, VideoStatus.voiced))
        if waiting_render:
            notes.append(
                f"{waiting_render} voiced video(s) waiting for the renderer (Phase 3, not built yet)"
            )
        return AgentResult(
            ok=failed == 0,
            summary=f"{made} written, {voiced} voiced, {failed} failed",
            produced=made + voiced,
            notes=notes,
        )
