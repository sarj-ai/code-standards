/** @fileoverview no-motion-reduced-motion-only — the documentation and executable examples of `@sarj/no-motion-reduced-motion-only`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MOTION_REDUCED_MOTION_ONLY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not import from motion/react or framer-motion solely for useReducedMotion.",
  rationale:
    "Importing `useReducedMotion` from `motion/react`, `motion`, or `framer-motion` in a module that renders no Motion animations pulls the animation library runtime into the route's client bundle just to check a standard CSS media query.",
  remediation:
    "Replace the `motion/react` import with a lightweight `useSyncExternalStore` + `window.matchMedia('(prefers-reduced-motion: reduce)')` hook (such as `@/hooks/use-reduced-motion`).",
  category: "performance",
  requiresTypeInformation: false,
  limitations: [
    "Applies only when `useReducedMotion` is the sole runtime value imported from `motion`, `motion/react`, `motion/react-client`, `motion/react-m`, `motion/react-mini`, or `framer-motion` in a file.",
    "Allows modules that also import animation primitives (such as `motion` or `AnimatePresence`), `import type` declarations, tests, scripts, `.d.ts` files, and generated files.",
  ],
  examples: [
    {
      id: "motion-animation-with-reduced-motion",
      title: "Use useReducedMotion alongside motion animation primitives",
      outcome: "no-match",
      files: [{
        path: "src/app/reveal.tsx",
        source: "import { motion, useReducedMotion } from \"motion/react\";\n\nexport function Reveal() {\n  const reduced = useReducedMotion();\n  return <motion.div animate={{ opacity: reduced ? 1 : 0.9 }} />;\n}\n",
      }],
      focusPath: "src/app/reveal.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "motion-reduced-motion-only-import",
      title: "Import only useReducedMotion from motion/react",
      outcome: "match",
      files: [{
        path: "src/app/dashboard/period-selector.tsx",
        source: "import { useReducedMotion } from \"motion/react\";\n\nexport function useScrollBehavior() {\n  const prefersReducedMotion = useReducedMotion();\n  return prefersReducedMotion ? \"auto\" : \"smooth\";\n}\n",
      }],
      focusPath: "src/app/dashboard/period-selector.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
