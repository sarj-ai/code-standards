/** @fileoverview prefer-tailwind-shorthand — the documentation and executable examples of `@sarj/prefer-tailwind-shorthand`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_TAILWIND_SHORTHAND_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Prefer Tailwind shorthand utilities over equivalent same-axis class pairs.",
  rationale:
    "Writing paired Tailwind utilities with identical values and variants (such as `w-4 h-4`, `px-4 py-4`, `top-0 bottom-0`, or `gap-x-4 gap-y-4`) doubles class noise and risks drift when one axis is updated without the other. Tailwind 3.4+ and Tailwind 4 provide single-token shorthands (`size-4`, `p-4`, `inset-y-0`, `gap-4`) that compile to equivalent CSS declarations before more specific axis utilities.",
  remediation:
    "Collapse matching same-variant pairs into their Tailwind shorthand (`size-*`, `p-*`/`px-*`/`py-*`, `m-*`/`mx-*`/`my-*`, `inset-*`/`inset-x-*`/`inset-y-*`, `gap-*`, `overflow-*`, `overscroll-*`, `scale-*`, `scroll-p*`, `scroll-m*`, `border-x`/`border-y`/`border`, `rounded-t*`/`rounded-b*`/`rounded-s*`/`rounded-e*`/`rounded-*`, and Tailwind v4+ `translate-*`) or apply the safe autofix.",
  category: "maintainability",
  requiresTypeInformation: false,
  autofix: "safe",
  limitations: [
    "Inspects static string fragments inside JSX `className` attributes and class compositors (`cn`, `clsx`, `cva`, `tv`, `cx`, `twMerge`, `classnames`, `classNames`). Dynamic interpolations without separating whitespace are left untouched.",
    "Only collapses pairs that share the exact same variant prefix, important modifier (`!` or trailing `!`), and sign (`-`).",
    "Restricts `w-*` + `h-*` -> `size-*` to values supported in both Tailwind 3.4 and Tailwind 4 (numeric scale, `px`, `auto`, `full`, `min`, `max`, `fit`, fractions, arbitrary `[...]` values, and `(--var)` shorthands), skipping viewport or container keywords such as `w-screen h-screen` or `w-sm h-sm` where `size-*` does not exist.",
    "Skips a pair when another utility in the same fragment and variant already touches the same axis or shorthand group (for example `w-4 h-4 w-6` or `px-4 py-4 pt-2`), avoiding cascade changes on conflicting classes.",
    "Collapses `translate-x-*` + `translate-y-*` into `translate-*` only when the nearest `package.json` declares Tailwind CSS `4.x` or newer, because Tailwind v3 has no combined `translate-*` utility.",
    "Autofix skips string literals with escape sequences or JSX character entities to avoid altering raw source encoding.",
  ],
  references: [
    "https://tailwindcss.com/docs/width",
    "https://tailwindcss.com/docs/padding",
    "https://tailwindcss.com/docs/top-right-bottom-left",
  ],
  examples: [
    {
      id: "uses-size-shorthand",
      scenarioId: "equal-width-and-height",
      title: "Use size-* when width and height match",
      outcome: "no-match",
      files: [
        {
          path: "src/icon-badge.tsx",
          source:
            'export function IconBadge() {\n  return <span className="inline-flex size-4 items-center justify-center" />;\n}\n',
        },
      ],
      focusPath: "src/icon-badge.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "redundant-width-and-height",
      scenarioId: "equal-width-and-height",
      title: "Report matching width and height utilities",
      outcome: "match",
      files: [
        {
          path: "src/icon-badge.tsx",
          source:
            'export function IconBadge() {\n  return <span className="inline-flex h-4 w-4 items-center justify-center" />;\n}\n',
        },
      ],
      focusPath: "src/icon-badge.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "uses-padding-and-inset-shorthand",
      scenarioId: "axis-padding-and-inset",
      title: "Use p-* and inset-x-* shorthands",
      outcome: "no-match",
      files: [
        {
          path: "src/banner.tsx",
          source:
            'export function Banner() {\n  return <div className="absolute inset-x-0 top-0 p-4 sm:px-6" />;\n}\n',
        },
      ],
      focusPath: "src/banner.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "redundant-padding-and-inset-pairs",
      scenarioId: "axis-padding-and-inset",
      title: "Report matching padding and inset axis pairs",
      outcome: "match",
      files: [
        {
          path: "src/banner.tsx",
          source:
            'export function Banner() {\n  return <div className="absolute start-0 end-0 top-0 px-4 py-4 sm:px-6" />;\n}\n',
        },
      ],
      focusPath: "src/banner.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-viewport-screen-dimensions",
      title: "Accept w-screen h-screen where size-screen does not exist",
      outcome: "no-match",
      files: [
        {
          path: "src/shell.tsx",
          source:
            'export function AppShell() {\n  return <main className="h-screen w-screen overflow-hidden" />;\n}\n',
        },
      ],
      focusPath: "src/shell.tsx",
      expectedCount: 0,
      public: false,
    },
    {
      id: "collapses-border-axis-and-corner-radius-pairs",
      title: "Report matching border-axis and corner-radius pairs",
      outcome: "match",
      files: [
        {
          path: "src/card-header.tsx",
          source:
            'export function CardHeader() {\n  return <div className="border-t border-b border-gray-200 rounded-tl-md rounded-tr-md" />;\n}\n',
        },
      ],
      focusPath: "src/card-header.tsx",
      expectedCount: 1,
      public: false,
    },
    {
      id: "collapses-tailwind-v4-translate-pair",
      title: "Report matching translate-x and translate-y pairs on Tailwind v4",
      outcome: "match",
      files: [
        {
          path: "package.json",
          source: '{\n  "dependencies": {\n    "tailwindcss": "^4.1.0"\n  }\n}\n',
        },
        {
          path: "src/dialog-panel.tsx",
          source:
            'export function DialogPanel() {\n  return <div className="fixed top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2" />;\n}\n',
        },
      ],
      focusPath: "src/dialog-panel.tsx",
      expectedCount: 1,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
