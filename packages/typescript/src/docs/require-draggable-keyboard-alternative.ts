/** @fileoverview require-draggable-keyboard-alternative — the documentation and executable examples of `@sarj/require-draggable-keyboard-alternative`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_DRAGGABLE_KEYBOARD_ALTERNATIVE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "A draggable element needs a keyboard handler on it or its row, or move controls in its component.",
  rationale:
    "Drag and drop works only with a pointer. Without a key handler on the element or its row, or explicit move controls, keyboard and switch users cannot reorder the list, which fails the keyboard-operability requirement of WCAG 2.1.1.",
  remediation: "Add an `onKeyDown` handler that moves the item with the arrow keys, or render move up and move down buttons beside the draggable element.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only JSX elements carrying the `draggable` attribute are checked; drag libraries that attach their own keyboard sensors are not.",
    "A key handler (`onKeyDown`, `onKeyUp` or `onKeyPress`, or a spread of props whose name mentions keys) counts only on the draggable element or its row, the nearest enclosing JSX element; a handler on an unrelated element does not.",
    "Explicit move controls may be anywhere in the same component (the nearest capitalized function, else the outermost function): a `moveUp` or `moveDown` style name, or text or labels such as \"Move up\". Whether the handler works is not checked.",
  ],
  examples: [
    {
      id: "move-buttons",
      title: "Move buttons beside the draggable row",
      outcome: "no-match",
      files: [{
        path: "src/columns.tsx",
        source: "export function Column({ name, onMove }: { name: string; onMove: (step: number) => void }) {\n  return (\n    <li draggable>\n      {name}\n      <button onClick={() => onMove(-1)}>Move up</button>\n      <button onClick={() => onMove(1)}>Move down</button>\n    </li>\n  );\n}\n",
      }],
      focusPath: "src/columns.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "pointer-only",
      title: "Draggable row with no keyboard path",
      outcome: "match",
      files: [{
        path: "src/columns.tsx",
        source: "export function Column({ name }: { name: string }) {\n  return <li draggable>{name}</li>;\n}\n",
      }],
      focusPath: "src/columns.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
