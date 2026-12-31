import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AlertTriangle, ArrowDown, ArrowUp, CheckCircle2, Clock, Cloud, Cpu, Loader2, PlugZap, RotateCcw, Save, XCircle } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Ago, Empty, Loading, asDate, tooltipProps } from "../components/ui.jsx";
import { useUrlState } from "../components/nav.jsx";

const COLORS = { gemini: "#4f46e5", mac: "#64748b" };
const GROQ_COLORS = ["#f97316", "#f59e0b", "#e11d48", "#a855f7"];
const colorOf = (id, ids) => COLORS[id] || GROQ_COLORS[Math.max(0, ids.filter((x) => x.startsWith("groq")).indexOf(id)) % GROQ_COLORS.length];
const nameOf = (p) => (p.kind === "mac" ? "This Mac" : p.kind === "gemini" ? "Google Gemini" : "Groq");
const fmt = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${Math.round(n / 1e3)}K` : String(n));
const time = (v) => asDate(v)?.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

export default function AIWriter() {
  const q = useApi("/ai", { refetchInterval: 3000 });
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">AI writer</h1>
        <p className="text-sm text-slate-500">
          Who writes scripts, research, fact checks and slides. Cloud providers are tried in this order; if one is off, out of
          its daily limit or fails, the next one writes — and this Mac's model always comes last, so production never stops.
          Changes apply from the <b>very next AI call</b>, even during a running cycle. Only prompt text goes out (topic, public
          sources, the script) — never keys, personal data or YouTube data.
        </p>
      </div>
      <Loading q={q}>{(data) => <Page data={data} />}</Loading>
    </div>
  );
}

function Page({ data }) {
  return (
    <>
      <NowBar data={data} />
      <Providers data={data} />
      <Feed />
      <div className="grid gap-6 xl:grid-cols-2"><Charts data={data} /></div>
    </>
  );
}

function NowBar({ data }) {
  const now = data.now;
  return (
    <div className={`card flex flex-wrap items-center gap-3 py-3 ${now ? "border-indigo-200 bg-indigo-50/60" : ""}`}>
      {now ? <Loader2 className="h-4 w-4 animate-spin text-indigo-600" /> : <span className="h-2.5 w-2.5 rounded-full bg-slate-300" />}
      <span className="text-sm">
        {now ? (
          <>
            <b>{now.provider === "mac" ? "This Mac" : now.provider}</b> is writing <b>{now.task}</b>
            {now.video_id ? <> for <Link className="text-indigo-600 underline" to={`/content/${now.video_id}`}>#{now.video_id}</Link></> : null}
            <span className="text-slate-500"> · started <Ago value={now.since} /></span>
          </>
        ) : data.running ? "A cycle is running — no AI call at this moment (voicing / rendering)." : "Idle — no cycle running."}
      </span>
      <span className="ml-auto text-xs text-slate-500">
        Cloud writing is <b className={data.enabled ? "text-emerald-600" : "text-slate-700"}>{data.enabled ? "ON" : "OFF"}</b> · daily limits reset {asDate(data.reset_at)?.toLocaleString([], { hour: "2-digit", minute: "2-digit", weekday: "short" })}
      </span>
    </div>
  );
}

function Providers({ data }) {
  const action = useAction();
  const [list, setList] = useState(data.providers);
  const [enabled, setEnabled] = useState(data.enabled);
  const [dirty, setDirty] = useState(false);
  const [newModel, setNewModel] = useState("");
  // follow the server unless you are editing
  useEffect(() => { if (!dirty) { setList(data.providers); setEnabled(data.enabled); } }, [data, dirty]);
  const live = Object.fromEntries(data.providers.map((p) => [p.id, p]));
  const edit = (fn) => { setDirty(true); setList((xs) => fn(xs.map((p) => ({ ...p })))); };
  const move = (i, d) => edit((xs) => { const j = i + d; if (j < 0 || j >= xs.length) return xs; [xs[i], xs[j]] = [xs[j], xs[i]]; return xs; });
  const save = (body) => action.mutate({ path: "/ai/config", body }, { onSuccess: () => setDirty(false) });
  const strip = (p) => ({ kind: p.kind, model: p.model, enabled: p.enabled, daily_requests: p.daily_requests, daily_tokens: p.daily_tokens });
  const ids = data.providers.map((p) => p.id);
  const [detail, setDetail] = useState(null);

  return (
    <section className="card">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="label">Writers, in order</div>
        <label className="ml-auto flex cursor-pointer items-center gap-2 text-sm font-medium">
          <span>Cloud writing</span>
          <button
            type="button"
            className={`relative h-6 w-11 rounded-full transition ${enabled ? "bg-emerald-500" : "bg-slate-300"}`}
            onClick={() => { const v = !enabled; setEnabled(v); save({ enabled: v }); }}
            disabled={action.isPending}
            aria-label="Cloud writing on or off"
          >
            <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition ${enabled ? "left-[22px]" : "left-0.5"}`} />
          </button>
        </label>
      </div>
      {!enabled && <p className="mb-3 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-600">Cloud writing is off: this Mac writes everything (as before). Switch it on when the providers below show a green Test.</p>}
      <div className="space-y-2">
        {list.map((p, i) => {
          const l = live[p.id] || p;
          return (
            <div key={p.id} className={`flex flex-wrap items-center gap-3 rounded-xl border p-3 ${p.enabled ? "border-slate-200" : "border-dashed border-slate-200 opacity-60"}`}>
              <div className="flex flex-col">
                <button className="btn-icon h-6 w-6" onClick={() => move(i, -1)} disabled={i === 0} aria-label="Move up"><ArrowUp className="h-3.5 w-3.5" /></button>
                <button className="btn-icon h-6 w-6" onClick={() => move(i, 1)} disabled={i === list.length - 1} aria-label="Move down"><ArrowDown className="h-3.5 w-3.5" /></button>
              </div>
              <span className="flex h-9 w-9 items-center justify-center rounded-xl text-white" style={{ background: colorOf(p.id, ids) }}>
                {p.kind === "mac" ? <Cpu className="h-4 w-4" /> : <Cloud className="h-4 w-4" />}
              </span>
              <div className="min-w-[12rem] flex-1">
                <div className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                  {i + 1}. {nameOf(p)} <code className="rounded bg-slate-100 px-1.5 text-xs font-normal">{l.model_label || p.model}</code>
                  {p.kind !== "mac" && (l.key_set
                    ? <span className="flex items-center gap-1 text-xs font-normal text-emerald-600"><CheckCircle2 className="h-3.5 w-3.5" /> key set</span>
                    : <span className="flex items-center gap-1 text-xs font-normal text-rose-600"><XCircle className="h-3.5 w-3.5" /> key missing ({p.kind.toUpperCase()}_API_KEY in .env)</span>)}
                </div>
                <Usage p={p} l={l} />
                <Health l={l} onDetails={setDetail} onRetry={() => action.mutate(`/ai/unpark/${p.id}`)} />
              </div>
              {p.kind !== "mac" && (
                <div className="flex items-center gap-2 text-xs text-slate-500">
                  {p.kind === "gemini" && (
                    <label className="flex flex-col">model
                      <input className="input w-40 px-2 py-1" value={p.model} placeholder="auto (newest Flash)" title="Blank = newest Flash model. If it is busy, pick an older one, e.g. gemini-3.5-flash"
                        onChange={(e) => edit((xs) => { xs[i].model = e.target.value.trim(); return xs; })} />
                    </label>
                  )}
                  <label className="flex flex-col">req/day
                    <input type="number" min={0} className="input w-20 px-2 py-1" value={p.daily_requests} title="0 = no own limit"
                      onChange={(e) => edit((xs) => { xs[i].daily_requests = parseInt(e.target.value || "0", 10); return xs; })} />
                  </label>
                  <label className="flex flex-col">tokens/day
                    <input type="number" min={0} step={10000} className="input w-28 px-2 py-1" value={p.daily_tokens} title="0 = no own limit"
                      onChange={(e) => edit((xs) => { xs[i].daily_tokens = parseInt(e.target.value || "0", 10); return xs; })} />
                  </label>
                </div>
              )}
              <div className="flex items-center gap-2">
                {p.kind !== "mac" && (
                  <button className="btn-ghost" disabled={action.isPending || !l.key_set} onClick={() => action.mutate(`/ai/test/${p.id}`)}>
                    <PlugZap className="h-4 w-4" /> Test
                  </button>
                )}
                <label className="flex items-center gap-1.5 text-sm" title={p.kind === "mac" ? "Off = the Mac writes only when every cloud provider fails" : ""}>
                  <input type="checkbox" checked={p.enabled} onChange={(e) => edit((xs) => { xs[i].enabled = e.target.checked; return xs; })} />
                  {p.kind === "mac" ? (p.enabled ? "in order" : "last resort only") : p.enabled ? "On" : "Off"}
                </label>
                {p.kind === "groq" && (
                  <button className="btn-icon" title="Remove" onClick={() => edit((xs) => xs.filter((_, k) => k !== i))}><XCircle className="h-4 w-4" /></button>
                )}
              </div>
            </div>
          );
        })}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <input className="input w-72" placeholder="Add a Groq model, e.g. llama-3.3-70b-versatile" value={newModel} onChange={(e) => setNewModel(e.target.value)} />
        <button className="btn-ghost" disabled={!newModel.trim()} onClick={() => {
          edit((xs) => { const mac = xs.findIndex((p) => p.kind === "mac"); xs.splice(mac < 0 ? xs.length : mac, 0, { id: `groq:${newModel.trim()}`, kind: "groq", model: newModel.trim(), enabled: true, daily_requests: 100, daily_tokens: 200000 }); return xs; });
          setNewModel("");
        }}>Add</button>
        <span className="text-xs text-slate-500">The Mac's model is set in Settings → “AI brain”. Writers below the Mac (when the Mac is “in order”) are never used.</span>
        {detail && <CallDetail id={detail} onClose={() => setDetail(null)} />}
        <div className="ml-auto flex gap-2">
          {dirty && <button className="btn-ghost" onClick={() => { setDirty(false); setList(data.providers); }}><RotateCcw className="h-4 w-4" /> Undo</button>}
          <button className="btn-primary" disabled={!dirty || action.isPending} onClick={() => save({ providers: list.map(strip) })}><Save className="h-4 w-4" /> Save order & limits</button>
        </div>
      </div>
    </section>
  );
}

