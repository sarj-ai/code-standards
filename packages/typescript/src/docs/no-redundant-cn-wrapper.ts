/** @fileoverview no-redundant-cn-wrapper — the documentation and executable examples of `@sarj/no-redundant-cn-wrapper`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_REDUNDANT_CN_WRAPPER_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Avoid redundant class-name wrappers and boolean prop ternaries.",
  rationale: "Wrapping a single static class string in `cn(...)` or `clsx(...)`, writing `cond ? 'foo' : ''` or `cond ? '' : 'foo'` instead of `&&`, and writing `disabled={isLoading ? true : false}` add runtime calls and visual noise with no behavioral benefit.",
  remediation: "Pass single static class strings directly, use `cond && 'class'` or `!cond && 'class'` for optional classes inside `cn`/`clsx`, and pass boolean expressions directly to JSX boolean props.",
  category: "maintainability",
  limitations: [
    "Checks direct `cn(...)` and `clsx(...)` calls for single static string arguments and conditional arguments with an empty/falsy consequent or alternate (`\"\"`, `undefined`, `null`, `false`), plus JSX attributes whose expression is a `? true : false` or `? false : true` ternary.",
    "The autofix needs proof. It drops `? true : false` only when the value is provably a boolean, writes `&&` only when the condition is boolean or missing, and keeps a single-string call that `tailwind-merge` changes with its default configuration, unless the helper comes from `clsx` or `classnames`. Other findings are reported without a fix. An imported helper must accept `false`, because the rule does not read its signature.",
    "Skips test and generated files.",
  ],
  examples: [
    {
      id: "direct-classes-and-props",
      title: "Use direct class literals, && guards, and boolean props",
      outcome: "no-match",
      files: [{ path: "src/badge.tsx", source: "import { cn } from './cn';\nexport function Badge({ active, disabled }: { active: boolean; disabled: boolean }) {\n  return <button className={cn('px-2', active && 'font-bold')} disabled={disabled}>Save</button>;\n}\n" }],
      focusPath: "src/badge.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "redundant-cn-and-boolean-ternary",
      title: "Remove redundant cn wrappers and boolean ternaries",
      outcome: "match",
      files: [{ path: "src/badge.tsx", source: "import { cn } from './cn';\nexport function Badge({ active, disabled }: { active: boolean; disabled: boolean }) {\n  return <button className={cn('flex items-center')} disabled={disabled ? true : false} data-cls={cn(active ? 'font-bold' : '')}>Save</button>;\n}\n" }],
      focusPath: "src/badge.tsx",
      expectedCount: 3,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
