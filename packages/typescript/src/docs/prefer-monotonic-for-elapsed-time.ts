/** @fileoverview prefer-monotonic-for-elapsed-time — authored documentation and executable examples. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_MONOTONIC_FOR_ELAPSED_TIME_DOCUMENTATION = {
  "defaultLevel": "error",
  "summary": "Measure elapsed time with a monotonic clock rather than wall-clock timestamps.",
  "rationale": "Clock corrections can make Date.now differences jump or turn negative and can shorten or extend local polling budgets.",
  "remediation": "Use performance.now for the start, comparisons and remaining time within one elapsed-time budget. Keep wall-clock timestamps when they are stored, displayed or otherwise part of the contract.",
  "category": "performance",
  "limitations": [
    "Checks private stable const Date.now captures read exclusively in elapsed-time subtractions. For a function-local deadline, checks a Date.now sum with a numeric literal, literal-valued const or required number parameter when it is compared in a loop test or a direct return or unlabeled break guard in the same function. Remaining-budget subtractions can accompany the comparisons. Reports once per initializer.",
    "Absolute timestamps, escaped or exported captures, mutable bindings, dynamic clocks, shadowed Date and visible runtime mutation abstain. Clock units and the surrounding failure behavior require review; no automatic fix.",
    "Skips captures directly inside Vitest it or test callbacks when the file calls useFakeTimers on the Vitest import with Date in the inline toFake array or with the default list of timers."
  ],
  "examples": [
    {
      "id": "declared-contract",
      "title": "Preserve the declared boundary",
      "outcome": "no-match",
      "files": [
        {
          "path": "app.ts",
          "source": "const start = performance.now(); consume(performance.now() - start);"
        }
      ],
      "focusPath": "app.ts",
      "expectedCount": 0,
      "public": true
    },
    {
      "id": "demonstrated-gap",
      "title": "Detect the demonstrated gap",
      "outcome": "match",
      "files": [
        {
          "path": "app.ts",
          "source": "const start = Date.now(); consume(Date.now() - start);"
        }
      ],
      "focusPath": "app.ts",
      "expectedCount": 1,
      "public": true
    },
    {
      "id": "polling-deadline",
      "scenarioId": "polling-deadline",
      "title": "Detect a polling deadline based on the wall clock",
      "outcome": "match",
      "files": [
        {
          "path": "app.ts",
          "source": "async function poll(timeoutMs: number) { const deadline = Date.now() + timeoutMs; while (Date.now() < deadline) { if (await isReady()) return true; await wait(); } return false; }"
        }
      ],
      "focusPath": "app.ts",
      "expectedCount": 1,
      "public": true
    },
    {
      "id": "monotonic-polling-deadline",
      "scenarioId": "polling-deadline",
      "title": "Use elapsed time to bound a polling loop",
      "outcome": "no-match",
      "files": [
        {
          "path": "app.ts",
          "source": "async function poll(timeoutMs: number) { const deadline = performance.now() + timeoutMs; while (performance.now() < deadline) { if (await isReady()) return true; await wait(); } return false; }"
        }
      ],
      "focusPath": "app.ts",
      "expectedCount": 0,
      "public": true
    }
  ]
} as const satisfies RuleDocumentation;
