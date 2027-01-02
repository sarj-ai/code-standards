/** @fileoverview no-canceled-effect-guard — the documentation and executable examples of `@sarj/no-canceled-effect-guard`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_CANCELED_EFFECT_GUARD_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Require React effects whose cleanup cancels deferred or async work to reset or defer any ref guard written before that work finishes.",
  rationale:
    "Writing a `useRef` guard synchronously before scheduling a timer, animation, subscription, or async request—or inside a timer callback before an abortable async request settles—breaks when the effect's cleanup cancels that work without resetting the ref. During React Strict Mode development remounts, `<Activity>` hide/restore transitions, or dependency updates, the effect runs again, observes the latched ref, and skips the unfinished work permanently.",
  remediation:
    "Track completion with a local flag and reset the ref in the cleanup if the work has not finished, or update the guard ref only after the deferred or async work completes.",
  category: "correctness",
  limitations: [
    "Inspects `useEffect` and `useLayoutEffect` calls imported from `react` (including namespace, default, aliased, and destructured bindings) and persistent `useRef` bindings (or `RefObject`-typed parameters) declared outside the effect callback.",
    "Recognizes early-return guards, guarded `if` blocks, pre-write local aliases, and multi-ref guards, as well as cleanups that cancel timers (`clearTimeout`, `clearInterval`, `cancelAnimationFrame`, `cancelIdleCallback`), call `.abort()`, `.cancel()`, `.removeEventListener()`, `.off()`, `.unsubscribe()`, `.disconnect()`, `.unobserve()`, `.terminate()`, or `.close()`, or mutate cancellation flags read inside deferred callbacks (including through named cleanup functions and same-file helper functions).",
    "Stays silent when cleanup resets the guard ref (directly or via a local helper) to a non-skipping value, when the ref is written only after completion or inside an early-return branch that registers no cleanup, when the write enables rather than skips work, or when the cleanup does not cancel any deferred work.",
    "Tests, stories, and generated files are excluded.",
  ],
  examples: [
    {
      id: "latched-ref-with-canceled-timeout",
      scenarioId: "effect-guard-cleanup",
      title: "Setting a ref guard before a timeout that cleanup cancels leaves the effect stalled",
      outcome: "match",
      files: [
        {
          path: "src/auto-start.tsx",
          source:
            'import { useEffect, useRef, useState } from "react";\n\nexport function DelayedWelcome() {\n  const [shown, setShown] = useState(false);\n  const started = useRef(false);\n\n  useEffect(() => {\n    if (started.current) return;\n    started.current = true;\n    const timer = window.setTimeout(() => {\n      setShown(true);\n    }, 300);\n\n    return () => {\n      window.clearTimeout(timer);\n    };\n  }, []);\n\n  return <div>{shown ? "Welcome" : "Loading"}</div>;\n}',
        },
      ],
      focusPath: "src/auto-start.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "reset-ref-guard-when-canceled-before-completion",
      scenarioId: "effect-guard-cleanup",
      title: "Resetting the ref in cleanup when deferred work has not finished",
      outcome: "no-match",
      files: [
        {
          path: "src/auto-start.tsx",
          source:
            'import { useEffect, useRef, useState } from "react";\n\nexport function DelayedWelcome() {\n  const [shown, setShown] = useState(false);\n  const started = useRef(false);\n\n  useEffect(() => {\n    if (started.current) return;\n    started.current = true;\n    let done = false;\n    const timer = window.setTimeout(() => {\n      done = true;\n      setShown(true);\n    }, 300);\n\n    return () => {\n      window.clearTimeout(timer);\n      if (!done) started.current = false;\n    };\n  }, []);\n\n  return <div>{shown ? "Welcome" : "Loading"}</div>;\n}',
        },
      ],
      focusPath: "src/auto-start.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
