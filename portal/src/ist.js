// The studio runs on Indian Standard Time. Every date and time the portal shows is IST — whichever
// device or timezone the portal is opened from — unless a call asks for another zone explicitly.
export const IST = "Asia/Kolkata";

for (const fn of ["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]) {
  const original = Date.prototype[fn];
  Date.prototype[fn] = function (locales, options) {
    return original.call(this, locales, { timeZone: IST, ...(options || {}) });
  };
}

// The hour of the day in IST (0–23).
export const istHour = (d = new Date()) =>
  Number(new Intl.DateTimeFormat("en-GB", { timeZone: IST, hour: "2-digit", hour12: false }).format(d)) % 24;
