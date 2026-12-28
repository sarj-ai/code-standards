/** @fileoverview no-hand-rolled-sleep — the documentation and executable examples of `@sarj/no-hand-rolled-sleep`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_HAND_ROLLED_SLEEP_DOCUMENTATION = {
  summary: "Disallow uncancellable promisified timers and timeout arms.",
  rationale:
    "A timer that outlives an aborted operation or a lost promise race retains work and can keep the process alive until it fires.",
  remediation:
    "Use `node:timers/promises` with an abort signal for Node delays. For a rejecting deadline, pass `AbortSignal.timeout(...)` to an operation that supports cancellation. For a resolving race, keep the fallback and timer handle, await the race in `try`, and call `clearTimeout` in `finally` on success or failure. This clears the timer without cancelling the underlying work.",
  category: "correctness",
  limitations: [
    "Skips tests, scripts without a Node shebang or runtime `node:` import, generated files and explicit path exemptions. Client markers skip ordinary sleeps by default. Race checks apply in both client and server modules.",
    "The resolving Promise.race check follows inline timers and single-use constants, including a read inside a local function declaration called once. It reports timers that resolve with no value, a primitive literal, global undefined or an empty array. Other values may trigger work when the promise adopts them. The ordinary Node sleep check applies independently.",
  ],
  examples: [
    {
      id: "uncleared-fallback",
      scenarioId: "resolving-race",
      title: "The fallback timer survives a fast result or rejection",
      outcome: "match",
      files: [{
        path: "src/lib/fallback.ts",
        source: `export async function ready(work: Promise<boolean>) {
  return await Promise.race([
    work,
    new Promise<boolean>(resolve => { setTimeout(resolve, 500, false); }),
  ]);
}`,
      }],
      focusPath: "src/lib/fallback.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "cleared-fallback",
      scenarioId: "resolving-race",
      title: "Clear the losing timer and preserve the fallback value",
      outcome: "no-match",
      files: [{
        path: "src/lib/fallback.ts",
        source: `export async function ready(work: Promise<boolean>) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      work,
      new Promise<boolean>(resolve => { timer = setTimeout(resolve, 500, false); }),
    ]);
  } finally {
    clearTimeout(timer);
  }
}`,
      }],
      focusPath: "src/lib/fallback.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "cancellable-node-timer",
      title: "A standard-library timer accepts an abort signal",
      outcome: "no-match",
      files: [{
        path: "src/lib/queue.ts",
        source: "import { setTimeout as sleep } from \"node:timers/promises\";\nawait sleep(500, undefined, { signal });",
      }],
      focusPath: "src/lib/queue.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "uncancellable-sleep",
      title: "A Promise wraps a timer without cancellation",
      outcome: "match",
      files: [{ path: "src/lib/queue.ts", source: "await new Promise((resolve) => setTimeout(resolve, 500));" }],
      focusPath: "src/lib/queue.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
