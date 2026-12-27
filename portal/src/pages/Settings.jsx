import { useEffect, useState } from "react";
import { CheckCircle2, Save, XCircle } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Loading } from "../components/ui.jsx";

const GROUPS = [
  { title: "Network", keys: ["niche", "youtube_privacy", "presenter_mode", "allow_security_education"] },
  { title: "Voice & quality", keys: ["max_wer", "hi_max_wer", "background_music_volume", "onscreen_ai_label", "description_ai_disclosure"] },
  { title: "Capacity, research & AI brain", keys: ["daily_compute_hours", "work_minutes_short", "work_minutes_long", "trend_interval_hours", "ollama_model"] },
];

export default function Settings() {
  const q = useApi("/settings", { refetchInterval: false });
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Settings</h1>
        <p className="text-sm text-slate-500">Per-channel settings (language, priority, volume, voice, intro) are on the <a className="text-indigo-600 underline" href="/channels">Channels</a> page. These are network-wide, saved to <code>.env</code>. Agents use the new values from their next run. API keys are never shown here.</p>
      </div>
      <Loading q={q}>{(data) => <Form data={data} />}</Loading>
    </div>
  );
}

function Form({ data }) {
  const byKey = Object.fromEntries(data.fields.map((f) => [f.key, f]));
  const [values, setValues] = useState(() => Object.fromEntries(data.fields.map((f) => [f.key, f.value])));
  useEffect(() => setValues(Object.fromEntries(data.fields.map((f) => [f.key, f.value]))), [data]);
  const action = useAction();
  const changed = Object.fromEntries(
    Object.entries(values).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(byKey[k].value)),
  );
  const set = (k, v) => setValues((xs) => ({ ...xs, [k]: v }));

  return (
    <>
      {GROUPS.map((g) => (
        <section key={g.title} className="card">
          <div className="label mb-4">{g.title}</div>
          <div className="grid gap-4 md:grid-cols-2">
            {g.keys.filter((k) => byKey[k]).map((k) => (
              <Field key={k} field={byKey[k]} value={values[k]} onChange={(v) => set(k, v)} dirty={k in changed} />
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
        <button className="btn-primary shadow-lg" disabled={!Object.keys(changed).length || action.isPending} onClick={() => action.mutate({ path: "/settings", body: changed })}>
          <Save className="h-4 w-4" /> Save {Object.keys(changed).length ? `${Object.keys(changed).length} change(s)` : ""}
        </button>
      </div>
    </>
  );
}

function Field({ field, value, onChange, dirty }) {
  const { kind, label, help } = field;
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
        {[["en", "English"], ["hi", "Hindi (AIguruHindi)"]].map(([code, name]) => (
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
      <span className={`mb-1 block text-sm font-medium ${dirty ? "text-indigo-700" : ""}`}>{label}{dirty ? " •" : ""}</span>
      {input}
      {help && <span className="mt-1 block text-xs text-slate-500">{help}</span>}
    </label>
  );
}
