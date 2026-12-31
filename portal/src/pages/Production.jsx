import { Factory, Play, Search, Timer, X } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Empty, Loading } from "../components/ui.jsx";
import { clock, duration, fromNow, ProductionCard } from "../components/production.jsx";
import { ChannelPicker } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";
import { useUrlState } from "../components/nav.jsx";

const STEP_LABEL = { writing: "Write", verifying: "Verify", voicing: "Voice", rendering: "Render", sending: "To your phone", uploading: "Upload" };
// every step a video can be at, in line order (approval sits between the phone and the upload)
const STEP_FILTERS = [
  ["writing", "Write"], ["verifying", "Verify"], ["voicing", "Voice"], ["rendering", "Render"],
  ["sending", "To your phone"], ["approval", "Your approval"], ["uploading", "Upload"],
];
const STATE_FILTERS = [["", "Any state"], ["live", "Working right now"], ["queued", "Waiting in line"]];
const SORTS = [["line", "Line order"], ["newest", "Newest first"], ["oldest", "Oldest first"], ["progress", "Most done first"], ["stuck", "Longest in its step"]];
const LANGS = { hi: "Hindi", en: "English" };

function Chip({ on, onClick, children, count }) {
  return (
    <button
      className={`rounded-full px-3 py-1 text-sm ${on ? "bg-slate-800 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50"}`}
      onClick={onClick}
    >
      {children}
      {count != null && <span className={`ml-1.5 text-xs ${on ? "text-slate-300" : "text-slate-400"}`}>{count}</span>}
    </button>
  );
}

function sorted(items, how) {
  const t = (x) => (x ? new Date(x).getTime() : 0);
  const by = {
    newest: (a, b) => t(b.created_at) - t(a.created_at),
    oldest: (a, b) => t(a.created_at) - t(b.created_at),
    progress: (a, b) => (b.overall || 0) - (a.overall || 0),
    stuck: (a, b) => t(a.in_step_since) - t(b.in_step_since),
  }[how];
  return by ? [...items].sort(by) : items;
}

