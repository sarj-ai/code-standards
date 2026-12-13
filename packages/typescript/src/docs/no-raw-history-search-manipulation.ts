/** @fileoverview no-raw-history-search-manipulation — the documentation and executable examples of `@sarj/no-raw-history-search-manipulation`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RAW_HISTORY_SEARCH_MANIPULATION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Update the URL through TanStack Router, React Router or the Next.js pages router instead of calling history.pushState or history.replaceState.",
  rationale: "TanStack Router, React Router and the Next.js pages router do not observe native history writes, so window.history.pushState or replaceState leaves their location, search-param subscriptions and back/forward restoration stale. The Next.js App Router does sync native history calls into usePathname and useSearchParams, and modules without a router have nothing else to call.",
  remediation: "Navigate through the router: `useNavigate({ search: ... })` in TanStack Router, `useNavigate` or `useSearchParams` in React Router, or `useRouter().replace(...)` from `next/router`.",
  category: "architecture",
  limitations: [
    "Reports calls to global `history`, `window.history`, or `globalThis.history` `.pushState` / `.replaceState` that pass a non-empty third URL argument, in modules that import `next/router` or whose nearest `package.json` declares `@tanstack/react-router`, `react-router` or `react-router-dom`, outside tests and scripts.",
    "Allows two-argument metadata updates (`history.replaceState(state, '')`), calls on locally shadowed `history` objects, Next.js App Router modules, and packages without one of those routers.",
  ],
  examples: [
    {
      id: "app-router-native-history",
      title: "The Next.js App Router syncs native history updates",
      outcome: "no-match",
      files: [
        { path: "package.json", source: "{\"private\":true,\"dependencies\":{\"next\":\"16.0.0\"}}" },
        {
          path: "src/app/calls/call-table-wrapper.tsx",
          source: "'use client';\nimport { useSearchParams } from 'next/navigation';\n\nexport function useUpdateFilter() {\n  const searchParams = useSearchParams();\n  return (status: string) => {\n    const params = new URLSearchParams(searchParams.toString());\n    params.set('status', status);\n    window.history.replaceState(null, '', `?${params.toString()}`);\n  };\n}\n",
        },
      ],
      focusPath: "src/app/calls/call-table-wrapper.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "raw-history-replace",
      title: "Do not bypass TanStack Router with window.history.replaceState",
      outcome: "match",
      files: [
        { path: "package.json", source: "{\"private\":true,\"dependencies\":{\"@tanstack/react-router\":\"1.0.0\"}}" },
        {
          path: "src/routes/calls.tsx",
          source: "export function setFilter(status: string) {\n  const params = new URLSearchParams(window.location.search);\n  params.set('status', status);\n  window.history.replaceState(null, '', `?${params.toString()}`);\n}\n",
        },
      ],
      focusPath: "src/routes/calls.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
