// vitest: shared-module-graph
import { SCHEDULE_BEFORE_ENTER_PHASE_DOCUMENTATION } from "../../src/docs/schedule-before-enter-phase.js";
import rule from "../../src/rules/schedule-before-enter-phase.js";
import { ruleTester } from "./_tester.js";

const rules = ruleTester();

rules.run("schedule-before-enter-phase", rule, {
  valid: [
    SCHEDULE_BEFORE_ENTER_PHASE_DOCUMENTATION.examples[1].files[0].source,
    `const waitOut = Effect.fn("waitOut")(function* (wait: number, opId: string) {
      const run = yield* Run;
      yield* scheduleOnce(wait, "resumeAfterOutage", opId);
      yield* run.enter({ phase: "waiting_for_infrastructure" });
    });`,
    `const enterOnly = Effect.fn("enterOnly")(function* () {
      const run = yield* Run;
      yield* run.enter({ phase: "done" });
    });`,
    {
      code: SCHEDULE_BEFORE_ENTER_PHASE_DOCUMENTATION.examples[0].files[0].source,
      filename: "/repo/src/bug-run/lifecycle.test.ts",
    },
  ],
  invalid: [
    {
      code: SCHEDULE_BEFORE_ENTER_PHASE_DOCUMENTATION.examples[0].files[0].source,
      errors: [{ messageId: "enterBeforeSchedule" }],
    },
    {
      code: `const waitOut = Effect.fn("waitOut")(function* (wait: number, opId: string) {
        const run = yield* Run;
        yield* run.enter({ phase: "waiting_for_infrastructure" });
        yield* scheduleOnce(wait, "resumeAfterOutage", opId);
      });`,
      errors: [{ messageId: "enterBeforeSchedule" }],
    },
    {
      code: `export async function restart(report: unknown) {
        await run.enter({ phase: "new" });
        await run.scheduleOnce(0, "triage", report);
      }`,
      errors: [{ messageId: "enterBeforeSchedule" }],
    },
  ],
});
