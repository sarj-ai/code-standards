/** @fileoverview prefer-url-search-params-for-view-state — the documentation and executable examples of `@sarj/prefer-url-search-params-for-view-state`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_URL_SEARCH_PARAMS_FOR_VIEW_STATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Store shareable route filter, tab, sort, and pagination state in URL searchParams instead of ephemeral useState.",
  rationale: "Keeping active tabs, sort order, pagination, period windows, or table filters in ephemeral useState breaks reload persistence, browser back/forward navigation, and link sharing.",
  remediation: "Read and update view state through URL search parameters (`useSearchParams` / `useRouter` in Next.js or `validateSearch` / `useSearch` in TanStack Router).",
  category: "architecture",
  limitations: [
    "Applies only to route, page, table, tab, filter, and list view files outside UI primitive libraries (`components/ui/`, `components/design-system/`).",
    "Checks a tight set of shareable view-state names (`activeTab`, `currentTab`, `selectedTab`, `tab`, `sortBy`, `sortOrder`, `sortDirection`, `page`, `currentPage`, `pageIndex`, `pageSize`, `statusFilter`, `typeFilter`, `period`) initialized to static literals or undefined.",
    "Skips a component that the same file renders inside a `.map()`, `.flatMap()`, or `Array.from()` callback, directly or through a parent component or hook: its instances would overwrite one shared URL parameter. A list rendered in another file is not seen.",
    "Skips `page` and `currentPage` when they start as null or undefined: they hold a loaded page of data, not a page number.",
    "Skips tab state read inside a `<form>` whose component calls `useForm` from `react-hook-form`: a reload loses the unsaved draft with the tab. This also skips tabbed edit forms, where a link to one tab could still help.",
  ],
  examples: [
    {
      id: "url-synced-tab",
      title: "Read active tab from URL searchParams",
      outcome: "no-match",
      files: [
        {
          path: "src/app/admin/organizations/organization-tabs.tsx",
          source: "'use client';\nimport { useSearchParams } from 'next/navigation';\n\nexport function OrganizationTabs() {\n  const searchParams = useSearchParams();\n  const activeTab = searchParams.get('tab') ?? 'overview';\n  return <div data-tab={activeTab} />;\n}\n",
        },
      ],
      focusPath: "src/app/admin/organizations/organization-tabs.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "ephemeral-active-tab",
      title: "Do not trap shareable route tab state in ephemeral useState",
      outcome: "match",
      files: [
        {
          path: "src/app/admin/organizations/organization-tabs.tsx",
          source: "'use client';\nimport { useState } from 'react';\n\nexport function OrganizationTabs() {\n  const [activeTab, setActiveTab] = useState('overview');\n  return <button type=\"button\" onClick={() => setActiveTab('members')}>{activeTab}</button>;\n}\n",
        },
      ],
      focusPath: "src/app/admin/organizations/organization-tabs.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
