/** @fileoverview no-async-reduce — the documentation and executable examples of `@sarj/no-async-reduce`. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_ASYNC_REDUCE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Write an async reduce as a loop with await.",
  rationale:
    "A reduce over promises is a loop in disguise. It is harder to read, it hides the wait from rules about loops, and it can't stop early: every turn still runs after the answer is known.",
  remediation:
    "Write `for...of` with `await`, keep the result in a variable, and leave with `return` or `break`. When the items don't need each other, run them together with a limit or send one request for all.",
  category: "maintainability",
  limitations: [
    "Reports `reduce` and `reduceRight` when the callback awaits its accumulator, calls `then` or `finally` on it, or puts it in a `Promise.all`, or when an async callback never reads it.",
    "An async callback that reads the accumulator as a plain value is not reported, because the `reduce` of a Node.js stream awaits it itself.",
    "The callback must be written in the call or be a local function.",
    "The plain loop for a `reduceRight` walks `items.toReversed()`.",
  ],
  examples: [
    {
      id: "chains-promises",
      title: "Each turn awaits the promise of the one before",
      outcome: "match",
      files: [{
        path: "first-failure.ts",
        source: `export async function firstFailure(
  ids: readonly string[],
  remove: (id: string) => Promise<string | null>,
): Promise<string | null> {
  return ids.reduce<Promise<string | null>>(async (previous, id) => {
    const failure = await previous;
    return failure ?? (await remove(id));
  }, Promise.resolve(null));
}
`,
      }],
      focusPath: "first-failure.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "loops-and-returns",
      title: "A loop returns at the first failure",
      outcome: "no-match",
      files: [{
        path: "first-failure.ts",
        source: `export async function firstFailure(
  ids: readonly string[],
  remove: (id: string) => Promise<string | null>,
): Promise<string | null> {
  for (const id of ids) {
    const failure = await remove(id);
    if (failure !== null) return failure;
  }
  return null;
}
`,
      }],
      focusPath: "first-failure.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
