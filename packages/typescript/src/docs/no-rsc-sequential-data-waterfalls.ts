/** @fileoverview no-rsc-sequential-data-waterfalls — the documentation and executable examples of `@sarj/no-rsc-sequential-data-waterfalls`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RSC_SEQUENTIAL_DATA_WATERFALLS_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Run independent awaited reads concurrently with Promise.all in Server Components and route loaders.",
  rationale: "Awaiting independent server reads one after another serializes network and database round-trips, inflating Time to First Byte on every navigation.",
  remediation: "Group independent async reads into a single `await Promise.all([...])` call and only sequence awaits that depend on an earlier result.",
  category: "performance",
  limitations: [
    "Inspects adjacent variable-declaration awaits in top-level, try/catch/finally, and if/else blocks inside async Server Components, App Router page/layout/template/default entrypoints, GET/HEAD route handlers, and route loaders without 'use client' or 'use server'.",
    "Skips calls whose name begins with a common mutation, side-effect, or guard verb (such as create, update, delete, redirect, require, verify), as well as mutating route handlers (POST, PUT, PATCH, DELETE).",
  ],
  examples: [
    {
      id: "parallel-rsc-reads",
      title: "Load independent server data with Promise.all",
      outcome: "no-match",
      files: [
        {
          path: "src/app/calls/page.tsx",
          source: "export default async function CallsPage({ searchParams }: { searchParams: Promise<{ q?: string }> }) {\n  const [params, pageSize, fields] = await Promise.all([searchParams, getSavedPageSize(), getSavedFields()]);\n  return <main data-size={pageSize} data-fields={fields.length}>{params.q}</main>;\n}\n",
        },
      ],
      focusPath: "src/app/calls/page.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "sequential-rsc-waterfall",
      title: "Do not await independent reads sequentially",
      outcome: "match",
      files: [
        {
          path: "src/app/calls/page.tsx",
          source: "export default async function CallsPage({ searchParams }: { searchParams: Promise<{ q?: string }> }) {\n  const params = await searchParams;\n  const pageSize = await getSavedPageSize();\n  return <main data-size={pageSize}>{params.q}</main>;\n}\n",
        },
      ],
      focusPath: "src/app/calls/page.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
