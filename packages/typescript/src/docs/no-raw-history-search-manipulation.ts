/** @fileoverview no-raw-history-search-manipulation — the documentation and executable examples of `@sarj/no-raw-history-search-manipulation`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RAW_HISTORY_SEARCH_MANIPULATION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Update URL query state through the framework router instead of calling history.pushState or history.replaceState.",
  rationale: "Mutating the browser URL via window.history.pushState or replaceState bypasses Next.js and TanStack Router state synchronization, breaking search-param subscriptions, back/forward restoration, and RSC navigation.",
  remediation: "Use Next.js `useRouter().replace(...)` / `useSearchParams()` or TanStack Router `useNavigate({ search: ... })`.",
  category: "architecture",
  limitations: [
    "Reports calls to global `history`, `window.history`, or `globalThis.history` `.pushState` / `.replaceState` that pass a non-empty third URL argument outside tests and scripts.",
    "Allows two-argument metadata updates (`history.replaceState(state, '')`) and calls on locally shadowed `history` objects.",
  ],
  examples: [
    {
      id: "router-replace-search",
      title: "Update query parameters through the framework router",
      outcome: "no-match",
      files: [
        {
          path: "src/app/calls/call-table-wrapper.tsx",
          source: "'use client';\nimport { usePathname, useRouter, useSearchParams } from 'next/navigation';\n\nexport function useUpdateFilter() {\n  const router = useRouter();\n  const pathname = usePathname();\n  const searchParams = useSearchParams();\n  return (status: string) => {\n    const next = new URLSearchParams(searchParams.toString());\n    next.set('status', status);\n    router.replace(`${pathname}?${next.toString()}`, { scroll: false });\n  };\n}\n",
        },
      ],
      focusPath: "src/app/calls/call-table-wrapper.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "raw-history-replace",
      title: "Do not bypass the router with window.history.replaceState",
      outcome: "match",
      files: [
        {
          path: "src/app/calls/call-table-wrapper.tsx",
          source: "'use client';\nexport function updateFilter(status: string) {\n  const params = new URLSearchParams(window.location.search);\n  params.set('status', status);\n  window.history.replaceState(null, '', `?${params.toString()}`);\n}\n",
        },
      ],
      focusPath: "src/app/calls/call-table-wrapper.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
