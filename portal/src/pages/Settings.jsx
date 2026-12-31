import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, Loader2, Lock, Save, Sparkles, XCircle } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Loading } from "../components/ui.jsx";

const GROUPS = [
  { title: "Network", keys: ["niche", "youtube_privacy", "presenter_mode", "allow_security_education", "upload_backlog_limit"] },
  { title: "Writing & research", keys: ["research_enabled", "hindi_polish", "ollama_model"] },
  { title: "Voice & quality", keys: ["max_wer", "hi_max_wer", "background_music_volume", "onscreen_ai_label", "description_ai_disclosure"] },
  { title: "Capacity", keys: ["daily_compute_hours", "work_minutes_short", "work_minutes_long", "trend_interval_hours"] },
];

const APPLIES = {
  live: ["Live", "bg-emerald-100 text-emerald-800", "Takes effect on the next item"],
  next: ["Next cycle", "bg-sky-100 text-sky-800", "Saved now; a running cycle keeps the old value until it ends"],
  locked: ["Locked while running", "bg-amber-100 text-amber-800", "Can't change half-way through a cycle"],
};
const STAGE = { planning: "planning", writing: "writing", verifying: "checking", voicing: "voicing", rendering: "rendering", uploading: "uploading" };

export default function Settings() {
  const q = useApi("/settings", { refetchInterval: false });
  const run = useApi("/run-state", { refetchInterval: 3000 });
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Settings</h1>
        <p className="text-sm text-slate-500">Per-channel settings (language, priority, Shorts per day, approval, voice, intro) are on the <Link className="text-indigo-600 underline" to="/channels">Channels</Link> page and apply live. Who writes the scripts (cloud / this Mac) is on the <Link className="text-indigo-600 underline" to="/ai">AI writer</Link> page, also live. These are network-wide, saved to <code>.env</code>; each shows when it takes effect. API keys are never shown here.</p>
      </div>
      <RunBar run={run.data} />
      <Loading q={q}>{(data) => <Form data={data} running={run.data ? run.data.running : data.run?.running} />}</Loading>
    </div>
  );
}

