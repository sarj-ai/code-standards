/** @fileoverview no-unbounded-promise-all-fanout — the documentation and executable examples of `@sarj/no-unbounded-promise-all-fanout`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNBOUNDED_PROMISE_ALL_FANOUT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Bound concurrency on Promise.all(items.map(...)) fanout instead of launching unbounded parallel work.",
  rationale:
    "Calling `Promise.all(items.map(...))` over a dynamic collection launches one concurrent task per item without a ceiling, risking rate-limit exhaustion, connection pool starvation, and memory spikes under large inputs.",
  remediation:
    "Wrap the mapped callback in a concurrency limiter (such as `p-limit` or a semaphore), or iterate over fixed-size chunks and await `Promise.all(chunk.map(...))` sequentially.",
  category: "performance",
  limitations: [
    "Flags `Promise.all(expr.map(...))` and `Promise.allSettled(expr.map(...))` on dynamic collections.",
    "Statically small literal arrays (10 elements or fewer), `.slice(...)` windows, explicit chunked loops (`for (const chunk of chunks)`), callbacks wrapped in a concurrency limiter/semaphore, test files, and generated files are excluded.",
  ],
  examples: [
    {
      id: "unbounded-promise-all-before",
      scenarioId: "unbounded-promise-all",
      title: "Unbounded Promise.all fanout over dynamic IDs",
      outcome: "match",
      files: [
        {
          path: "src/users.ts",
          source:
            "export async function loadUsers(userIds: readonly string[], fetchUser: (id: string) => Promise<string>): Promise<string[]> {\n" +
            "  return Promise.all(userIds.map(async (id) => fetchUser(id)));\n" +
            "}\n",
        },
      ],
      focusPath: "src/users.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "unbounded-promise-all-after",
      scenarioId: "unbounded-promise-all",
      title: "Concurrency-limited Promise.all fanout",
      outcome: "no-match",
      files: [
        {
          path: "src/users.ts",
          source:
            "export async function loadUsers(\n" +
            "  userIds: readonly string[],\n" +
            "  fetchUser: (id: string) => Promise<string>,\n" +
            "  limit: <T>(fn: () => Promise<T>) => Promise<T>,\n" +
            "): Promise<string[]> {\n" +
            "  return Promise.all(userIds.map((id) => limit(() => fetchUser(id))));\n" +
            "}\n",
        },
      ],
      focusPath: "src/users.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
