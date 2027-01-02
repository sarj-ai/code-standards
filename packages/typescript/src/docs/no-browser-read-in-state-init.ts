/** @fileoverview no-browser-read-in-state-init — the documentation and executable examples of `@sarj/no-browser-read-in-state-init`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BROWSER_READ_IN_STATE_INIT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Disallow reading browser-only APIs synchronously inside `useState` or `useReducer` initializers in `\"use client\"` modules.",
  rationale:
    "A `\"use client\"` component still renders on the server during SSR and hydrates against that server markup on the client. Reading browser-only globals such as `window`, `document`, `localStorage`, `sessionStorage`, `location`, `matchMedia`, or `navigator` inside `useState` or `useReducer` either throws during SSR or produces a different initial value on the client than on the server, causing a React hydration mismatch. Guarding the read with `typeof window !== \"undefined\"` or `try`/`catch` prevents the crash but still mismatches hydration, and gating it on a `useSyncExternalStore` client flag inside `useState` freezes the state to the server fallback.",
  remediation:
    "Subscribe to browser state with `useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot)` so SSR and hydration receive the same server snapshot before updating to the client value, or initialize `useState` / `useReducer` with a deterministic default and sync the browser value inside `useEffect`.",
  category: "correctness",
  limitations: [
    "Only inspects modules with a leading `\"use client\"` directive so client-only SPAs without SSR stay silent. Non-directive hooks imported by a client boundary are not followed across files.",
    "Follows direct expressions, lazy initializer functions, default parameter initializers, conditional or logical helper references, hoisted local variables (including destructured bindings and `useMemo` factories), and same-file helper functions or object methods (including hoisted declarations and multi-hop chains) with cycle protection. Imported helpers from other modules are not inspected.",
    "Does not recurse into nested functions or callbacks stored in state (such as `useState(() => () => localStorage.getItem(\"k\"))`), returned methods inside helper objects, or callbacks passed to non-array `.map`/`.filter`/`.find` methods.",
    "Only checks genuine browser-only globals (`window`, `document`, `navigator`, `localStorage`, `sessionStorage`, `location`, `history`, `screen`, `matchMedia`, `getComputedStyle`, `innerWidth`, `innerHeight`, `outerWidth`, `outerHeight`, `devicePixelRatio`, `visualViewport`, `scrollX`, `scrollY`, `pageXOffset`, `pageYOffset`, `indexedDB`, `caches`, `cookieStore`, `speechSynthesis`, `ResizeObserver`, `IntersectionObserver`, `MutationObserver`, `AudioContext`) when unshadowed, plus member, `in`-operator, and destructured lookups on unshadowed `globalThis` or `self` (and local aliases to them). Isomorphic APIs such as `globalThis.URL`, `globalThis.crypto`, `globalThis.structuredClone`, and `performance` stay silent.",
    "Stays silent inside an unexported local component whose every JSX render site in the same file is gated behind a post-hydration client-only state or mount guard (`useSyncExternalStore` with a statically falsy server snapshot, `useState` initialized to a statically falsy value (`false`, `null`, `undefined`, `0`, `\"\"`, or omitted) whose setter never runs synchronously during render, or a local hook wrapper around either). Cross-file mount guards and components loaded via cross-file `next/dynamic(..., { ssr: false })` are outside the single-file boundary.",
    "Tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "local-storage-in-state-init",
      scenarioId: "theme-init",
      title: "Reading localStorage inside useState causes a hydration mismatch",
      outcome: "match",
      files: [
        {
          path: "src/theme-picker.tsx",
          source: "\"use client\";\n\nimport { useState } from \"react\";\n\nexport function ThemePicker() {\n  const [theme] = useState(() =>\n    typeof window !== \"undefined\" ? (localStorage.getItem(\"theme\") ?? \"light\") : \"light\",\n  );\n  return <span>{theme}</span>;\n}",
        },
      ],
      focusPath: "src/theme-picker.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "deterministic-default-synced-in-effect",
      scenarioId: "theme-init",
      title: "Starting with a deterministic default and syncing in useEffect",
      outcome: "no-match",
      files: [
        {
          path: "src/theme-picker.tsx",
          source: "\"use client\";\n\nimport { useEffect, useState } from \"react\";\n\nexport function ThemePicker() {\n  const [theme, setTheme] = useState(\"light\");\n  useEffect(() => {\n    const saved = localStorage.getItem(\"theme\");\n    if (saved) setTheme(saved);\n  }, []);\n  return <span>{theme}</span>;\n}",
        },
      ],
      focusPath: "src/theme-picker.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
