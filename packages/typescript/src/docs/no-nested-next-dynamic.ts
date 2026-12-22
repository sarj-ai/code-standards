/** @fileoverview no-nested-next-dynamic — the documentation and executable examples of `@sarj/no-nested-next-dynamic`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_NESTED_NEXT_DYNAMIC_DOCUMENTATION = {
  defaultLevel: "error",
  summary:
    "Move direct calls to imported `next/dynamic(...)` and `React.lazy(...)` from functions or instance field initializers to module scope.",
  rationale:
    "Repeated calls to either API create fresh lazy component types. When the component type changes, React remounts its subtree and discards local state. Next.js uses module-level `dynamic()` declarations to preload the corresponding bundles.",
  remediation:
    "Declare the lazy component once at module scope, then reference that component from the function or instance field.",
  category: "performance",
  requiresTypeInformation: false,
  limitations: [
    "Tracks direct ES module value bindings for `next/dynamic` (default imports or a namespace's `default` member) and `react` (named `lazy` imports or the `lazy` member of a default or namespace import). Both modules support named default imports.",
    "Computed field keys, static fields, and static blocks follow the enclosing execution context. A computed key in a module-scope class runs when the class is defined.",
    "The source scan requires `next/dynamic`, `lazy`, or an escape beginning with `\\u` or `\\x`. A call such as `React[\"la\" + \"zy\"](...)` can go undetected when the file has none of these hints.",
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
