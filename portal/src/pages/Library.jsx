import { useState } from "react";
import { ArrowUp, Ban, Plus, Undo2 } from "lucide-react";
import { useAction, useApi } from "../api.js";
import { Ago, Empty, Format, Loading, Status } from "../components/ui.jsx";
import { ChannelBadge, ChannelPicker, useChannels } from "../components/channels.jsx";
import { useGlobalChannel } from "../components/shell.jsx";
import { useUrlState } from "../components/nav.jsx";

export default function Library() {
  const [status, setStatus] = useUrlState("status", "idea");
  const [channel, setChannel] = useGlobalChannel();
  const [text, setText] = useUrlState("q");
  const params = new URLSearchParams(Object.entries({ status, channel, q: text }).filter(([, v]) => v)).toString();
  const q = useApi(`/topics?${params}`);
  const action = useAction();
  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">Topic library</h1>
        <p className="text-sm text-slate-500">Original ideas built from trends. Each channel has its own ideas; Planning picks the highest-scoring unused idea of each format, channel by channel in your priority order.</p>
      </div>
      <AddTopic />
      <div className="flex flex-wrap gap-2">
        <input className="input w-64" placeholder="Search" value={text} onChange={(e) => setText(e.target.value)} />
        <select className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option>
          <option value="idea">Unused ideas</option>
          <option value="planned">Used</option>
          <option value="skipped">Skipped</option>
        </select>
        <ChannelPicker value={channel} onChange={setChannel} />
      </div>
      <Loading q={q}>
        {(topics) =>
          topics.length === 0 ? (
            <Empty>No topics here — the Identification agent fills the library from YouTube trends, or add your own above.</Empty>
          ) : (
            <div className="grid gap-3 md:grid-cols-2">
              {topics.map((t) => (
                <div key={t.id} className="card flex flex-col">
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2"><Format value={t.format} /> <ChannelBadge slug={t.channel} /> <Status value={t.status} /></div>
                    <span className="text-sm font-semibold" title="trend strength × niche fit">score {t.score.toFixed(2)}</span>
                  </div>
                  <div className="font-medium">{t.title}</div>
                  {t.angle && <p className="text-sm text-slate-600">{t.angle}</p>}
                  {t.why_trending && <p className="mt-1 text-xs text-slate-500">📈 {t.why_trending}</p>}
                  <div className="mt-3 flex items-center justify-between gap-2">
                    <span className="text-xs text-slate-400">added <Ago value={t.created_at} /> · {t.sources.length} source video(s)</span>
                    <div className="flex gap-1">
                      {t.status === "idea" && (
                        <>
                          <button className="btn-ghost px-2 py-1 text-xs" title="Make this the next one planned" onClick={() => action.mutate(`/topics/${t.id}/boost`)}><ArrowUp className="h-3 w-3" /> Next</button>
                          <button className="btn-ghost px-2 py-1 text-xs" onClick={() => action.mutate(`/topics/${t.id}/skip`)}><Ban className="h-3 w-3" /> Skip</button>
                        </>
                      )}
                      {t.status === "skipped" && (
                        <button className="btn-ghost px-2 py-1 text-xs" onClick={() => action.mutate(`/topics/${t.id}/restore`)}><Undo2 className="h-3 w-3" /> Restore</button>
                      )}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )
        }
      </Loading>
    </div>
  );
}

function AddTopic() {
  const channels = useChannels();
  const [form, setForm] = useState({ title: "", angle: "", format: "short", channel: "" });
  const action = useAction();
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));
  const submit = (e) => {
    e.preventDefault();
    action.mutate({ path: "/topics", body: { ...form, channel: form.channel || channels[0]?.slug } }, { onSuccess: () => setForm((f) => ({ ...f, title: "", angle: "" })) });
  };
  return (
    <form onSubmit={submit} className="card grid gap-2 md:grid-cols-[2fr_2fr_auto_auto_auto]">
      <input className="input" placeholder="Your own topic, e.g. “3 Gmail features most people never use”" value={form.title} onChange={set("title")} required minLength={5} />
      <input className="input" placeholder="Angle (optional): the takeaway for viewers" value={form.angle} onChange={set("angle")} />
      <select className="input" value={form.format} onChange={set("format")}>
        <option value="short">Short</option>
        <option value="long">Long</option>
        <option value="community">Community</option>
      </select>
      <ChannelPicker value={form.channel || channels[0]?.slug || ""} onChange={(v) => setForm((f) => ({ ...f, channel: v }))} all="" />
      <button className="btn-primary justify-center" disabled={action.isPending}><Plus className="h-4 w-4" /> Add as next</button>
    </form>
  );
}