function RunBar({ run }) {
  if (!run) return null;
  if (!run.running) return <div className="card flex items-center gap-2 py-2.5 text-sm text-slate-600"><span className="h-2.5 w-2.5 rounded-full bg-slate-300" /> No cycle running — every setting can be changed.</div>;
  return (
    <div className="card flex flex-wrap items-center gap-2 border-amber-200 bg-amber-50/70 py-2.5 text-sm">
      <Loader2 className="h-4 w-4 animate-spin text-amber-600" />
      <b>Cycle running</b>
      {run.stage && <span>· {STAGE[run.stage] || run.stage} {run.total > 1 ? `${run.done}/${run.total}` : ""}{run.video_id ? <> on <Link className="underline" to={`/content/${run.video_id}`}>#{run.video_id}</Link></> : null}{run.detail ? <span className="text-slate-500"> — {run.detail}</span> : null}</span>}
      <span className="ml-auto flex items-center gap-1 text-xs text-amber-800"><Lock className="h-3.5 w-3.5" /> “Locked while running” settings unlock when it ends</span>
    </div>
  );
}

function Form({ data, running }) {
  const byKey = Object.fromEntries(data.fields.map((f) => [f.key, f]));
  const [values, setValues] = useState(() => Object.fromEntries(data.fields.map((f) => [f.key, f.value])));
  useEffect(() => setValues(Object.fromEntries(data.fields.map((f) => [f.key, f.value]))), [data]);
  const action = useAction();
  const changed = Object.fromEntries(
    Object.entries(values).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(byKey[k].value)),
  );
  const blocked = running ? Object.keys(changed).filter((k) => byKey[k].applies === "locked") : [];
  const grouped = new Set(GROUPS.flatMap((g) => g.keys));
  const groups = [...GROUPS, { title: "Other", keys: data.fields.map((f) => f.key).filter((k) => !grouped.has(k)) }].filter((g) => g.keys.length);
  const set = (k, v) => setValues((xs) => ({ ...xs, [k]: v }));

  return (
    <>
      <section className="card flex flex-wrap items-center gap-3 py-3">
        <Sparkles className="h-4 w-4 text-indigo-500" />
        <span className="text-sm">Cloud writer (Gemini / Groq) with this Mac as the fallback — on/off, order, limits and live usage:</span>
        <Link to="/ai" className="btn-ghost ml-auto">Open AI writer</Link>
      </section>
      {groups.map((g) => (
        <section key={g.title} className="card">
          <div className="label mb-4">{g.title}</div>
          <div className="grid gap-4 md:grid-cols-2">
            {g.keys.filter((k) => byKey[k]).map((k) => (
              <Field key={k} field={byKey[k]} value={values[k]} onChange={(v) => set(k, v)} dirty={k in changed} locked={running && byKey[k].applies === "locked"} />
            ))}
          </div>
        </section>
      ))}
      <section className="card">
        <div className="label mb-3">Connected accounts</div>
        <ul className="grid gap-1.5 text-sm sm:grid-cols-2">
          {Object.entries(data.secrets).map(([k, ok]) => (
            <li key={k} className="flex items-center gap-2">
              {ok ? <CheckCircle2 className="h-4 w-4 text-emerald-500" /> : <XCircle className="h-4 w-4 text-slate-300" />}
              <code className="text-xs">{k.toUpperCase()}</code> <span className="text-slate-500">{ok ? "set" : "not set"}</span>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-xs text-slate-500">Keys are edited in the <code>.env</code> file directly, never through the browser.</p>
      </section>
      <div className="sticky bottom-4 flex justify-end">
        {blocked.length > 0 && <span className="mr-3 self-center rounded-lg bg-amber-100 px-3 py-1.5 text-xs text-amber-800 shadow">A cycle started — undo the locked change(s) or wait for it to finish</span>}
        <button className="btn-primary shadow-lg" disabled={!Object.keys(changed).length || blocked.length > 0 || action.isPending} onClick={() => action.mutate({ path: "/settings", body: changed })}>
          <Save className="h-4 w-4" /> Save {Object.keys(changed).length ? `${Object.keys(changed).length} change(s)` : ""}
        </button>
      </div>
    </>
  );
}

function Field({ field, value, onChange, dirty, locked }) {
  const { kind, label, help } = field;
  const [badge, badgeCls, badgeHelp] = APPLIES[field.applies] || APPLIES.next;
  let input;
  if (kind.startsWith("choice:")) {
    input = (
      <select className="input w-full" value={value} onChange={(e) => onChange(e.target.value)}>
        {kind.slice(7).split("|").map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    );
  } else if (kind === "bool") {
    input = (
      <label className="flex items-center gap-2 pt-1 text-sm">
        <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} /> {value ? "On" : "Off"}
      </label>
    );
  } else if (kind === "languages") {
    input = (
      <div className="flex gap-4 pt-1">
        {[["en", "English"], ["hi", "Hindi"]].map(([code, name]) => (
          <label key={code} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={value.includes(code)}
              onChange={(e) => onChange(e.target.checked ? [...value, code] : value.filter((x) => x !== code))}
            />
            {name}
          </label>
        ))}
      </div>
    );
  } else if (kind === "list") {
    input = <input className="input w-full" value={value.join(", ")} onChange={(e) => onChange(e.target.value.split(",").map((x) => x.trim()).filter(Boolean))} />;
  } else if (kind === "int" || kind === "float") {
    input = <input type="number" step={kind === "int" ? 1 : 0.01} className="input w-full" value={value} onChange={(e) => onChange(kind === "int" ? parseInt(e.target.value || "0", 10) : parseFloat(e.target.value || "0"))} />;
  } else {
    input = <input className="input w-full" value={value} onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <label className="block">
      <span className={`mb-1 flex flex-wrap items-center gap-2 text-sm font-medium ${dirty ? "text-indigo-700" : ""}`}>
        {label}{dirty ? " •" : ""}
        <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${badgeCls}`} title={badgeHelp}>{badge}</span>
      </span>
      <fieldset disabled={locked && !dirty} className={locked && !dirty ? "cursor-not-allowed opacity-50" : ""}>{input}</fieldset>
      {locked && <span className="mt-1 flex items-center gap-1 text-xs text-amber-700"><Lock className="h-3 w-3" /> A cycle is running — change this when it finishes.</span>}
      {help && <span className="mt-1 block text-xs text-slate-500">{help}</span>}
    </label>
  );
}