const TONE = {
  limit: "border-amber-200 bg-amber-50 text-amber-800",
  busy: "border-amber-200 bg-amber-50 text-amber-800",
  key: "border-rose-200 bg-rose-50 text-rose-700",
  invalid: "border-rose-200 bg-rose-50 text-rose-700",
  network: "border-rose-200 bg-rose-50 text-rose-700",
  other: "border-rose-200 bg-rose-50 text-rose-700",
};

// One clear line: paused (until when, why) or the current problem — old errors that were followed by a success are not shown.
function Health({ l, onDetails, onRetry }) {
  const err = l.last_error;
  const until = l.parked_until && asDate(l.parked_until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  if (!err && !until) return null;
  const tone = TONE[err?.kind] || TONE.limit;
  return (
    <div className={`mt-2 inline-flex max-w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border px-2.5 py-1 text-xs ${tone}`}>
      {until ? <Clock className="h-3.5 w-3.5 shrink-0" /> : <AlertTriangle className="h-3.5 w-3.5 shrink-0" />}
      <span className="font-medium">{err ? err.short : `Paused — ${l.parked_reason}`}</span>
      {until && <span>· retries after {until}</span>}
      {err && <span className="opacity-70">· {err.task}, <Ago value={err.at} /></span>}
      {err && <button className="underline" onClick={() => onDetails(err.id)}>details</button>}
      {until && <button className="underline" onClick={onRetry}>try now</button>}
    </div>
  );
}

function Usage({ p, l }) {
  const bars = [];
  if (p.kind !== "mac") {
    bars.push(["requests", l.used_requests, p.daily_requests]);
    bars.push(["tokens", l.used_tokens, p.daily_tokens]);
  }
  return (
    <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
      <span>today: <b className="text-slate-700">{l.calls}</b> calls{l.failed ? <span className="text-slate-400"> · {l.failed} fell back</span> : null}</span>
      {bars.map(([what, used, limit]) => (
        <span key={what} className="flex items-center gap-1.5">
          {what} {fmt(used)}{limit ? ` / ${fmt(limit)}` : ""}
          {limit ? (
            <span className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-100">
              <span className={`block h-full ${used / limit > 0.9 ? "bg-rose-500" : used / limit > 0.6 ? "bg-amber-500" : "bg-emerald-500"}`} style={{ width: `${Math.min(100, (100 * used) / limit)}%` }} />
            </span>
          ) : null}
        </span>
      ))}
    </div>
  );
}

const writerLabel = (r) => (r.provider === "mac" ? `Mac · ${r.model}` : r.provider === "gemini" ? `Gemini · ${r.model}` : r.provider.replace("groq:", "Groq · "));
const fullTime = (v) => asDate(v)?.toLocaleString([], { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" });

function Feed() {
  const [provider, setProvider] = useUrlState("provider");
  const [task, setTask] = useUrlState("task");
  const [ok, setOk] = useUrlState("ok");
  const [fq, setFq] = useUrlState("q");
  const [pageRaw, setPageRaw] = useUrlState("page", "0");
  const page = Number(pageRaw) || 0;
  const setPage = (n) => setPageRaw(String(n));
  const f = { provider, task, ok, q: fq };
  const setters = { provider: setProvider, task: setTask, ok: setOk, q: setFq };
  const [open, setOpen] = useState(null);
  const size = 50;
  const params = new URLSearchParams({ offset: String(page * size), limit: String(size) });
  Object.entries(f).forEach(([k, v]) => v !== "" && params.set(k, v));
  const q = useApi(`/ai/calls?${params}`, { refetchInterval: page === 0 ? 3000 : false, placeholderData: (prev) => prev });
  const data = q.data;
  const set = (k, v) => { setPage(0); setters[k](v); };
  const pages = data ? Math.max(1, Math.ceil(data.total / size)) : 1;
  return (
    <section className="card">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="label mr-auto">Every AI call {page === 0 ? "(live)" : ""} · {data?.total ?? 0}</div>
        <select className="input py-1 text-xs" value={f.provider} onChange={(e) => set("provider", e.target.value)}>
          <option value="">All writers</option>
          {(data?.providers || []).map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
        <select className="input py-1 text-xs" value={f.task} onChange={(e) => set("task", e.target.value)}>
          <option value="">All steps</option>
          {(data?.tasks || []).map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
        <select className="input py-1 text-xs" value={f.ok} onChange={(e) => set("ok", e.target.value)}>
          <option value="">Any result</option><option value="true">ok</option><option value="false">failed</option>
        </select>
        <input className="input w-40 py-1 text-xs" placeholder="Search text…" value={f.q} onChange={(e) => set("q", e.target.value)} />
      </div>
      {!data?.items.length ? <Empty>No AI calls match.</Empty> : (
        <div className="max-h-[40rem] overflow-auto">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-white text-slate-500 dark:bg-[#121a2e]">
              <tr><th className="py-1.5 pr-2">Time</th><th className="pr-2">Video</th><th className="pr-2">Step</th><th className="pr-2">Writer</th><th className="pr-2 text-right">Secs</th><th className="pr-2 text-right">In / out</th><th>Result</th></tr>
            </thead>
            <tbody>
              {data.items.map((r) => (
                <tr key={r.id} onClick={() => setOpen(r.id)} className="cursor-pointer border-t border-slate-100 align-top hover:bg-indigo-50/60">
                  <td className="whitespace-nowrap py-1.5 pr-2 text-slate-500">{time(r.at)}</td>
                  <td className="max-w-[22rem] truncate pr-2" title={r.title}>{r.video_id ? `#${r.video_id} ${r.title}` : "—"}</td>
                  <td className="whitespace-nowrap pr-2">{r.task}</td>
                  <td className="whitespace-nowrap pr-2">{writerLabel(r)}</td>
                  <td className="pr-2 text-right tabular-nums">{r.seconds}</td>
                  <td className="whitespace-nowrap pr-2 text-right tabular-nums">{r.tokens ? `${fmt(r.tokens_in)} / ${fmt(r.tokens_out)}` : "—"}</td>
                  <td className="max-w-[26rem] truncate" title="Click for full details">{r.ok ? <span className="text-emerald-600">ok</span> : <span className="text-rose-600">failed</span>}{r.requests > 1 ? <span className="text-amber-600"> · {r.requests} tries</span> : null}{r.summary ? <span className={r.ok ? "text-slate-400" : "text-rose-500"}> · {r.summary}</span> : null}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="mt-2 flex items-center justify-between text-xs text-slate-500">
        <span>Click a row for every detail — the prompt sent and the reply received.</span>
        <span className="flex items-center gap-2">
          <button className="btn-ghost px-2 py-0.5" disabled={page === 0} onClick={() => setPage(page - 1)}>Newer</button>
          page {page + 1} / {pages}
          <button className="btn-ghost px-2 py-0.5" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Older</button>
        </span>
      </div>
      {open && <CallDetail id={open} onClose={() => setOpen(null)} />}
    </section>
  );
}

function Block({ title, text }) {
  const [copied, setCopied] = useState(false);
  if (!text) return null;
  return (
    <div className="mt-3">
      <div className="mb-1 flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-slate-500">
        {title}
        <button className="normal-case text-indigo-600 hover:underline" onClick={() => { navigator.clipboard?.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 1200); }}>{copied ? "copied" : "copy"}</button>
      </div>
      <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-3 text-[11px] leading-relaxed text-slate-800 dark:bg-slate-900 dark:text-slate-200">{text}</pre>
    </div>
  );
}

function pretty(s) {
  try { return JSON.stringify(JSON.parse(s), null, 2); } catch { return s; }
}

function CallDetail({ id, onClose }) {
  const q = useApi(`/ai/calls/${id}`, { refetchInterval: false });
  useEffect(() => { const k = (e) => e.key === "Escape" && onClose(); window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k); }, [onClose]);
  const d = q.data;
  const facts = d && [
    ["Time", fullTime(d.at)], ["Call id", `#${d.id}`], ["Step", d.task], ["Writer", writerLabel(d)], ["Model", d.model || "—"],
    ["Result", d.ok ? "ok" : "failed"], ["Seconds", d.seconds], ["HTTP requests (incl. fix attempts)", d.requests],
    ["Tokens in (prompt)", d.tokens_in?.toLocaleString()], ["Tokens out (reply + thinking)", d.tokens_out?.toLocaleString()],
  ];
  const req = d?.request;
  useEffect(() => { const prev = document.body.style.overflow; document.body.style.overflow = "hidden"; return () => { document.body.style.overflow = prev; }; }, []);
  // A portal to <body>: the page's fade-in animation (a CSS transform) would otherwise pin this panel to the
  // top of the page instead of the screen.
  return createPortal(
    <div className="fixed inset-0 z-[100] flex justify-end bg-slate-900/40 backdrop-blur-[1px]" onClick={onClose}>
      <div className="flex h-full w-full max-w-3xl flex-col bg-white shadow-2xl dark:bg-[#0f172a]" onClick={(e) => e.stopPropagation()}>
        <div className="flex shrink-0 items-center gap-2 border-b border-slate-200 px-5 py-3 dark:border-slate-700">
          <h2 className="text-lg font-bold">AI call #{id}</h2>
          {d && <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${d.ok ? "bg-emerald-100 text-emerald-800" : "bg-rose-100 text-rose-700"}`}>{d.ok ? "ok" : "failed"}</span>}
          <button className="btn-ghost ml-auto" onClick={onClose}>Close (Esc)</button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        {!d ? <div className="text-sm text-slate-500">Loading…</div> : (
          <>
            {d.video_id ? <Link to={`/content/${d.video_id}`} className="text-sm text-indigo-600 underline">Video #{d.video_id} · {d.title}</Link> : <div className="text-sm text-slate-500">Not tied to a video (topic scan, reels, test)</div>}
            <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-1.5 text-sm">
              {facts.map(([k, v]) => (<div key={k} className="contents"><dt className="text-slate-500">{k}</dt><dd className={k === "Result" ? (d.ok ? "text-emerald-600" : "text-rose-600") : "font-medium"}>{v}</dd></div>))}
            </dl>
            {d.note && <Block title={d.ok ? "Notes (providers skipped / fallbacks before this one)" : "Error"} text={d.note} />}
            {req?.system && <Block title="System prompt sent" text={req.system} />}
            {req?.messages && <Block title={`Messages sent (${req.messages.length})`} text={req.messages.map((m) => `[${m.role}]\n${m.content}`).join("\n\n")} />}
            {req?.raw && <Block title="Request (cut at 40,000 characters)" text={req.raw} />}
            {!req && <p className="mt-3 text-xs text-slate-500">This call was recorded before prompts and replies were kept.</p>}
            <Block title="Reply received" text={pretty(d.response)} />
          </>
        )}
        </div>
      </div>
    </div>,
    document.body,
  );
}

function Charts({ data }) {
  const ids = [...new Set([...data.providers.map((p) => p.id), ...data.history.flatMap((d) => Object.keys(d.by_provider))])];
  const rows = data.history.map((d) => ({ day: d.day.slice(5), ...d.by_provider, failed: d.failed, avg: d.avg_write_s }));
  if (!rows.length) return <section className="card"><div className="label mb-3">Last 14 days</div><Empty>Charts appear after the first AI calls.</Empty></section>;
  return (
    <>
      <section className="card">
        <div className="label mb-3">Calls per writer per day</div>
        <div className="h-56">
          <ResponsiveContainer>
            <BarChart data={rows}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey="day" tick={{ fontSize: 11 }} /><YAxis tick={{ fontSize: 11 }} width={32} />
              <Tooltip {...tooltipProps} /><Legend wrapperStyle={{ fontSize: 11 }} />
              {ids.map((id) => <Bar key={id} dataKey={id} name={id === "mac" ? "Mac" : id.replace("groq:", "Groq ")} stackId="a" fill={colorOf(id, ids)} />)}
            </BarChart>
          </ResponsiveContainer>
        </div>
      </section>
      <section className="card">
        <div className="label mb-3">Failures / fallbacks per day · average seconds per script</div>
        <div className="h-44">
          <ResponsiveContainer>
            <BarChart data={rows}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey="day" tick={{ fontSize: 11 }} /><YAxis tick={{ fontSize: 11 }} width={32} />
              <Tooltip {...tooltipProps} /><Legend wrapperStyle={{ fontSize: 11 }} />
              <Bar dataKey="failed" name="failed calls" fill="#e11d48" />
              <Bar dataKey="avg" name="avg secs / script" fill="#0ea5e9" />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </section>
    </>
  );
}
