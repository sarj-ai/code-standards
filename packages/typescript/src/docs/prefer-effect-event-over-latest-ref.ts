/** @fileoverview prefer-effect-event-over-latest-ref — documentation and executable examples for `@sarj/prefer-effect-event-over-latest-ref`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_EFFECT_EVENT_OVER_LATEST_REF_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Read the latest render value with useEffectEvent instead of mirroring it into a ref from an effect.",
  rationale:
    "An effect that only copies a prop or state value into a ref, so that another effect can read the newest value without re-running, is the job React 19.2's `useEffectEvent` does natively. The mirror adds an effect, a ref and a window between commit and the mirroring effect in which the ref still holds the previous render's value.",
  remediation:
    "Replace the ref with `const read = useEffectEvent(() => value)` (or wrap the callback: `useEffectEvent(onDone)`), call it where the effects read `ref.current`, and delete the mirroring effect.",
  category: "maintainability",
  limitations: [
    "Fires on a `useEffect`, `useLayoutEffect` or `useInsertionEffect` whose body only assigns `ref.current = value` for refs created with `useRef` from `react`.",
    "Every other use of each ref must be a `.current` read lexically inside another effect callback of the same scope (including functions created there); a read in an event handler, a `useCallback`, render code, a returned ref or a write elsewhere keeps the rule silent.",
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
