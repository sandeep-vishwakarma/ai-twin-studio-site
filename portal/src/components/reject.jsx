import { useState } from "react";
import { X } from "lucide-react";
import { useAction } from "../api.js";

export const REASONS = {
  boring: "Boring / weak hook",
  inaccurate: "Inaccurate or vague",
  off_topic: "Off-topic",
  bad_visuals: "Visuals don't match",
  bad_voice: "Voice / pronunciation",
  too_long: "Too long / slow",
  other: "Other",
};

/** Reject with a reason — every reason teaches the next videos (learning loop). */
export function RejectButton({ id, small = false }) {
  const [open, setOpen] = useState(false);
  const action = useAction();
  const cls = small ? "btn-danger px-2 py-1 text-xs" : "btn-danger";
  return (
    <div className="relative">
      <button className={cls} onClick={() => setOpen((o) => !o)}><X className={small ? "h-3 w-3" : "h-4 w-4"} /> Reject</button>
      {open && (
        <div className="absolute right-0 z-20 mt-1 w-56 rounded-lg border border-slate-200 bg-white p-1 shadow-lg">
          <div className="px-2 py-1 text-xs text-slate-500">Why? (the tool learns from this)</div>
          {Object.entries(REASONS).map(([code, label]) => (
            <button key={code} className="block w-full rounded px-2 py-1.5 text-left text-sm hover:bg-rose-50"
              onClick={() => { setOpen(false); action.mutate(`/content/${id}/reject?reason=${code}`); }}>
              {label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** For an item already rejected without a reason. */
export function ReasonChips({ id }) {
  const action = useAction();
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs">
      <span className="text-slate-500">Why was it rejected?</span>
      {Object.entries(REASONS).map(([code, label]) => (
        <button key={code} className="rounded-full border border-slate-300 px-2 py-0.5 hover:bg-slate-50" onClick={() => action.mutate(`/content/${id}/reason?reason=${code}`)}>
          {label}
        </button>
      ))}
    </div>
  );
}