export default function Production() {
  const q = useApi("/production", { refetchInterval: 4000 });
  const action = useAction();
  const [filter, setFilter] = useUrlState("format");
  const [step, setStep] = useUrlState("step");
  const [state, setState] = useUrlState("state");
  const [lang, setLang] = useUrlState("lang");
  const [sort, setSort] = useUrlState("sort", "line");
  const [text, setText] = useUrlState("q");
  const [channel, setChannel] = useGlobalChannel();
  const anyFilter = filter || step || state || lang || text || sort !== "line";
  const clear = () => { setFilter(""); setStep(""); setState(""); setLang(""); setText(""); setSort("line"); };
  return (
    <Loading q={q}>
      {(d) => {
        const needle = text.trim().toLowerCase().replace(/^#/, "");
        // every filter except `skip`, so each chip's count shows what picking it would leave
        const match = (i, skip) =>
          (skip === "format" || !filter || i.format === filter) &&
          (!channel || i.channel === channel) &&
          (skip === "step" || !step || i.current === step) &&
          (skip === "state" || !state || (state === "live" ? i.live : !i.live)) &&
          (skip === "lang" || !lang || i.language === lang) &&
          (!needle || String(i.id) === needle || (i.title || "").toLowerCase().includes(needle));
        const items = sorted(d.items.filter((i) => match(i)), sort);
        const count = (skip, test) => d.items.filter((i) => match(i, skip) && test(i)).length;
        const langs = [...new Set(d.items.map((i) => i.language).filter(Boolean))];
        const working = d.items.filter((i) => i.live);
        const waiting = d.items.filter((i) => i.current === "approval");
        return (
          <div className="space-y-6">
            <header className="flex flex-wrap items-end justify-between gap-3">
              <div>
                <h1 className="flex items-center gap-2 text-2xl font-bold"><Factory className="h-6 w-6 text-indigo-500" /> Production line</h1>
                <p className="text-sm text-slate-500">
                  Every video in progress, live. Times are learned from how long each step actually takes on your Mac.
                </p>
              </div>
              <button className="btn-primary" disabled={action.isPending} onClick={() => action.mutate("/agents/post_maker/run")}>
                <Play className="h-4 w-4" /> Work on it now
              </button>
            </header>

            <section className="grid grid-cols-2 gap-4 lg:grid-cols-4">
              <Kpi label="In production" value={d.items.length - waiting.length} />
              <Kpi label="Working right now" value={working.length} tone={working.length ? "indigo" : undefined} />
              <Kpi label="Waiting for your approval" value={waiting.length} tone={waiting.length ? "amber" : undefined} />
              <Kpi
                label="Next autopilot cycle"
                value={d.next_cycle_at ? clock(d.next_cycle_at) : "—"}
                sub={d.next_cycle_at ? fromNow(d.next_cycle_at) : "autopilot paused?"}
              />
            </section>

            <div className="card space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <ChannelPicker value={channel} onChange={setChannel} />
                <div className="relative">
                  <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-slate-400" />
                  <input
                    className="input w-60 pl-8"
                    placeholder="Search title or #id"
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                  />
                </div>
                <select className="input w-auto" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort">
                  {SORTS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                </select>
                {anyFilter && (
                  <button className="inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800" onClick={clear}>
                    <X className="h-4 w-4" /> Clear filters
                  </button>
                )}
                <span className="ml-auto text-sm text-slate-500">{items.length} of {d.items.length} videos</span>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <span className="label w-14">Step</span>
                <Chip on={!step} onClick={() => setStep("")} count={count("step", () => true)}>All</Chip>
                {STEP_FILTERS.map(([v, l]) => (
                  <Chip key={v} on={step === v} onClick={() => setStep(step === v ? "" : v)} count={count("step", (i) => i.current === v)}>
                    {l}
                  </Chip>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <span className="label w-14">Format</span>
                {[["", "All"], ["short", "Shorts"], ["long", "Long videos"], ["community", "Community"]].map(([v, l]) => (
                  <Chip key={v} on={filter === v} onClick={() => setFilter(v)} count={count("format", (i) => !v || i.format === v)}>
                    {l}
                  </Chip>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <span className="label w-14">State</span>
                {STATE_FILTERS.map(([v, l]) => (
                  <Chip key={v} on={state === v} onClick={() => setState(v)} count={count("state", (i) => !v || (v === "live" ? i.live : !i.live))}>
                    {l}
                  </Chip>
                ))}
                {langs.length > 1 && (
                  <>
                    <span className="label ml-4">Language</span>
                    <Chip on={!lang} onClick={() => setLang("")}>All</Chip>
                    {langs.map((v) => (
                      <Chip key={v} on={lang === v} onClick={() => setLang(v)} count={count("lang", (i) => i.language === v)}>
                        {LANGS[v] || v}
                      </Chip>
                    ))}
                  </>
                )}
              </div>
            </div>

            {items.length === 0 && anyFilter ? (
              <Empty>No video matches these filters. <button className="underline" onClick={clear}>Clear filters</button></Empty>
            ) : items.length === 0 ? (
              <Empty>Nothing in production right now. Planning starts new videos on the next autopilot cycle (or run a cycle from the Control room).</Empty>
            ) : (
              <div className="space-y-3">{items.map((i) => <ProductionCard key={i.id} item={i} />)}</div>
            )}

            <section className="card">
              <div className="label mb-3 flex items-center gap-2"><Timer className="h-4 w-4" /> Typical time per step on your Mac</div>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="label text-left">
                      <th className="py-2 pr-4">Format</th>
                      {Object.keys(STEP_LABEL).map((k) => <th key={k} className="py-2 pr-4">{STEP_LABEL[k]}</th>)}
                      <th className="py-2">Total (excl. approval)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {Object.entries(d.durations).map(([fmt, steps]) => (
                      <tr key={fmt}>
                        <td className="py-2 pr-4 font-medium capitalize">{fmt}</td>
                        {Object.keys(STEP_LABEL).map((k) => <td key={k} className="py-2 pr-4 text-slate-600">{steps[k] != null ? duration(steps[k]) : "—"}</td>)}
                        <td className="py-2 font-medium">{duration(Object.values(steps).reduce((a, b) => a + b, 0))}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-2 text-xs text-slate-500">Medians of recent runs, including waits for the next autopilot cycle; defaults until there's history.</p>
            </section>
          </div>
        );
      }}
    </Loading>
  );
}

function Kpi({ label, value, sub, tone }) {
  const tones = { indigo: "border-indigo-200 bg-indigo-50", amber: "border-amber-300 bg-amber-50" };
  return (
    <div className={`card ${tones[tone] || ""}`}>
      <div className="label">{label}</div>
      <div className="mt-1 text-3xl font-bold">{value}</div>
      {sub && <div className="text-xs text-slate-500">{sub}</div>}
    </div>
  );
}
