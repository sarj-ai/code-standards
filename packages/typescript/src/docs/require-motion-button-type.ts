/** @fileoverview require-motion-button-type — the documentation and executable examples of `@sarj/require-motion-button-type`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_MOTION_BUTTON_TYPE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Set an explicit type on motion.button elements.",
  rationale:
    'Framer Motion\'s `<motion.button>` and `<m.button>` render native HTML `<button>` elements. Under the HTML specification, a button without a `type` attribute—or with an invalid `type` value—defaults to `"submit"` and submits any enclosing `<form>` on click. Upstream `react/button-has-type` checks only plain `<button>`, leaving animated buttons unguarded.',
  remediation:
    'Add `type="button"` for interactive actions that should not submit a form, or `type="submit"` / `type="reset"` when form submission or reset is intended.',
  category: "correctness",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Checks `<motion.button>` and `<m.button>` when `motion` or `m` is imported from `framer-motion` or a `motion/*` module (or unbound in a standalone snippet). Non-motion imports and local bindings named `motion` or `m` are skipped.",
    "Respects JSX spread ordering: a spread attribute (`{...props}`) after `type`, or without an earlier `type`, is accepted because the spread may supply `type`.",
    "Dynamic `type` expressions that do not resolve to a static literal (such as `type={buttonType}`) are accepted; conditional expressions are checked when either branch is statically invalid.",
    "No autofix is provided because a button inside a form may intend `type=\"submit\"` rather than `type=\"button\"`.",
  ],
  references: [
    "https://html.spec.whatwg.org/multipage/form-elements.html#the-button-element",
    "https://oxc.rs/docs/guide/usage/linter/rules/react/button-has-type.html",
  ],
  examples: [
    {
      id: "explicit-motion-button-type",
      scenarioId: "motion-button-type",
      title: "Declare an explicit type on motion.button",
      outcome: "no-match",
      files: [
        {
          path: "src/action-bar.tsx",
          source:
            'import { motion } from "framer-motion";\n\nexport function ActionBar({ onDismiss }: { readonly onDismiss: () => void }) {\n  return (\n    <motion.button onClick={onDismiss} type="button" whileTap={{ scale: 0.96 }}>\n      Dismiss\n    </motion.button>\n  );\n}\n',
        },
      ],
      focusPath: "src/action-bar.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "missing-motion-button-type",
      scenarioId: "motion-button-type",
      title: "Report motion.button without an explicit type",
      outcome: "match",
      files: [
        {
          path: "src/action-bar.tsx",
          source:
            'import { motion } from "framer-motion";\n\nexport function ActionBar({ onDismiss }: { readonly onDismiss: () => void }) {\n  return (\n    <motion.button onClick={onDismiss} whileTap={{ scale: 0.96 }}>\n      Dismiss\n    </motion.button>\n  );\n}\n',
        },
      ],
      focusPath: "src/action-bar.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "invalid-motion-button-type",
      title: "Report an invalid static type on m.button",
      outcome: "match",
      files: [
        {
          path: "src/toolbar.tsx",
          source:
            'import { m } from "motion/react";\n\nexport function Toolbar() {\n  return <m.button type="action">Run</m.button>;\n}\n',
        },
      ],
      focusPath: "src/toolbar.tsx",
      expectedCount: 1,
      public: false,
    },
    {
      id: "spread-may-supply-type",
      title: "Accept motion.button when a spread may supply type",
      outcome: "no-match",
      files: [
        {
          path: "src/animated-button.tsx",
          source:
            'import { motion, type HTMLMotionProps } from "framer-motion";\n\nexport function AnimatedButton(props: HTMLMotionProps<"button">) {\n  return <motion.button {...props} />;\n}\n',
        },
      ],
      focusPath: "src/animated-button.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
