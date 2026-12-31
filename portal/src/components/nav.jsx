import { useCallback, useEffect, useLayoutEffect } from "react";
import { Link, useLocation, useNavigate, useNavigationType } from "react-router-dom";

// A page's filters / tabs live in the URL (?step=voicing), so the browser's Back button returns to a
// page exactly as it was left, and a filtered view can be bookmarked or shared. Filters replace the
// current history entry (typing in a search box doesn't add 20 Back steps); tabs add one (`push`),
// so Back steps back through the tabs.
export function useUrlState(key, initial = "", { push = false } = {}) {
  const loc = useLocation();
  const navigate = useNavigate();
  const value = new URLSearchParams(loc.search).get(key) ?? initial;
  const set = useCallback(
    (next) => {
      // read the live URL, not this render's: several filters may change in one click ("Clear filters")
      const params = new URLSearchParams(window.location.search);
      const v = typeof next === "function" ? next(params.get(key) ?? initial) : next;
      if (v === initial || v === "" || v == null) params.delete(key);
      else params.set(key, String(v));
      const search = params.toString();
      if (`?${search}` === window.location.search || (!search && !window.location.search)) return;
      navigate({ pathname: window.location.pathname, search: search ? `?${search}` : "" }, { replace: !push });
    },
    [key, initial, push, navigate],
  );
  return [value, set];
}

// Back returns to where you were on the previous page; a new page starts at the top.
export function ScrollMemory() {
  const loc = useLocation();
  const type = useNavigationType();
  useEffect(() => {
    if ("scrollRestoration" in window.history) window.history.scrollRestoration = "manual";
  }, []);
  // a layout effect: its cleanup runs before the next page is laid out, so the shorter new page's
  // clamped scroll position is never saved as the old page's
  useLayoutEffect(() => {
    const id = `scroll:${loc.key}`;
    const save = () => sessionStorage.setItem(id, String(window.scrollY));
    window.addEventListener("scroll", save, { passive: true });
    return () => window.removeEventListener("scroll", save);
  }, [loc.key]);
  useEffect(() => {
    if (type !== "POP") {
      window.scrollTo(0, 0);
      return undefined;
    }
    const y = Number(sessionStorage.getItem(`scroll:${loc.key}`)) || 0;
    let tries = 0; // the page's data arrives after it renders: keep trying until it's tall enough
    const t = setInterval(() => {
      window.scrollTo(0, y);
      if (Math.abs(window.scrollY - y) < 2 || ++tries > 60) clearInterval(t);
    }, 50);
    return () => clearInterval(t);
  }, [loc.key, type]);
  return null;
}

// "← All content": goes back in history when you came from inside the portal (so you land on the
// page — and filters, and scroll position — you came from), else to `to`.
export function BackLink({ to, children, className }) {
  const navigate = useNavigate();
  return (
    <Link
      to={to}
      className={className}
      onClick={(e) => {
        if ((window.history.state?.idx ?? 0) > 0) {
          e.preventDefault();
          navigate(-1);
        }
      }}
    >
      {children}
    </Link>
  );
}
