/** @fileoverview react-prefer-updater-function — the documentation and executable examples of `@sarj/react-prefer-updater-function`. */

import type { RuleDocumentation } from "../documentation.js";

const CART =
  "import { useState } from 'react'; export function Cart({ load }: { load: () => Promise<string> }) { const [items, setItems] = useState<string[]>([]); const add = async () => { const item = await load(); ";

const CART_END = " }; return <button type=\"button\" onClick={add}>{items.length}</button>; }";

const disclosure = (next: string) =>
  `import { useState } from 'react'; export function Disclosure() { const [open, setOpen] = useState(false); return <button type="button" onClick={() => setOpen(${next})}>{open ? 'Hide' : 'Show'}</button>; }`;

const RENDER_PHASE =
  "import { useState } from 'react'; export function Panel({ request }: { request: boolean }) { const [dialog, setDialog] = useState({ open: request, request }); if (dialog.request !== request) { setDialog({ open: request || dialog.open, request }); } return <p>{String(dialog.open)}</p>; }";

export const REACT_PREFER_UPDATER_FUNCTION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Use the updater form when the next React state is built from the current state.",
  rationale:
    "A state variable holds the snapshot from the render that created the callback. After an await, in a timer, promise callback, subscription or effect, or when two updates run before React re-renders, that snapshot is stale. `setItems([...items, item])` then drops whatever another update added in the meantime. An updater receives the latest queued state, so each update builds on the one before it.",
  remediation:
    "Pass an updater instead. Rewrite `setItems([...items, item])` as `setItems((previous) => [...previous, item])`, and read `previous` wherever the argument read the state or a local derived from it. Read refs, event fields, IDs and timestamps before the call. React can run an updater during the next render, after it has cleared `event.currentTarget`, and runs updaters twice in Strict Mode development builds.",
  category: "correctness",
  autofix: "safe",
  limitations: [
    "The fix covers one shape: an inline event handler on a `<button>` element whose whole body is the setter call, such as `<button onClick={() => setOpen(!open)}>`, when nothing else in the file uses the setter and the state is also read outside the handler. A named handler, a component prop, another element or a second write may update the state twice in one event, and the updater would then build on the first update.",
    "The fixed state needs a boolean, number, string or `T[]` type argument, or an initial value that is a boolean, number, string or spread-free object literal. The value may hold only literals, operators, direct reads of the state and parameters. A parameter outside an array element or object field must be typed boolean, number or string.",
    "Check a manual change for other writes to the same state in one event: two updaters that toggle cancel each other.",
    "When an event updates the state only once, the snapshot is still current, so the rewrite keeps today's behavior and protects the handler against a later await or a second update.",
    "The rule pairs a setter with its state through one array destructure of a React useState call, including renamed, default and namespace React imports, and resolves every read by scope. It ignores setters reached through props, aliases or custom hooks that return state tuples. It also ignores object-destructured state, useReducer dispatch and reassigned bindings.",
    "The rule reports only state reads that the setter argument itself evaluates. It ignores reads inside nested functions or awaited expressions, type-only reads, a bare identity write and next values first stored in a local. It also ignores setter calls made directly in the function that declares the state, because they run during render, where the state belongs to the render in progress.",
  ],
  references: [
    "https://react.dev/reference/react/useState#updating-state-based-on-the-previous-state",
    "https://react.dev/learn/queueing-a-series-of-state-updates",
    "https://bun.com/docs/lint/rules/bun/react-prefer-updater-function",
  ],
  examples: [
    {
      id: "snapshot-after-await",
      title: "Append to the render snapshot after an await",
      outcome: "match",
      files: [{ path: "src/cart.tsx", source: `${CART}setItems([...items, item]);${CART_END}` }],
      focusPath: "src/cart.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "toggle-in-handler",
      scenarioId: "toggle",
      title: "Toggle from the render snapshot",
      outcome: "match",
      files: [{ path: "src/disclosure.tsx", source: disclosure("!open") }],
      focusPath: "src/disclosure.tsx",
      expectedCount: 1,
      fixedFiles: [{ path: "src/disclosure.tsx", source: disclosure("(previous) => !previous") }],
      public: true,
    },
    {
      id: "toggle-with-updater",
      scenarioId: "toggle",
      title: "Toggle from the latest state",
      outcome: "no-match",
      files: [{ path: "src/disclosure.tsx", source: disclosure("(previous) => !previous") }],
      focusPath: "src/disclosure.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "updater-after-await",
      title: "Append to the latest state through an updater",
      outcome: "no-match",
      files: [{ path: "src/cart.tsx", source: `${CART}setItems((previous) => [...previous, item]);${CART_END}` }],
      focusPath: "src/cart.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "render-phase-update",
      title: "Adjust state from the render in progress",
      outcome: "no-match",
      files: [{ path: "src/panel.tsx", source: RENDER_PHASE }],
      focusPath: "src/panel.tsx",
      expectedCount: 0,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
