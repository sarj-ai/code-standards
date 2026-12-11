/** @fileoverview schedule-before-enter-phase — document why a run step schedules its exit before entering a waiting phase. */

import type { RuleDocumentation } from "../documentation.js";

const FOCUS = "src/bug-run/lifecycle.ts";

export const SCHEDULE_BEFORE_ENTER_PHASE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Schedule a run step's exit before calling run.enter(...).",
  rationale:
    "If a process resets after run.enter(...) writes a waiting phase but before the follow-up step is scheduled, the run remains stuck in that phase with nothing queued to advance it.",
  remediation:
    "Call run.scheduleOnce(...) or run.schedule(...) before run.enter(...) so every entered waiting phase already has its exit step queued.",
  category: "correctness",
  limitations: [
    "Checks top-level declarations in non-test, non-generated files for a run.enter(...) call that precedes the first run.schedule(...), run.scheduleOnce(...), or scheduleOnce(...) call in source order.",
    "Abstains on declarations with no schedule call at all, indirect scheduling helpers whose names differ from run.schedule/scheduleOnce, and receiver names other than run.",
  ],
  examples: [
    {
      id: "enter-before-schedule",
      title: "Entering a phase before scheduling the follow-up step can wedge the run on reset",
      outcome: "match",
      files: [
        {
          path: FOCUS,
          source: `const startTriage = Effect.fn("startTriage")(function* (report: Report) {
  const run = yield* Run;
  yield* run.enter({ phase: "new" }, { trigger: "retry" });
  yield* reporting.showStatus();
  yield* run.schedule(0, "triage", report);
});
`,
        },
      ],
      focusPath: FOCUS,
      expectedCount: 1,
      public: true,
    },
    {
      id: "schedule-before-enter",
      title: "Scheduling the exit step before entering the phase keeps resets recoverable",
      outcome: "no-match",
      files: [
        {
          path: FOCUS,
          source: `const startTriage = Effect.fn("startTriage")(function* (report: Report) {
  const run = yield* Run;
  yield* run.scheduleOnce(0, "triage", report);
  yield* run.enter({ phase: "new" }, { trigger: "retry" });
});
`,
        },
      ],
      focusPath: FOCUS,
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
