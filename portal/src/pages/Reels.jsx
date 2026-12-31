import { Ban, ExternalLink, Rocket, Star } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Ago, Empty, Loading } from "../components/ui.jsx";
import { ChannelBadge, ChannelPicker } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";
import { useUrlState } from "../components/nav.jsx";

const n = (x) => Intl.NumberFormat("en", { notation: "compact" }).format(x || 0);

export default function Reels() {
  const [channel, setChannel] = useGlobalChannel();
  const [status, setStatus] = useUrlState("status");
  const params = new URLSearchParams(Object.entries({ channel, status }).filter(([, v]) => v)).toString();
  const reels = useApi(`/reels?${params}`, { refetchInterval: 60000 });
  const signals = useApi(`/signals?limit=40${channel ? `&channel=${channel}` : ""}`, { refetchInterval: 60000 });
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Trending reels</h1>
        <p className="text-sm text-slate-500">
          Shorts breaking out in each channel's niche right now — scored by views/hour × how far they beat their creator's size × engagement × whether
          they're still speeding up. Strong fits become original topics for that channel only. Set keywords and benchmark creators per channel on the
          Channels page.
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <ChannelPicker value={channel} onChange={setChannel} />
        <select className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option>
          <option value="new">New</option>
          <option value="used">Turned into a topic</option>
          <option value="ignored">Ignored</option>
        </select>
      </div>
      <Loading q={reels}>
        {(rows) => (rows.length ? <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">{rows.map((r) => <ReelCard key={r.id} r={r} />)}</div> : <Empty>No breakout reels yet — they appear after the next scan of each channel.</Empty>)}
      </Loading>
      <section className="card">
        <div className="label mb-2">News & Google Trends routed to {channel ? "this channel" : "your channels"}</div>
        <Loading q={signals}>
          {(rows) =>
            rows.length ? (
              <ul className="divide-y text-sm">
                {rows.map((s) => (
                  <li key={s.id} className="flex items-center gap-2 py-1.5">
                    {s.channel && s.channel !== "none" ? <ChannelBadge slug={s.channel} /> : <span className="text-xs text-slate-400">{s.channel === "none" ? "fits no channel" : "not routed yet"}</span>}
                    <span className="min-w-0 flex-1 truncate">{s.url ? <a className="hover:underline" href={s.url} target="_blank" rel="noreferrer">{s.title}</a> : s.title}</span>
                    {s.traffic > 0 && <span className="text-xs text-slate-500">{n(s.traffic)}+ searches</span>}
                    <span className="text-xs text-slate-400">{s.source.startsWith("gtrends") ? "Google Trends" : "RSS"}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>Nothing yet.</Empty>
            )
          }
        </Loading>
      </section>
    </div>
  );
}

export function ReelCard({ r }) {
  const action = useAction();
  const act = (a) => action.mutate(`/reels/${r.id}/${a}`);
  return (
    <div className="card space-y-2">
      <div className="flex items-center justify-between gap-2">
        <ChannelBadge slug={r.channel} />
        <span className={`rounded-full px-2 py-0.5 text-xs ${r.status === "used" ? "bg-emerald-100 text-emerald-800" : r.status === "ignored" ? "bg-slate-100 text-slate-500" : "bg-indigo-100 text-indigo-800"}`}>{r.status === "used" ? "topic made" : r.status}</span>
      </div>
      <a href={r.url} target="_blank" rel="noreferrer" className="flex items-start gap-1 font-medium hover:underline">
        {r.title} <ExternalLink className="mt-1 h-3 w-3 shrink-0" />
      </a>
      <div className="text-xs text-slate-500">
        {r.source_channel} · {n(r.subscribers)} subs · published <Ago value={r.published_at} />
      </div>
      <div className="grid grid-cols-4 gap-1 text-center text-xs">
        <Metric label="views" value={n(r.views)} />
        <Metric label="per hour" value={n(r.views_per_hour)} />
        <Metric label="× its size" value={r.outlier >= 1 ? `${Math.round(r.outlier)}×` : r.outlier.toFixed(2)} hot={r.outlier >= 20} />
        <Metric label="speed" value={`${r.acceleration.toFixed(1)}×`} hot={r.acceleration > 1.2} />
      </div>
      {r.hook_style && (
        <p className="text-sm">
          <b>Why it works:</b> {r.hook_style.replaceAll("_", " ")} hook · {r.format.replaceAll("_", " ")}
          {r.angle && <><br /><b>Our angle:</b> {r.angle}</>}
        </p>
      )}
      <div className="flex flex-wrap gap-2 pt-1">
        <button className="btn-primary" onClick={() => act("make")}><Rocket className="h-4 w-4" /> Make ours next</button>
        <button className="btn-ghost" onClick={() => act("benchmark")} title="Watch this creator's new uploads for this channel"><Star className="h-4 w-4" /> Benchmark creator</button>
        {r.status !== "ignored" && <button className="btn-ghost text-slate-500" onClick={() => act("ignore")}><Ban className="h-4 w-4" /> Ignore</button>}
      </div>
    </div>
  );
}

function Metric({ label, value, hot }) {
  return (
    <div className={`rounded p-1 ${hot ? "bg-amber-50 text-amber-900" : "bg-slate-50"}`}>
      <div className="font-semibold">{value}</div>
      <div className="text-[10px] text-slate-500">{label}</div>
    </div>
  );
}
