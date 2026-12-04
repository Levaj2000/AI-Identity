/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./src/app/**/*.{js,ts,jsx,tsx}",
    "./src/components/**/*.{js,ts,jsx,tsx}",
    "./src/pages-vite/**/*.{js,ts,jsx,tsx}",
    "./src/framer/**/*.{js,jsx}",
  ],
  theme: {
    extend: {
      /*
        Console tokens. Values live in globals.css as `--color-*` variables so the same
        colour can be used as a utility (`text-ink`) and inside an arbitrary value
        (`shadow-[inset_0_-1px_0_var(--color-ink)]`). Tailwind still supports the JS config
        in this project's version, so the mapping is explicit rather than duplicated hexes.
      */
      colors: {
        canvas: "var(--color-canvas)",
        ink: "var(--color-ink)",
        "ink-deep": "var(--color-ink-deep)",
        "ink-body": "var(--color-ink-body)",
        "ink-secondary": "var(--color-ink-secondary)",
        "ink-tertiary": "var(--color-ink-tertiary)",
        hairline: "var(--color-hairline)",
        "hairline-soft": "var(--color-hairline-soft)",
        connector: "var(--color-connector)",
        "plan-line": "var(--color-plan-line)",
        well: "var(--color-well)",
        "plan-well": "var(--color-plan-well)",
        "ghost-line": "var(--color-ghost-line)",
        steel: "var(--color-steel)",
        aqua: "var(--color-aqua)",
        "aqua-ink": "var(--color-aqua-ink)",
        "aqua-deep": "var(--color-aqua-deep)",
        grape: "var(--color-grape)",
      },
      /*
        Console families are namespaced on purpose. Overriding `sans` or `mono` would
        rewrite Tailwind's preflight `html { font-family }` and every `font-mono` on the
        marketing site to a variable that only exists inside /console, and an undefined
        var() voids the whole declaration, fallbacks included.
      */
      fontFamily: {
        "console-display": ["var(--font-big-shoulders)", '"Arial Narrow"', "Impact", "sans-serif"],
        console: ["var(--font-barlow)", "Helvetica", "Arial", "sans-serif"],
        "console-mono": ["var(--font-source-code)", "ui-monospace", "SFMono-Regular", "monospace"],
      },
      fontSize: {
        display: ["4.5rem", { lineHeight: "0.92", letterSpacing: "0.005em" }],
        heading: ["2.5rem", { lineHeight: "0.96", letterSpacing: "0.005em" }],
        figure: ["2.625rem", { lineHeight: "1" }],
        subfigure: ["1.625rem", { lineHeight: "1.15" }],
        body: ["0.9375rem", { lineHeight: "1.5" }],
        "body-sm": ["0.875rem", { lineHeight: "1.55" }],
        meta: ["0.84375rem", { lineHeight: "1.45" }],
        label: ["0.8125rem", { lineHeight: "1.4", letterSpacing: "0.06em" }],
        button: ["0.875rem", { lineHeight: "1.2" }],
      },
      borderRadius: {
        control: "2px",
        sheet: "3px",
      },
    },
  },
  plugins: [],
};
