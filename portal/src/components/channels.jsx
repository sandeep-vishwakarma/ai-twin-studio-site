import { useApi } from "../api.js";

// Channels change rarely; one cached request serves every badge and picker on the page.
export function useChannels() {
  const q = useApi("/channels", { staleTime: 60_000 });
  return q.data?.channels || [];
}

export function useChannel(slug) {
  return useChannels().find((c) => c.slug === slug);
}

// Which channel an item belongs to: its name with the channel's accent colour.
export function ChannelBadge({ slug }) {
  const ch = useChannel(slug);
  if (!slug) return null;
  return (
    <span className="inline-flex max-w-[11rem] items-center gap-1 truncate rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-700" title={ch ? `${ch.name} · ${ch.language_name}` : slug}>
      <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: ch?.accent_color || "#94a3b8" }} />
      <span className="truncate">{ch?.name || slug}</span>
    </span>
  );
}

export function ChannelPicker({ value, onChange, all = "All channels" }) {
  const channels = useChannels();
  return (
    <select className="input" value={value} onChange={(e) => onChange(e.target.value)}>
      {all && <option value="">{all}</option>}
      {channels.map((c) => (
        <option key={c.slug} value={c.slug}>
          {c.name}
          {c.enabled ? "" : " (off)"}
        </option>
      ))}
    </select>
  );
}

// Logo if uploaded, else initials on the channel's colour.
export function ChannelAvatar({ ch, size = 32, ring = false }) {
  if (!ch) return null;
  const style = { width: size, height: size, fontSize: Math.round(size * 0.38) };
  const initials = ch.name.split(/\s+/).map((w) => w[0]).join("").slice(0, 2).toUpperCase();
  const cls = `inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full font-semibold text-white ${ring ? "ring-2 ring-white" : ""}`;
  return ch.logo || ch.logo_path ? (
    <img src={`/api/channels/${ch.slug}/image/logo?v=${encodeURIComponent(ch.logo_path || "1")}`} alt="" className={`${cls} object-cover`} style={style} />
  ) : (
    <span className={cls} style={{ ...style, background: ch.accent_color || "#64748b" }}>{initials}</span>
  );
}

// green = making & publishing, amber = waiting for sign-in / voice, rose = paused, slate = off
export function channelState(ch) {
  if (!ch.enabled) return { tone: "bg-slate-400", label: "off" };
  if (ch.paused_reason) return { tone: "bg-rose-500", label: "paused" };
  if (ch.signed_in === false) return { tone: "bg-amber-500", label: "needs sign-in" };
  if (ch.voice_mode === "own" && ch.voice_ready === false) return { tone: "bg-amber-500", label: "no voice sample" };
  return { tone: "bg-emerald-500", label: "live" };
}

export function StateDot({ ch, pulse = true }) {
  const s = channelState(ch);
  return <span title={s.label} className={`inline-block h-2 w-2 shrink-0 rounded-full ${s.tone} ${pulse && s.label === "live" ? "animate-pulse-dot" : ""}`} />;
}
