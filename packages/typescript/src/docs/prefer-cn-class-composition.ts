/** @fileoverview prefer-cn-class-composition — the documentation and executable examples of `@sarj/prefer-cn-class-composition`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_CN_CLASS_COMPOSITION_DOCUMENTATION = {
  defaultLevel: "error",
  autofix: "safe",
  summary: "Compose JSX class names with cn() instead of template literals or string concatenation.",
  rationale: "A class name stitched together with `${...}` or `+` hides conditional classes inside string syntax, leaves stray whitespace and empty branches behind, and bypasses the `cn(...)` merge that resolves conflicting Tailwind utilities by argument order. A ternary whose branches yield the same classes is dead styling logic left behind by an earlier edit.",
  remediation: "Pass the static classes and each dynamic part as separate `cn(...)` arguments, using `condition && \"classes\"` for optional classes. Drop a ternary whose branches are identical and keep its classes once.",
  category: "maintainability",
  limitations: [
    "Checks JSX `className` and `*ClassName` attributes whose value is a template literal or string concatenation that joins whole class tokens with whitespace, and identical-branch string ternaries in those attributes and in `cn(...)`/`clsx(...)` arguments.",
    "Interpolations that build part of one class token, such as `bg-${tone}`, are left to static-class rules because `cn(...)` cannot express them.",
    "In `cn`, `cx` and `twMerge`, reordered classes must also produce the same set after the default Tailwind merge. For example, `p-2 p-4` keeps different padding than `p-4 p-2`.",
    "The automatic fix requires an imported `cn`, CSS-module classes and at most one other class. A boolean guard can be fixed in an array filtered with `Boolean`. An unfiltered join or template turns a false guard into the class `false`, which `cn` would discard.",
    "Skips test and generated files.",
  ],
  examples: [
    {
      id: "css-module-fix",
      scenarioId: "css-modules",
      title: "Pass CSS module classes to cn",
      outcome: "match",
      files: [{ path: "src/panel.tsx", source: "import { cn } from './cn';\nimport styles from './panel.module.css';\nconst panel = <div className={`${styles.panel} ${styles.active}`} />;\n" }],
      fixedFiles: [{ path: "src/panel.tsx", source: "import { cn } from './cn';\nimport styles from './panel.module.css';\nconst panel = <div className={cn(styles.panel, styles.active)} />;\n" }],
      focusPath: "src/panel.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "css-module-arguments",
      scenarioId: "css-modules",
      title: "Keep both CSS module classes",
      outcome: "no-match",
      files: [{ path: "src/panel.tsx", source: "import { cn } from './cn';\nimport styles from './panel.module.css';\nconst panel = <div className={cn(styles.panel, styles.active)} />;\n" }],
      focusPath: "src/panel.tsx",
      expectedCount: 0,
      public: true,
    },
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
