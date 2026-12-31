import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Ban, Check, Copy, ExternalLink, Link2, RotateCcw, ShieldAlert, ShieldCheck, Unlock, X } from "lucide-react";
import { fileUrl, useAction, useApi } from "../api.js";
import { Ago, Empty, Format, Loading, Status } from "../components/ui.jsx";
import { EventList } from "./Dashboard.jsx";
import { clock, fromNow, ProductionCard } from "../components/production.jsx";
import { ReasonChips, RejectButton } from "../components/reject.jsx";
import { ChannelBadge, ChannelPicker, useChannels } from "../components/channels.jsx";
import { BackLink } from "../components/nav.jsx";

export default function ContentDetail() {
  const { id } = useParams();
  const q = useApi(`/content/${id}`);
  return (
    <div className="space-y-6">
      <BackLink to="/content" className="inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800">
        <ArrowLeft className="h-4 w-4" /> All content
      </BackLink>
      <Loading q={q}>{(v) => <Detail v={v} />}</Loading>
    </div>
  );
}

function Detail({ v }) {
  const action = useAction();
  const act = (name) => action.mutate(`/content/${v.id}/${name}`);
  const files = v.files || {};
  const segments = v.format === "long" ? (v.script?.chapters || []).flatMap((c) => c.segments.map((s) => ({ ...s, chapter: c.title }))) : v.script?.segments || [];
  const timing = v.timeline?.segments || [];

  return (
    <>
      <header className="card flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="mb-1 flex items-center gap-2">
            <Format value={v.format} /> <ChannelBadge slug={v.channel} /> <Status value={v.status} /> <span className="text-xs text-slate-500">#{v.id} · created <Ago value={v.created_at} /> · updated <Ago value={v.updated_at} /></span>
          </div>
          <h1 className="text-xl font-bold">{v.title}</h1>
          {v.youtube_url && (
            <a href={v.youtube_url} target="_blank" rel="noreferrer" className="mt-1 inline-flex items-center gap-1 text-sm text-indigo-600 hover:underline">
              {v.youtube_url} <ExternalLink className="h-3 w-3" />
            </a>
          )}
          {v.auto_publish_at && (
            <p className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900">
              ⏱ Publishes automatically {fromNow(v.auto_publish_at)} ({clock(v.auto_publish_at)}) unless you reject it.
            </p>
          )}
          {v.error && <p className="mt-2 rounded bg-rose-50 p-2 text-sm text-rose-700">{v.error}</p>}
          {v.status === "rejected" && !v.reject_reason && <div className="mt-2"><ReasonChips id={v.id} /></div>}
          {v.reject_reason && <p className="mt-2 text-sm text-slate-500">Rejected because: <b>{v.reject_reason.replace("_", " ")}</b></p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {v.status === "awaiting_approval" && (
            <>
              <button className="btn-primary" onClick={() => act("approve")}><Check className="h-4 w-4" /> {v.format === "community" ? "Mark posted" : "Approve"}</button>
              <RejectButton id={v.id} />
            </>
          )}
          {v.status === "blocked" && (
            <button className="btn-ghost" onClick={() => window.confirm("Override Content Verify for this item? It will still need your approval before upload.") && act("unblock")}>
              <Unlock className="h-4 w-4" /> Unblock after review
            </button>
          )}
          {["failed", "blocked", "rejected"].includes(v.status) && (
            <button className="btn-ghost" onClick={() => act("retry")}><RotateCcw className="h-4 w-4" /> Retry</button>
          )}
          {!["published", "rejected"].includes(v.status) && (
            <button className="btn-ghost text-slate-500" onClick={() => window.confirm("Skip this item? It won't be made or uploaded.") && act("skip")}><Ban className="h-4 w-4" /> Skip</button>
          )}
        </div>
      </header>

      <Tracker id={v.id} />

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Media files={files} format={v.format} />
          {timing.length > 0 && <Timeline timing={timing} />}
          {v.format === "community" ? <CommunityPost v={v} /> : <Script segments={segments} timing={timing} script={v.script} />}
        </div>
        <div className="space-y-6">
          <Verify report={v.verify_report} warnings={v.artifacts?.verify_warnings} />
          <section className="card">
            <div className="label mb-3">History</div>
            <EventList events={v.events} showVideo={false} />
          </section>
          <Plan plan={v.plan} topic={v.topic} sources={v.trend_sources} />
          <Research path={v.artifacts?.research} />
          <Credits path={v.artifacts?.stock_credits} />
          <Files files={files} artifacts={v.artifacts} pubs={v.publications} />
        </div>
      </div>
    </>
  );
}

function Tracker({ id }) {
  const q = useApi("/production", { refetchInterval: 4000 });
  const item = q.data?.items.find((i) => i.id === id);
  return item ? <ProductionCard item={item} compact /> : null;
}

function Timeline({ timing }) {
  const total = timing[timing.length - 1].end || 1;
  const color = (wer) => (wer <= 0.05 ? "bg-emerald-400" : wer <= 0.1 ? "bg-lime-400" : wer <= 0.2 ? "bg-amber-400" : "bg-rose-400");
  return (
    <section className="card">
      <div className="label mb-2">Timeline · {total.toFixed(0)} s · colour = voice accuracy</div>
      <div className="flex h-10 w-full overflow-hidden rounded-lg border border-slate-200">
        {timing.map((t, i) => (
          <div
            key={i}
            className={`${color(t.wer ?? 0)} border-r border-white/70 px-1 text-[10px] leading-10 text-slate-800`}
            style={{ width: `${((t.end - t.start) / total) * 100}%` }}
            title={`#${i + 1} ${t.start.toFixed(1)}–${t.end.toFixed(1)}s · WER ${Math.round((t.wer ?? 0) * 100)}% · ${t.attempts ?? 1} take(s)\n${t.narration}`}
          >
            {i + 1}
          </div>
        ))}
      </div>
      <div className="mt-2 flex gap-3 text-xs text-slate-500">
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-emerald-400" />≤5%</span>
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-lime-400" />≤10%</span>
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-amber-400" />≤20%</span>
        <span><span className="mr-1 inline-block h-2 w-2 rounded-full bg-rose-400" />&gt;20% word errors</span>
      </div>
    </section>
  );
}

function Research({ path }) {
  const q = useApi(path ? `/file?path=${encodeURIComponent(path)}` : null, { enabled: !!path, refetchInterval: false });
  const facts = q.data?.facts || [];
  if (!path || !q.data) return null;
  return (
    <section className="card text-sm">
      <div className="label mb-1">Research · verified facts</div>
      <p className="mb-2 text-xs text-slate-500">
        Searched “{q.data.query}”. Every number in the script must come from this list; each fact was checked against its source.
      </p>
      {facts.length === 0 && <p className="text-slate-500">No verified facts found — the script was told not to state numbers.</p>}
      <ol className="list-decimal space-y-1 pl-5">
        {facts.map((f, i) => (
          <li key={i}>
            {f.fact}{" "}
            <a href={f.url} target="_blank" rel="noreferrer" className="text-xs text-indigo-600 hover:underline">{f.site}</a>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Credits({ path }) {
  const q = useApi(path ? `/file?path=${encodeURIComponent(path)}` : null, { enabled: !!path, refetchInterval: false });
  if (!path || !q.data?.length) return null;
  return (
    <section className="card text-sm">
      <div className="label mb-2">Stock footage used</div>
      <ol className="space-y-1">
        {q.data.map((c, i) => (
          <li key={`${c.segment}-${c.id ?? i}`} className="flex gap-2">
            <span className="w-5 text-slate-400">{c.segment}</span>
            {c.source === "slide" ? (
              <span className="text-slate-600">Slide · {c.kind}</span>
            ) : (
              <>
                <a href={c.page} target="_blank" rel="noreferrer" className="truncate text-indigo-600 hover:underline" title={c.description}>{c.description || c.page}</a>
                <span className="shrink-0 text-xs text-slate-400">{c.source} · {c.author}</span>
              </>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}

function Media({ files, format }) {
  const video = files.final_video;
  if (!video && !files.voice && !files.thumbnail) return null;
  return (
    <section className="card space-y-4">
      <div className="label">Media</div>
      {video && <video src={fileUrl(video)} controls className={`rounded-lg bg-black ${format === "long" ? "w-full" : "mx-auto max-h-[560px]"}`} />}
      {!video && <p className="text-sm text-slate-500">Final video not rendered yet (video renderer is Phase 3).</p>}
      {files.thumbnail && <img src={fileUrl(files.thumbnail)} alt="thumbnail" className="w-full max-w-md rounded-lg border" />}
      {files.voice && (
        <div>
          <div className="mb-1 text-sm font-medium">Voice-over</div>
          <audio src={fileUrl(files.voice)} controls className="w-full" />
        </div>
      )}
    </section>
  );
}

function Script({ segments, timing, script }) {
  if (!segments.length) return <section className="card"><Empty>Script not written yet.</Empty></section>;
  let lastChapter = null;
  return (
    <section className="card">
      <div className="label mb-1">Script</div>
      {script?.description && <p className="mb-2 whitespace-pre-line text-sm text-slate-600">{script.description}</p>}
      {script?.hashtags?.length > 0 && <p className="mb-4 text-sm text-indigo-600">{script.hashtags.map((h) => `#${h.replace(/^#/, "")}`).join(" ")}</p>}
      <ol className="space-y-3">
        {segments.map((s, i) => {
          const t = timing[i];
          const chapterHeader = s.chapter && s.chapter !== lastChapter ? (lastChapter = s.chapter) : null;
          return (
            <li key={i}>
              {chapterHeader && <div className="mb-2 mt-4 text-sm font-semibold text-slate-700">📖 {chapterHeader}</div>}
              <div className={`rounded-lg border-l-4 p-3 ${s.kind === "avatar" ? "border-indigo-400 bg-indigo-50/50" : "border-amber-400 bg-amber-50/50"}`}>
                <div className="mb-1 flex items-center gap-2 text-xs text-slate-500">
                  <span className="font-semibold uppercase">{s.kind === "avatar" ? "🧑 Avatar" : "🎞 B-roll"}</span>
                  <span>{s.narration.split(/\s+/).length} words</span>
                  {t && <span>{t.start.toFixed(1)}–{t.end.toFixed(1)} s</span>}
                  {t?.wer !== undefined && <span>WER {(t.wer * 100).toFixed(0)}% · {t.attempts} take(s)</span>}
                </div>
                <p className="text-slate-800">{s.narration}</p>
                {s.kind === "b_roll" && (
                  <div className="mt-2 space-y-0.5 text-xs text-slate-600">
                    <div><span className="font-semibold">Image:</span> {s.visual_prompt}</div>
                    <div><span className="font-semibold">Motion:</span> {s.motion_prompt}</div>
                  </div>
                )}
                {t?.audio && <audio src={fileUrl(t.audio)} controls className="mt-2 h-8 w-full" />}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function postText(post) {
  const poll = post.poll_options?.length ? `\n\nPoll: ${post.poll_question}\n${post.poll_options.map((o) => `• ${o}`).join("\n")}` : "";
  return post.text + poll;
}

function CommunityPost({ v }) {
  const post = v.script;
  if (!post) return <section className="card"><Empty>Post not written yet.</Empty></section>;
  return (
    <section className="card">
      <div className="label mb-2">Community post</div>
      <PostOnYouTube v={v} post={post} />
      <p className="whitespace-pre-line">{post.text}</p>
      {post.poll_options?.length > 0 && (
        <div className="mt-4 rounded-lg border p-3">
          <div className="mb-2 font-medium">📊 {post.poll_question}</div>
          {post.poll_options.map((o) => <div key={o} className="mb-1 rounded border px-3 py-1.5 text-sm">{o}</div>)}
        </div>
      )}
    </section>
  );
}

function PostOnYouTube({ v, post }) {
  const action = useAction();
  const [url, setUrl] = useState("");
  const [copied, setCopied] = useState(false);
  const ready = ["awaiting_approval", "published"].includes(v.status);
  if (v.youtube_url) {
    return (
      <p className="mb-4 flex items-center gap-2 rounded-lg bg-emerald-50 p-3 text-sm text-emerald-800">
        <Link2 className="h-4 w-4" /> On YouTube:
        <a href={v.youtube_url} target="_blank" rel="noreferrer" className="truncate font-medium underline">{v.youtube_url}</a>
      </p>
    );
  }
  if (!ready) return null;
  const copyAndOpen = async () => {
    try {
      await navigator.clipboard.writeText(postText(post));
      setCopied(true);
    } catch {
      setCopied(false);
    }
    if (v.posts_page) window.open(v.posts_page, "_blank", "noreferrer");
  };
  return (
    <div className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm">
      <p className="text-amber-900">
        <b>Not on YouTube yet.</b> YouTube doesn't let apps create community posts, so this one is posted by you:
        copy the text, paste it into <i>Create post</i> on your channel's Posts tab{post.poll_options?.length ? " (add the poll with the poll button)" : ""}, then paste the post's link here.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button className="btn-primary" onClick={copyAndOpen}>
          <Copy className="h-4 w-4" /> {v.posts_page ? "Copy text & open YouTube" : "Copy text"}
        </button>
        {copied && <span className="text-emerald-700">copied ✓</span>}
      </div>
      <form
        className="mt-3 flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          action.mutate(`/content/${v.id}/link?url=${encodeURIComponent(url)}`);
        }}
      >
        <input
          className="min-w-0 flex-1 rounded-md border px-3 py-1.5"
          placeholder="https://www.youtube.com/post/…"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
        />
        <button className="btn-ghost" disabled={!url.trim()}><Link2 className="h-4 w-4" /> Save link{v.status === "awaiting_approval" ? " & mark posted" : ""}</button>
      </form>
    </div>
  );
}

function Verify({ report, warnings }) {
  if (!report) return null;
  return (
    <section className={`card ${report.passed ? "border-emerald-200" : "border-rose-300"}`}>
      <div className="label mb-2 flex items-center gap-2">
        {report.passed ? <ShieldCheck className="h-4 w-4 text-emerald-600" /> : <ShieldAlert className="h-4 w-4 text-rose-600" />}
        Content Verify — {report.passed ? "passed" : "blocked"}
      </div>
      {report.reasons?.length > 0 && <List title="Why it was blocked" items={report.reasons} tone="text-rose-700" />}
      {(warnings || report.warnings)?.length > 0 && <List title="Warnings for you" items={warnings || report.warnings} tone="text-amber-700" />}
      {report.findings?.length > 0 && <List title="Keyword scan" items={report.findings} tone="text-slate-600" />}
      {report.review?.verdicts && (
        <details className="mt-2 text-sm">
          <summary className="cursor-pointer text-slate-600">Reviewer verdicts ({report.review.verdicts.length})</summary>
          <ul className="mt-2 space-y-1">
            {report.review.verdicts.map((x) => (
              <li key={x.category}>
                <span className={x.verdict === "pass" ? "text-emerald-700" : "text-rose-700"}>{x.verdict}</span> · {x.category}
                {x.verdict !== "pass" && <span className="text-slate-500"> — {x.reason}</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

function List({ title, items, tone }) {
  return (
    <div className="mb-2">
      <div className="text-xs font-semibold text-slate-500">{title}</div>
      <ul className={`list-disc pl-5 text-sm ${tone}`}>{items.map((r, i) => <li key={i}>{r}</li>)}</ul>
    </div>
  );
}

function Plan({ plan, topic, sources }) {
  if (!plan) return null;
  return (
    <section className="card space-y-3 text-sm">
      <div className="label">Plan</div>
      <Row k="Hook" v={plan.hook} />
      <Row k="Angle" v={plan.angle} />
      {plan.key_points?.length > 0 && <div><span className="font-semibold">Key points</span><ul className="list-disc pl-5">{plan.key_points.map((p) => <li key={p}>{p}</li>)}</ul></div>}
      {plan.chapters?.length > 0 && <div><span className="font-semibold">Chapters</span><ol className="list-decimal pl-5">{plan.chapters.map((p) => <li key={p}>{p}</li>)}</ol></div>}
      {plan.thumbnail_text && <Row k="Thumbnail" v={`${plan.thumbnail_text} — ${plan.thumbnail_image_prompt}`} />}
      <Row k="Call to action" v={plan.call_to_action} />
      {topic && <Row k="Why trending" v={topic.why_trending} />}
      {sources?.length > 0 && (
        <div>
          <span className="font-semibold">Inspired by trends</span>
          <ul className="mt-1 space-y-1">
            {sources.map((t) => (
              <li key={t.yt_id}>
                <a href={`https://youtube.com/watch?v=${t.yt_id}`} target="_blank" rel="noreferrer" className="text-indigo-600 hover:underline">{t.title}</a>
                <span className="text-slate-500"> · {t.views.toLocaleString()} views</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function Row({ k, v }) {
  return v ? <div><span className="font-semibold">{k}: </span>{v}</div> : null;
}

function Files({ files, artifacts, pubs }) {
  const extra = Object.entries(artifacts || {}).filter(([k, val]) => !(k in files) && typeof val !== "object");
  return (
    <section className="card text-sm">
      <div className="label mb-2">Files &amp; data</div>
      <ul className="space-y-1">
        {Object.entries(files).map(([k, p]) => (
          <li key={k} className="flex justify-between gap-2">
            <span className="text-slate-500">{k}</span>
            <a href={fileUrl(p)} target="_blank" rel="noreferrer" className="truncate text-indigo-600 hover:underline" title={p}>{p.split("/").pop()}</a>
          </li>
        ))}
        {extra.map(([k, val]) => (
          <li key={k} className="flex justify-between gap-2"><span className="text-slate-500">{k}</span><span className="truncate">{String(val)}</span></li>
        ))}
      </ul>
      {pubs?.length > 0 && (
        <div className="mt-3">
          <div className="text-xs font-semibold text-slate-500">Publications</div>
          {pubs.map((p) => <div key={p.id}>{p.platform}: {p.status} {p.url && <a className="text-indigo-600" href={p.url} target="_blank" rel="noreferrer">{p.url}</a>}</div>)}
        </div>
      )}
    </section>
  );
}
