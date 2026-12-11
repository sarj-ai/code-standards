/** @fileoverview no-use-client-in-page-or-layout — the documentation and executable examples of `@sarj/no-use-client-in-page-or-layout`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_USE_CLIENT_IN_PAGE_OR_LAYOUT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not mark Next.js App Router page or layout files with use client.",
  rationale: "Placing 'use client' on a Next.js App Router page or layout forces the entire route shell and its imports into the browser bundle, prevents server-side data loading and metadata exports, and introduces client waterfalls.",
  remediation: "Keep page.tsx and layout.tsx as Server Components that load server data and render a focused child Client Component for interactive state.",
  category: "architecture",
  limitations: [
    "Applies only to Next.js App Router entrypoints matching app/**/page.{ts,tsx,js,jsx} and app/**/layout.{ts,tsx,js,jsx} outside tests and generated files.",
    "Does not flag error.tsx, global-error.tsx, loading.tsx, or leaf client components.",
  ],
  examples: [
    {
      id: "server-page-shell",
      title: "Keep page.tsx as a Server Component",
      outcome: "no-match",
      files: [
        {
          path: "src/app/calls/page.tsx",
          source: "import { CallsClient } from './calls-client';\n\nexport default async function CallsPage() {\n  const calls = await loadCalls();\n  return <CallsClient initialCalls={calls} />;\n}\n",
        },
      ],
      focusPath: "src/app/calls/page.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "use-client-in-page",
      title: "Do not put use client in page.tsx",
      outcome: "match",
      files: [
        {
          path: "src/app/calls/page.tsx",
          source: "'use client';\n\nimport { useState } from 'react';\n\nexport default function CallsPage() {\n  const [open, setOpen] = useState(false);\n  return <button type=\"button\" onClick={() => setOpen(!open)}>Toggle</button>;\n}\n",
        },
      ],
      focusPath: "src/app/calls/page.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
