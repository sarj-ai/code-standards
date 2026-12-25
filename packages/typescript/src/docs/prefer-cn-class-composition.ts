/** @fileoverview prefer-cn-class-composition — the documentation and executable examples of `@sarj/prefer-cn-class-composition`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_CN_CLASS_COMPOSITION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Compose JSX class names with cn() instead of template literals or string concatenation.",
  rationale: "A class name stitched together with `${...}` or `+` hides conditional classes inside string syntax, leaves stray whitespace and empty branches behind, and bypasses the `cn(...)` merge that resolves conflicting Tailwind utilities by argument order. A ternary whose branches yield the same classes is dead styling logic left behind by an earlier edit.",
  remediation: "Pass the static classes and each dynamic part as separate `cn(...)` arguments, using `condition && \"classes\"` for optional classes. Drop a ternary whose branches are identical and keep its classes once.",
  category: "maintainability",
  limitations: [
    "Checks JSX `className` and `*ClassName` attributes whose value is a template literal or string concatenation that joins whole class tokens with whitespace, and identical-branch string ternaries in those attributes and in `cn(...)`/`clsx(...)` arguments.",
    "Interpolations that build part of one class token, such as `bg-${tone}`, are left to static-class rules because `cn(...)` cannot express them.",
    "Rewrites the class name when the file already imports `cn` and it holds only CSS-module classes and at most one other class. Any other rewrite is a suggestion, because `cn(...)` can drop an earlier Tailwind class that conflicts with a later one.",
    "Skips test and generated files.",
  ],
  examples: [
    {
      id: "cn-arguments",
      title: "Compose conditional classes with cn",
      outcome: "no-match",
      files: [{ path: "src/spinner.tsx", source: "import { cn } from './cn';\nexport function Spinner({ busy }: { busy: boolean }) {\n  return <span className={cn('size-4', busy && 'animate-spin')} />;\n}\n" }],
      focusPath: "src/spinner.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "template-and-dead-ternary",
      title: "Reject template-literal class names and identical class branches",
      outcome: "match",
      files: [{ path: "src/spinner.tsx", source: "export function Spinner({ busy }: { busy: boolean }) {\n  return <span className={`size-4 ${busy ? '' : ''}`} />;\n}\n" }],
      focusPath: "src/spinner.tsx",
      expectedCount: 2,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
