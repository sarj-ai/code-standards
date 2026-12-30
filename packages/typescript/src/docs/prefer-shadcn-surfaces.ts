/** @fileoverview prefer-shadcn-surfaces — document installed components for bordered containers. */

import type { RuleDocumentation } from "../documentation.js";

const PROJECT = [
  { path: "components.json", source: '{"aliases":{"ui":"./src/components/ui"}}' },
  { path: "package.json", source: '{"private":true}' },
  {
    path: "src/components/ui/empty.tsx",
    source: 'export function Empty({ children }: React.PropsWithChildren) { return <div>{children}</div>; }',
  },
] as const;
const FOCUS = "src/results.tsx";

export const PREFER_SHADCN_SURFACES_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Prefer installed shadcn surfaces for hand-styled bordered containers.",
  rationale: "Shared surfaces keep container styling consistent across the application.",
  remediation: "Choose a suggested component whose role fits the content and render it from the project's shared UI directory.",
  category: "style",
  limitations: [
    "The rule checks intrinsic containers with static border, radius, and padding classes. A recommendation requires an installed runtime export.",
    "Exact classes and recognized Skeleton or Separator markup are covered by prefer-shadcn-composites.",
    "Inline bordered boxes, such as a labeled switch frame, are treated as controls and never matched to Card or Item.",
    "The class signature does not establish the container's semantic role. Tests, stories, generated files, and the shared UI implementation are excluded.",
  ],
  examples: [
    {
      id: "shared-empty",
      title: "Use the installed Empty component",
      outcome: "no-match",
      files: [
        ...PROJECT,
        { path: FOCUS, source: 'import { Empty } from "./components/ui/empty";\nexport const Results = () => <Empty>No results</Empty>;' },
      ],
      focusPath: FOCUS,
      expectedCount: 0,
      public: true,
    },
    {
      id: "hand-styled-empty",
      title: "Use Empty for a bordered empty state",
      outcome: "match",
      files: [
        ...PROJECT,
        { path: FOCUS, source: 'export const Results = () => <section className="rounded-lg border border-dashed p-6 text-center">No results</section>;' },
      ],
      focusPath: FOCUS,
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
