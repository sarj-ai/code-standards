/** @fileoverview prefer-monotonic-for-elapsed-time — authored documentation and executable examples. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_MONOTONIC_FOR_ELAPSED_TIME_DOCUMENTATION = {
  "defaultLevel": "error",
  "summary": "Measure elapsed time with a monotonic clock rather than wall-clock timestamps.",
  "rationale": "Clock corrections can make Date.now differences jump or turn negative and can shorten or extend local polling budgets.",
  "remediation": "Use performance.now for the start, comparisons and remaining time within one elapsed-time budget. It returns fractions of a millisecond, so round a value that is shown or stored as an integer. Keep wall-clock timestamps when they are stored, displayed or otherwise part of the contract.",
  "category": "performance",
  "limitations": [
    "Checks private stable const Date.now captures read exclusively in elapsed-time subtractions. For a function-local deadline, checks a Date.now sum with a numeric literal, literal-valued const or required number parameter when it is compared in a loop test or a direct return or unlabeled break guard in the same function. Remaining-budget subtractions can accompany the comparisons. Reports once per initializer.",
    "Also checks a start kept in a const React useRef or a #private instance field. Every write must be Date.now() or an empty value (null, undefined or 0), and every read a comparison with an empty value or an elapsed-time subtraction. The elapsed time must be put in a template or JSX, or passed to a call whose result is not used, directly or through a const. A comparison made inside that call, or on React state it sets, is not seen. It abstains when that time is compared, subtracted from a budget, returned or stored, because the age of a held value may have to count time the device slept, which some monotonic clocks skip. It also abstains when the ref itself is returned, passed on or read elsewhere, and in a whole file that fakes Date through Vitest.",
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
    },
    {
      "id": "ref-start",
      "scenarioId": "ref-start",
      "title": "Detect a wall-clock start kept in a ref",
      "outcome": "match",
      "files": [
        {
          "path": "use-reply-delay.ts",
          "source": "import { useRef } from 'react'; export function useReplyDelay(show: (ms: number) => void) { const sentAt = useRef<number | null>(null); return { sent() { sentAt.current = Date.now(); }, replied() { if (sentAt.current !== null) show(Date.now() - sentAt.current); } }; }"
        }
      ],
      "focusPath": "use-reply-delay.ts",
      "expectedCount": 1,
      "public": true
    },
    {
      "id": "monotonic-ref-start",
      "scenarioId": "ref-start",
      "title": "Keep a monotonic start in the ref",
      "outcome": "no-match",
      "files": [
        {
          "path": "use-reply-delay.ts",
          "source": "import { useRef } from 'react'; export function useReplyDelay(show: (ms: number) => void) { const sentAt = useRef<number | null>(null); return { sent() { sentAt.current = performance.now(); }, replied() { if (sentAt.current !== null) show(performance.now() - sentAt.current); } }; }"
        }
      ],
      "focusPath": "use-reply-delay.ts",
      "expectedCount": 0,
      "public": true
    }
  ]
} as const satisfies RuleDocumentation;
