import { useSearchParams } from "react-router-dom";
import { ExternalLink } from "lucide-react";
import { fileUrl, useApi } from "../api.js";
import { Ago, ContentLink, Empty, Format, Loading, STATUSES, Status } from "../components/ui.jsx";

export default function ContentList() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") || "";
  const format = params.get("format") || "";
  const qText = params.get("q") || "";
  const query = new URLSearchParams(Object.entries({ status, format, q: qText }).filter(([, v]) => v)).toString();
  const q = useApi(`/content?limit=200&${query}`);

  const set = (key, value) => {
    const next = new URLSearchParams(params);
    value ? next.set(key, value) : next.delete(key);
    setParams(next, { replace: true });
  };

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-bold">Posts &amp; videos</h1>
      <div className="flex flex-wrap gap-2">
        <input className="input w-64" placeholder="Search title or #id" value={qText} onChange={(e) => set("q", e.target.value)} />
        <select className="input" value={format} onChange={(e) => set("format", e.target.value)}>
          <option value="">All formats</option>
          <option value="short">Shorts</option>
          <option value="long">Long videos</option>
          <option value="community">Community posts</option>
        </select>
        <select className="input" value={status} onChange={(e) => set("status", e.target.value)}>
          <option value="">All statuses</option>
          {STATUSES.map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
        </select>
      </div>
      <Loading q={q}>
        {(d) =>
          d.items.length === 0 ? (
            <Empty>No content matches.</Empty>
          ) : (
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
                  {d.items.map((v) => (
                    <tr key={v.id} className="hover:bg-slate-50">
                      <td className="w-20 p-2">
                        {v.thumbnail ? <img src={fileUrl(v.thumbnail)} alt="" className="h-10 w-16 rounded object-cover" /> : <div className="h-10 w-16 rounded bg-slate-100" />}
                      </td>
                      <td className="max-w-md p-3">
                        <ContentLink item={v} />
                        {v.error && <div className="truncate text-xs text-rose-600" title={v.error}>{v.error}</div>}
                      </td>
                      <td className="p-3"><Format value={v.format} /></td>
                      <td className="p-3"><Status value={v.status} /></td>
                      <td className="p-3 text-slate-600">{v.duration_s ? `${Math.round(v.duration_s)} s` : "—"}</td>
                      <td className="p-3 text-slate-600"><Ago value={v.updated_at} /></td>
                      <td className="p-3">
                        {v.youtube_url ? (
                          <a href={v.youtube_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-600 hover:underline">
                            open <ExternalLink className="h-3 w-3" />
                          </a>
                        ) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div className="border-t border-slate-100 p-3 text-xs text-slate-500">{d.total} item(s)</div>
            </div>
          )
        }
      </Loading>
    </div>
  );
}
