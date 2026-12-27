import { useEffect, useState } from "react";
import { CheckCircle2, Info, XCircle } from "lucide-react";

// Tiny global toast store: toast("Saved", "success") from anywhere; <Toaster /> renders them.
let listeners = [];
let nextId = 1;

export function toast(message, kind = "info") {
  const item = { id: nextId++, message, kind };
  listeners.forEach((l) => l(item));
}

const ICON = { success: CheckCircle2, error: XCircle, info: Info };
const STYLE = {
  success: "border-emerald-200 bg-emerald-50 text-emerald-900",
  error: "border-rose-200 bg-rose-50 text-rose-900",
  info: "border-slate-200 bg-white text-slate-800",
};

export function Toaster() {
  const [items, setItems] = useState([]);
  useEffect(() => {
    const add = (item) => {
      setItems((xs) => [...xs, item]);
      setTimeout(() => setItems((xs) => xs.filter((x) => x.id !== item.id)), item.kind === "error" ? 8000 : 4000);
    };
    listeners.push(add);
    return () => (listeners = listeners.filter((l) => l !== add));
  }, []);
  return (
    <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-80 flex-col gap-2">
      {items.map((t) => {
        const Icon = ICON[t.kind];
        return (
          <div key={t.id} className={`pointer-events-auto flex items-start gap-2 rounded-lg border p-3 text-sm shadow-lg ${STYLE[t.kind]}`}>
            <Icon className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{t.message}</span>
          </div>
        );
      })}
    </div>
  );
}
