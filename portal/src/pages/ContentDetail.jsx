import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Check, ExternalLink, ShieldAlert, ShieldCheck, Unlock, X } from "lucide-react";
import { fileUrl, useAction, useApi } from "../api.js";
import { Ago, Empty, Format, Loading, Status } from "../components/ui.jsx";
import { EventList } from "./Dashboard.jsx";

export default function ContentDetail() {
  const { id } = useParams();
  const q = useApi(`/content/${id}`);
  return (
    <div className="space-y-6">
      <Link to="/content" className="inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800">
        <ArrowLeft className="h-4 w-4" /> All content
      </Link>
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
            <Format value={v.format} /> <Status value={v.status} /> <span className="text-xs text-slate-500">#{v.id} · created <Ago value={v.created_at} /> · updated <Ago value={v.updated_at} /></span>
          </div>
          <h1 className="text-xl font-bold">{v.title}</h1>
          {v.youtube_url && (
            <a href={v.youtube_url} target="_blank" rel="noreferrer" className="mt-1 inline-flex items-center gap-1 text-sm text-indigo-600 hover:underline">
              {v.youtube_url} <ExternalLink className="h-3 w-3" />
            </a>
          )}
          {v.error && <p className="mt-2 rounded bg-rose-50 p-2 text-sm text-rose-700">{v.error}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {v.status === "awaiting_approval" && (
            <>
              <button className="btn-primary" onClick={() => act("approve")}><Check className="h-4 w-4" /> {v.format === "community" ? "Mark posted" : "Approve"}</button>
              <button className="btn-danger" onClick={() => act("reject")}><X className="h-4 w-4" /> Reject</button>
            </>
          )}
          {v.status === "blocked" && (
            <button className="btn-ghost" onClick={() => window.confirm("Override Content Verify for this item? It will still need your approval before upload.") && act("unblock")}>
              <Unlock className="h-4 w-4" /> Unblock after review
            </button>
          )}
        </div>
        {action.data?.message && <div className="w-full text-sm text-emerald-700">{action.data.message}</div>}
        {action.error && <div className="w-full text-sm text-rose-700">{action.error.message}</div>}
      </header>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <Media files={files} format={v.format} />
          {v.format === "community" ? <CommunityPost post={v.script} /> : <Script segments={segments} timing={timing} script={v.script} />}
        </div>
        <div className="space-y-6">
          <Verify report={v.verify_report} warnings={v.artifacts?.verify_warnings} />
          <section className="card">
            <div className="label mb-3">History</div>
            <EventList events={v.events} showVideo={false} />
          </section>
          <Plan plan={v.plan} topic={v.topic} sources={v.trend_sources} />
          <Files files={files} artifacts={v.artifacts} pubs={v.publications} />
        </div>
      </div>
    </>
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
          <div className="mb-1 text-sm font-medium">Cloned voice-over</div>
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

function CommunityPost({ post }) {
  if (!post) return <section className="card"><Empty>Post not written yet.</Empty></section>;
  return (
    <section className="card">
      <div className="label mb-2">Community post</div>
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
          {pubs.map((p) => <div key={p.id}>{p.platform}: {p.status} {p.url && <a className="text-indigo-600" href={p.url}>{p.url}</a>}</div>)}
        </div>
      )}
    </section>
  );
}
