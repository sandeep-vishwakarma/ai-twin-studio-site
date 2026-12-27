/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      fontFamily: { sans: ["Inter", "system-ui", "-apple-system", "sans-serif"] },
      boxShadow: {
        soft: "0 1px 2px rgba(15,23,42,.04), 0 4px 16px -4px rgba(15,23,42,.08)",
        lift: "0 2px 4px rgba(15,23,42,.06), 0 12px 32px -8px rgba(15,23,42,.18)",
      },
    },
  },
  plugins: [],
};
