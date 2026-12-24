/** @fileoverview react-prefer-updater-function — the documentation and executable examples of `@sarj/react-prefer-updater-function`. */

import type { RuleDocumentation } from "../documentation.js";

const CART =
  "import { useState } from 'react'; export function Cart({ load }: { load: () => Promise<string> }) { const [items, setItems] = useState<string[]>([]); const add = async () => { const item = await load(); ";

const CART_END = " }; return <button type=\"button\" onClick={add}>{items.length}</button>; }";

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
    "The fix applies only when the call is the setter's single use in the file, its handler is used at most once, and the state is read outside that handler but not a second time inside it. Otherwise one event could write the state twice, and the updater would build on the first write. The state needs a boolean, number, string or `T[]` type argument, or an initial value that is an object, boolean, number or string literal.",
    "The fixed value may hold literals, operators and direct reads of the state. An array element or object field may also be a parameter, or a const bound to an awaited result that was not computed from the state. Everywhere else a parameter must be typed boolean, number or string, because other objects can change before React runs the updater.",
    "Calls, member reads, casts of the whole value, loops and functions passed as call arguments need a manual change. Check a manual change for other writes to the same state in one event: two updaters that toggle cancel each other.",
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
      fixedFiles: [{ path: "src/cart.tsx", source: `${CART}setItems((previous) => [...previous, item]);${CART_END}` }],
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
