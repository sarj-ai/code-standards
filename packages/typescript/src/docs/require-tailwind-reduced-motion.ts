/** @fileoverview require-tailwind-reduced-motion — the documentation and executable examples of `@sarj/require-tailwind-reduced-motion`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_TAILWIND_REDUCED_MOTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Pair Tailwind infinite animation utilities with motion-safe: or motion-reduce:animate-none.",
  rationale:
    "Tailwind's built-in `animate-spin`, `animate-ping`, `animate-pulse`, and `animate-bounce` utilities—as well as arbitrary `animate-[...infinite...]` and `[animation:...infinite...]` declarations—run infinite keyframe animations. Without a `motion-safe:` prefix or a `motion-reduce:animate-none` override, continuous motion keeps running when users enable reduced motion in their operating system (WCAG 2.3.3).",
  remediation:
    "Add `motion-reduce:animate-none` (or `motion-reduce:hidden` for decorative ping rings) alongside the animation utility, or gate the utility with `motion-safe:` (for example `motion-safe:animate-pulse`).",
  category: "correctness",
  references: [
    "https://www.w3.org/WAI/WCAG21/Understanding/animation-from-interactions.html",
    "https://tailwindcss.com/docs/hover-focus-and-other-states#prefers-reduced-motion",
  ],
  limitations: [
    "Checks static class fragments in JSX `className` attributes and Tailwind class compositors (`cn`, `clsx`, `cx`, `twMerge`, `cva`, `tv`, `classnames`, `classNames`).",
    "Targets Tailwind's four built-in infinite animation utilities (`animate-spin`, `animate-ping`, `animate-pulse`, `animate-bounce`) and arbitrary animation utilities containing the CSS `infinite` keyword (`animate-[...infinite...]`, `[animation:...infinite...]`, `[animation-iteration-count:infinite]`); custom one-shot animations and dynamic token interpolations are skipped.",
    "Does not detect stylesheet-level global `@media (prefers-reduced-motion: reduce)` resets outside the component; adding an explicit `motion-reduce:` or `motion-safe:` utility keeps component behavior self-contained.",
    "No autofix is provided because choosing between `motion-reduce:animate-none`, `motion-safe:animate-*`, or a static fallback (such as `motion-reduce:opacity-60`) depends on the component.",
  ],
  examples: [
    {
      id: "unguarded-pulse",
      scenarioId: "primary",
      title: "Report unguarded animate-pulse utility",
      outcome: "match",
      files: [
        {
          path: "src/status-dot.tsx",
          source: [
            "export function StatusDot() {",
            '  return <span className="size-2 animate-pulse rounded-full bg-emerald-500" />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/status-dot.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "motion-reduce-override",
      scenarioId: "primary",
      title: "Allow animate-pulse paired with motion-reduce:animate-none",
      outcome: "no-match",
      files: [
        {
          path: "src/status-dot.tsx",
          source: [
            "export function StatusDot() {",
            '  return <span className="size-2 animate-pulse rounded-full bg-emerald-500 motion-reduce:animate-none" />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/status-dot.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unguarded-spinner",
      scenarioId: "motion-safe",
      title: "Report unguarded animate-spin utility",
      outcome: "match",
      files: [
        {
          path: "src/spinner.tsx",
          source: [
            "export function Spinner() {",
            '  return <span className="size-4 animate-spin" />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/spinner.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "motion-safe-prefix",
      scenarioId: "motion-safe",
      title: "Allow motion-safe: prefixed animation utility",
      outcome: "no-match",
      files: [
        {
          path: "src/spinner.tsx",
          source: [
            "export function Spinner() {",
            '  return <span className="size-4 motion-safe:animate-spin" />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/spinner.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "cn-conditional-animation",
      scenarioId: "cn-compositor",
      title: "Report conditional animate-spin in cn() without reduced-motion guard",
      outcome: "match",
      files: [
        {
          path: "src/refresh-icon.tsx",
          source: [
            "declare function cn(...inputs: unknown[]): string;",
            "export function RefreshIcon({ loading }: { loading: boolean }) {",
            '  return <svg className={cn("size-4", loading && "animate-spin")} />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/refresh-icon.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "cn-shared-guard",
      scenarioId: "cn-compositor",
      title: "Allow conditional animate-spin guarded by an unconditional motion-reduce:animate-none",
      outcome: "no-match",
      files: [
        {
          path: "src/refresh-icon.tsx",
          source: [
            "declare function cn(...inputs: unknown[]): string;",
            "export function RefreshIcon({ loading }: { loading: boolean }) {",
            '  return <svg className={cn("size-4 motion-reduce:animate-none", loading && "animate-spin")} />;',
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/refresh-icon.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
