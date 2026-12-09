/** @fileoverview prefer-shadcn-composites — document how installed shadcn components replace hand-built JSX. */

import type { RuleDocumentation } from "../documentation.js";

const PROJECT = [
  { path: "components.json", source: '{"aliases":{"ui":"./src/components/ui"}}' },
  { path: "package.json", source: '{"private":true}' },
  { path: "src/components/ui/skeleton.tsx", source: 'export function Skeleton() { return <div className="animate-pulse bg-muted" />; }' },
] as const;
const FOCUS = "src/loading-state.tsx";

export const PREFER_SHADCN_COMPOSITES_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use installed shadcn components for recognizable hand-built UI.",
  rationale: "Shared components keep loading placeholders and separators consistent across the interface.",
  remediation: "Render the named component from the project's shared UI directory.",
  category: "style",
  limitations: [
    "The nearest package must provide components.json with a resolvable aliases.ui and the named runtime export.",
    "Only unconditional static classes count. Tests, stories, generated files, and the shared UI implementation are excluded.",
    "Pulsing placeholders inside inline wrappers or buttons are left alone because the shared Skeleton may render a div.",
  ],
  examples: [
    {
      id: "shared-skeleton",
      title: "Use the installed Skeleton",
      outcome: "no-match",
      files: [...PROJECT, { path: FOCUS, source: 'import { Skeleton } from "./components/ui/skeleton";\nexport const Placeholder = () => <Skeleton />;' }],
      focusPath: FOCUS,
      expectedCount: 0,
      public: true,
    },
    {
      id: "raw-skeleton",
      title: "Use Skeleton for a pulsing placeholder",
      outcome: "match",
      files: [...PROJECT, { path: FOCUS, source: 'export const Placeholder = () => <div className="animate-pulse bg-muted h-8" />;' }],
      focusPath: FOCUS,
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
