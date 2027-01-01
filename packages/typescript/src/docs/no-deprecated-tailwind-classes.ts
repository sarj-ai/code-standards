/** @fileoverview no-deprecated-tailwind-classes — the documentation and executable examples of `@sarj/no-deprecated-tailwind-classes`. */

import type { RuleDocumentation } from "../documentation.js";

const TAILWIND_V4_PACKAGE = '{\n  "devDependencies": {\n    "tailwindcss": "^4.3.0"\n  }\n}\n';
const TAILWIND_V3_PACKAGE = '{\n  "devDependencies": {\n    "tailwindcss": "^3.4.17"\n  }\n}\n';

export const NO_DEPRECATED_TAILWIND_CLASSES_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Replace deprecated Tailwind utility aliases with their modern equivalents.",
  rationale:
    "Tailwind CSS renamed legacy utilities such as `flex-shrink-0` (`shrink-0`), `flex-grow` (`grow`), `overflow-ellipsis` (`text-ellipsis`), `decoration-slice`/`decoration-clone` (`box-decoration-*`), and in Tailwind v4 `bg-gradient-to-*` (`bg-linear-to-*`) and `break-words` (`wrap-break-word`). Keeping deprecated aliases fragments utility usage and breaks when legacy compatibility mappings are removed.",
  remediation:
    "Replace each deprecated utility with its modern Tailwind equivalent or apply the safe autofix.",
  category: "maintainability",
  requiresTypeInformation: false,
  autofix: "safe",
  limitations: [
    "Inspects static string fragments inside JSX `className` attributes and class compositors (`cn`, `clsx`, `cva`, `tv`, `cx`, `twMerge`, `classnames`, `classNames`), skipping tokens glued directly to template literal interpolations.",
    "Always checks version-universal aliases supported in Tailwind 3.0+ and 4 (`flex-shrink`, `flex-shrink-0`, `flex-shrink-[...]`, `flex-grow`, `flex-grow-0`, `flex-grow-[...]`, `overflow-ellipsis`, `decoration-slice`, `decoration-clone`).",
    "Gates Tailwind v4.0+ (`bg-gradient-to-*` -> `bg-linear-to-*`) and v4.1+ (`break-words` -> `wrap-break-word`) aliases on the nearest `package.json` `tailwindcss` version so Tailwind v3 applications receive zero false positives.",
    "Excludes Tailwind v4 utilities whose visual scale or semantics changed between v3 and v4 (such as `outline-none`, `shadow`, `rounded`, `ring`, `blur`).",
    "If the modern replacement token is already present on the same variant in the same fragment, autofix removes the redundant deprecated token instead of duplicating it.",
  ],
  references: [
    "https://tailwindcss.com/docs/upgrade-guide",
    "https://tailwindcss.com/docs/flex-shrink",
    "https://tailwindcss.com/docs/overflow-wrap",
  ],
  examples: [
    {
      id: "uses-modern-shrink-and-ellipsis",
      scenarioId: "universal-deprecated-aliases",
      title: "Use shrink-0 and text-ellipsis",
      outcome: "no-match",
      files: [
        {
          path: "src/badge.tsx",
          source:
            'export function Badge({ label }: { readonly label: string }) {\n  return <span className="shrink-0 overflow-hidden text-ellipsis">{label}</span>;\n}\n',
        },
      ],
      focusPath: "src/badge.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "deprecated-flex-shrink-and-overflow-ellipsis",
      scenarioId: "universal-deprecated-aliases",
      title: "Report deprecated flex-shrink-0 and overflow-ellipsis",
      outcome: "match",
      files: [
        {
          path: "src/badge.tsx",
          source:
            'export function Badge({ label }: { readonly label: string }) {\n  return <span className="flex-shrink-0 overflow-hidden overflow-ellipsis">{label}</span>;\n}\n',
        },
      ],
      focusPath: "src/badge.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "uses-tailwind-v4-gradient-and-wrap",
      scenarioId: "tailwind-v4-deprecated-aliases",
      title: "Use bg-linear-to-b and wrap-break-word in Tailwind v4",
      outcome: "no-match",
      files: [
        { path: "package.json", source: TAILWIND_V4_PACKAGE },
        {
          path: "src/card.tsx",
          source:
            'export function Card({ text }: { readonly text: string }) {\n  return <div className="bg-linear-to-b from-background to-transparent wrap-break-word">{text}</div>;\n}\n',
        },
      ],
      focusPath: "src/card.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "deprecated-v4-gradient-and-break-words",
      scenarioId: "tailwind-v4-deprecated-aliases",
      title: "Report bg-gradient-to-b and break-words in Tailwind v4",
      outcome: "match",
      files: [
        { path: "package.json", source: TAILWIND_V4_PACKAGE },
        {
          path: "src/card.tsx",
          source:
            'export function Card({ text }: { readonly text: string }) {\n  return <div className="bg-gradient-to-b from-background to-transparent break-words">{text}</div>;\n}\n',
        },
      ],
      focusPath: "src/card.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-v4-aliases-on-tailwind-v3",
      title: "Accept bg-gradient-to-b and break-words on Tailwind v3",
      outcome: "no-match",
      files: [
        { path: "package.json", source: TAILWIND_V3_PACKAGE },
        {
          path: "src/card.tsx",
          source:
            'export function Card({ text }: { readonly text: string }) {\n  return <div className="bg-gradient-to-b from-background to-transparent break-words">{text}</div>;\n}\n',
        },
      ],
      focusPath: "src/card.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
