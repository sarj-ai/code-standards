/** @fileoverview no-nested-next-dynamic — the documentation and executable examples of `@sarj/no-nested-next-dynamic`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_NESTED_NEXT_DYNAMIC_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Declare `next/dynamic(...)` lazy components at module top-level instead of inside functions or components.",
  rationale:
    "Calling `dynamic(() => import(...))` from `next/dynamic` inside a React component, hook, or render helper creates a fresh lazy component type on every invocation. React treats each new component reference as a distinct type, unmounting and remounting the entire subtree, losing local state, and breaking static chunk preloading.",
  remediation:
    "Hoist the `const LazyComponent = dynamic(() => import('./...'), { ssr: false })` declaration to module top-level and conditionally render `<LazyComponent />` inside the component.",
  category: "performance",
  requiresTypeInformation: false,
  limitations: [
    "Tracks default and namespace imports from `next/dynamic` only; `@eslint-react/no-nested-lazy-component-declarations` covers `React.lazy`.",
    "Skips test files, script files, `.d.ts` files, and generated files.",
  ],
  examples: [
    {
      id: "top-level-next-dynamic",
      title: "Declare next/dynamic at module scope and conditionally render",
      outcome: "no-match",
      files: [{
        path: "src/app/reports/export-button.tsx",
        source:
          "\"use client\";\n\nimport dynamic from \"next/dynamic\";\n\nconst ReportDialog = dynamic(() => import(\"./report-dialog\"), { ssr: false });\n\nexport function ExportButton({ open }: Readonly<{ open: boolean }>) {\n  return open ? <ReportDialog /> : null;\n}\n",
      }],
      focusPath: "src/app/reports/export-button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "nested-next-dynamic-in-component",
      title: "Call next/dynamic inside a component body",
      outcome: "match",
      files: [{
        path: "src/app/reports/export-button.tsx",
        source:
          "\"use client\";\n\nimport dynamic from \"next/dynamic\";\n\nexport function ExportButton({ open }: Readonly<{ open: boolean }>) {\n  const ReportDialog = dynamic(() => import(\"./report-dialog\"), { ssr: false });\n  return open ? <ReportDialog /> : null;\n}\n",
      }],
      focusPath: "src/app/reports/export-button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
