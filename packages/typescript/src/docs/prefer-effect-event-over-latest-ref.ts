/** @fileoverview prefer-effect-event-over-latest-ref — documentation and executable examples for `@sarj/prefer-effect-event-over-latest-ref`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_EFFECT_EVENT_OVER_LATEST_REF_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Read the latest render value with useEffectEvent instead of mirroring it into a ref from an effect.",
  rationale:
    "An effect that only copies a prop or state value into a ref, so that another effect can read the newest value without re-running, is the job React 19.2's `useEffectEvent` does natively. The mirror adds an effect, a ref and a window between commit and the mirroring effect in which the ref still holds the previous render's value.",
  remediation:
    "Declare `const read = useEffectEvent(() => value)` at the top level of the component or custom Hook. Call it at each existing read, including inside callbacks registered by an effect, and remove the ref and mirroring effect.",
  category: "maintainability",
  limitations: [
    "Fires on a `useEffect`, `useLayoutEffect` or `useInsertionEffect` that only assigns `ref.current = value` for React refs and returns no value. It skips assignments with detectable side effects and parameters that supply values or execute work.",
    "Reading effects must belong to the same component or custom Hook. The rule uses lexical scope to find reads inside an effect callback, including functions created there.",
    "Use the migration for reads that should see the latest committed value and callbacks that run from effects. Check effect ordering when the ref supplies a previous value, and callback timing when it can be invoked during render.",
    "Requires React 19.2 or later for `useEffectEvent`. Test files and generated files are excluded.",
  ],
  examples: [
    {
      id: "mirrored-latest-callback",
      title: "An effect mirrors a callback prop into a ref for a subscription",
      outcome: "match",
      files: [
        {
          path: "src/room-watcher.tsx",
          source:
            "import { useEffect, useRef } from \"react\";\n\n" +
            "export function RoomWatcher({ room, onEnded }: { room: Room; onEnded: () => void }) {\n" +
            "  const latest = useRef(onEnded);\n" +
            "  useEffect(() => {\n" +
            "    latest.current = onEnded;\n" +
            "  });\n" +
            "  useEffect(() => room.subscribe(() => latest.current()), [room]);\n" +
            "  return null;\n" +
            "}\n",
        },
      ],
      focusPath: "src/room-watcher.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "effect-event-callback",
      title: "useEffectEvent reads the newest callback without a mirror",
      outcome: "no-match",
      files: [
        {
          path: "src/room-watcher.tsx",
          source:
            "import { useEffect, useEffectEvent } from \"react\";\n\n" +
            "export function RoomWatcher({ room, onEnded }: { room: Room; onEnded: () => void }) {\n" +
            "  const ended = useEffectEvent(onEnded);\n" +
            "  useEffect(() => room.subscribe(() => ended()), [room]);\n" +
            "  return null;\n" +
            "}\n",
        },
      ],
      focusPath: "src/room-watcher.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
