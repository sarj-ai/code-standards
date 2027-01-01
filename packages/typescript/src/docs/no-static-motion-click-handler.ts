/** @fileoverview no-static-motion-click-handler — the documentation and executable examples of `@sarj/no-static-motion-click-handler`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STATIC_MOTION_CLICK_HANDLER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require keyboard access or semantic controls on clickable static motion elements.",
  rationale:
    "Framer Motion's `<motion.div>`, `<motion.li>`, `<motion.tr>`, and `<m.*>` wrappers render native non-interactive HTML elements. Attaching `onClick` without a keyboard handler makes the control unreachable for keyboard and assistive-technology users, yet upstream `jsx-a11y/click-events-have-key-events` and `jsx-a11y/no-static-element-interactions` inspect only plain lowercase tags and miss `motion.*` member elements.",
  remediation:
    'Replace clickable static `motion.*` elements with a native interactive element such as `<motion.button type="button">`, or add a keyboard handler (`onKeyDown`) along with focusability and an interactive role. For empty click-outside modal backdrops dismissed alongside Escape/close controls, add `aria-hidden="true"` (or `role="presentation"`).',
  category: "correctness",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Checks non-interactive lowercase `<motion.*>` and `<m.*>` elements when `motion` or `m` is imported from `framer-motion` or a `motion/*` module (or unbound in a standalone snippet). Natively interactive tags (`button`, `a`, `input`, `select`, `textarea`, `summary`, `details`, `dialog`, `label`, `option`, `area`, `audio`, `video`) and non-motion imports are skipped.",
    "Skips elements with JSX spread props (`{...props}`), because the spread may supply `onKeyDown`, `aria-hidden`, or `role`.",
    "Skips elements that declare `onKeyDown`, `onKeyUp`, or `onKeyPress`, are marked `aria-hidden` / `hidden` (directly or via an ancestor), or carry `role=\"presentation\"` / `role=\"none\"`.",
    "Skips modal propagation stoppers (`onClick={(e) => e.stopPropagation()}`), self-target backdrop wrappers (`if (e.target === e.currentTarget)`), and backdrop wrappers that contain a descendant with a pure `stopPropagation()` handler.",
    "No autofix is provided because choosing between `<motion.button type=\"button\">`, a keyboard handler, or `aria-hidden=\"true\"` on a scrim depends on the control's semantics.",
  ],
  references: [
    "https://oxc.rs/docs/guide/usage/linter/rules/jsx-a11y/click-events-have-key-events.html",
    "https://oxc.rs/docs/guide/usage/linter/rules/jsx-a11y/no-static-element-interactions.html",
    "https://html.spec.whatwg.org/multipage/form-elements.html#the-button-element",
  ],
  examples: [
    {
      id: "motion-button-control",
      scenarioId: "clickable-motion-card",
      title: "Use motion.button for clickable animated controls",
      outcome: "no-match",
      files: [
        {
          path: "src/item-card.tsx",
          source:
            'import { motion } from "framer-motion";\n\nexport function ItemCard({ onSelect }: { readonly onSelect: () => void }) {\n  return (\n    <motion.button onClick={onSelect} type="button" whileHover={{ scale: 1.02 }}>\n      Open item\n    </motion.button>\n  );\n}\n',
        },
      ],
      focusPath: "src/item-card.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "clickable-motion-div",
      scenarioId: "clickable-motion-card",
      title: "Report motion.div with onClick and no keyboard handler",
      outcome: "match",
      files: [
        {
          path: "src/item-card.tsx",
          source:
            'import { motion } from "framer-motion";\n\nexport function ItemCard({ onSelect }: { readonly onSelect: () => void }) {\n  return (\n    <motion.div onClick={onSelect} whileHover={{ scale: 1.02 }}>\n      Open item\n    </motion.div>\n  );\n}\n',
        },
      ],
      focusPath: "src/item-card.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "empty-motion-backdrop",
      scenarioId: "motion-backdrop-scrim",
      title: "Report an empty clickable motion.div backdrop missing aria-hidden",
      outcome: "match",
      files: [
        {
          path: "src/sheet-backdrop.tsx",
          source:
            'import { motion } from "framer-motion";\n\nexport function SheetBackdrop({ onClose }: { readonly onClose: () => void }) {\n  return <motion.div className="fixed inset-0" onClick={onClose} />;\n}\n',
        },
      ],
      focusPath: "src/sheet-backdrop.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "hidden-motion-backdrop",
      scenarioId: "motion-backdrop-scrim",
      title: "Accept an empty backdrop marked aria-hidden",
      outcome: "no-match",
      files: [
        {
          path: "src/sheet-backdrop.tsx",
          source:
            'import { motion } from "framer-motion";\n\nexport function SheetBackdrop({ onClose }: { readonly onClose: () => void }) {\n  return <motion.div aria-hidden="true" className="fixed inset-0" onClick={onClose} />;\n}\n',
        },
      ],
      focusPath: "src/sheet-backdrop.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "modal-overlay-and-stop-propagation",
      title: "Accept a modal backdrop wrapping a stopPropagation dialog container",
      outcome: "no-match",
      files: [
        {
          path: "src/modal.tsx",
          source:
            'import { motion } from "framer-motion";\n\nexport function Modal({ onClose }: { readonly onClose: () => void }) {\n  return (\n    <motion.div onClick={onClose}>\n      <motion.div onClick={(event) => event.stopPropagation()}>\n        Dialog body\n      </motion.div>\n    </motion.div>\n  );\n}\n',
        },
      ],
      focusPath: "src/modal.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
