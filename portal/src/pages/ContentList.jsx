import { Link, useSearchParams } from "react-router-dom";
import { ExternalLink, LayoutGrid, List } from "lucide-react";
import { fileUrl, useApi } from "../api.js";
import { Ago, ContentLink, Empty, Format, Loading, STATUSES, Status } from "../components/ui.jsx";
import { ChannelBadge, ChannelPicker, useChannels } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";

export default function ContentList() {
  const [params, setParams] = useSearchParams();
  const [global, setGlobal] = useGlobalChannel();
  const get = (k) => params.get(k) || (k === "channel" ? global : "");
  const view = get("view") || "grid";
  const query = new URLSearchParams(
    Object.entries({ status: get("status"), format: get("format"), channel: get("channel"), q: get("q") }).filter(([, v]) => v),
  ).toString();
  const q = useApi(`/content?limit=200&${query}`);

  const set = (key, value) => {
    const next = new URLSearchParams(params);
    value ? next.set(key, value) : next.delete(key);
    setParams(next, { replace: true });
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-bold">Posts &amp; videos</h1>
        <div className="flex rounded-lg border border-slate-300 bg-white p-0.5">
          {[["grid", LayoutGrid], ["table", List]].map(([v, Icon]) => (
            <button key={v} className={`rounded-md p-1.5 ${view === v ? "bg-slate-800 text-white" : "text-slate-600"}`} onClick={() => set("view", v === "grid" ? "" : v)} title={v}>
              <Icon className="h-4 w-4" />
            </button>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <input className="input w-64" placeholder="Search title or #id" value={get("q")} onChange={(e) => set("q", e.target.value)} />
        <select className="input" value={get("format")} onChange={(e) => set("format", e.target.value)}>
          <option value="">All formats</option>
          <option value="short">Shorts</option>
          <option value="long">Long videos</option>
          <option value="community">Community posts</option>
        </select>
        <ChannelPicker value={get("channel")} onChange={(v) => { setGlobal(v); set("channel", v); }} />
        <select className="input" value={get("status")} onChange={(e) => set("status", e.target.value)}>
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
        </select>
      </div>
      <Loading q={q}>
        {(d) =>
          d.items.length === 0 ? (
            <Empty>No content matches.</Empty>
          ) : view === "grid" ? (
            <Grid items={d.items} />
          ) : (
            <Table items={d.items} total={d.total} />
          )
        }
      </Loading>
    </div>
  );
}

function Grid({ items }) {
  return (
    <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
      {items.map((v) => (
        <Link key={v.id} to={`/content/${v.id}`} className="group overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm transition hover:shadow-md">
          <div className="relative aspect-[4/5] w-full overflow-hidden bg-slate-100">
            {v.thumbnail ? (
              <img src={fileUrl(v.thumbnail)} alt="" className="h-full w-full object-cover transition group-hover:scale-[1.02]" />
            ) : (
              <div className="flex h-full items-center justify-center p-3 text-center text-xs text-slate-400">{v.format === "community" ? "📝 text post" : "not rendered yet"}</div>
            )}
            <div className="absolute left-2 top-2"><Status value={v.status} /></div>
            {v.duration_s ? <div className="absolute bottom-2 right-2 rounded bg-black/70 px-1.5 text-xs text-white">{Math.round(v.duration_s)}s</div> : null}
          </div>
          <div className="space-y-1 p-3">
            <div className="flex items-center gap-1.5"><Format value={v.format} /> <ChannelBadge slug={v.channel} /> <span className="text-xs text-slate-400">#{v.id}</span></div>
            <div className="line-clamp-2 text-sm font-medium group-hover:text-indigo-600">{v.title}</div>
            <div className="text-xs text-slate-500"><Ago value={v.updated_at} /></div>
          </div>
        </Link>
      ))}
    </div>
  );
}

function Table({ items, total }) {
  return (
    <div className="card overflow-x-auto p-0">
      <table className="w-full text-sm">
        <thead className="border-b border-slate-200 bg-slate-50 text-left">
          <tr className="label">
            <th className="p-3"></th>
            <th className="p-3">Content</th>
            <th className="p-3">Format</th>
            <th className="p-3">Status</th>
            <th className="p-3">Length</th>
            <th className="p-3">Updated</th>
            <th className="p-3">YouTube</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {items.map((v) => (
            <tr key={v.id} className="hover:bg-slate-50">
              <td className="w-20 p-2">
                {v.thumbnail ? <img src={fileUrl(v.thumbnail)} alt="" className="h-12 w-9 rounded object-cover" /> : <div className="h-12 w-9 rounded bg-slate-100" />}
              </td>
              <td className="max-w-md p-3">
                <ContentLink item={v} />
                {v.error && <div className="truncate text-xs text-rose-600" title={v.error}>{v.error}</div>}
              </td>
              <td className="p-3"><Format value={v.format} /> <ChannelBadge slug={v.channel} /></td>
              <td className="p-3"><Status value={v.status} /></td>
              <td className="p-3 text-slate-600">{v.duration_s ? `${Math.round(v.duration_s)} s` : "—"}</td>
              <td className="p-3 text-slate-600"><Ago value={v.updated_at} /></td>
              <td className="p-3">
                {v.youtube_url ? (
                  <a href={v.youtube_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-600 hover:underline">open <ExternalLink className="h-3 w-3" /></a>
                ) : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="border-t border-slate-100 p-3 text-xs text-slate-500">{total} item(s)</div>
    </div>
  );
}
