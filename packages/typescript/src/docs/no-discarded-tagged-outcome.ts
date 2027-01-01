/** @fileoverview no-discarded-tagged-outcome — authored documentation and executable examples. */

import type { RuleDocumentation } from "../documentation.js";

const ORDERS_CLIENT = `export async function deleteOrder(id: string): Promise<boolean> {
  try {
    const response = await fetch(\`/api/orders/\${id}\`, { method: "DELETE" });
    return response.ok;
  } catch {
    return false;
  }
}
`;

export const NO_DISCARDED_TAGGED_OUTCOME_DOCUMENTATION = {
  "defaultLevel": "error",
  "summary": "Consume a closed tagged success or failure outcome, or the Response of a changing request, instead of discarding it.",
  "rationale": "A returned failure channel cannot protect a caller that discards the whole outcome; awaiting a promise alone does not inspect its result. `fetch` is the common case: it resolves on 4xx and 5xx, so code that sends a change and ignores the Response reports success for a request the server refused, and its catch never runs.",
  "remediation": "Capture or return the outcome and handle its declared failure variant. For a request, await the Response in a `try` and handle `!response.ok`. For a request helper, keep its answer and show the failure. Keep ordinary side-effect calls and throwing APIs unchanged.",
  "category": "correctness",
  "limitations": [
    "Files with direct eval or Function references abstain because source-visible static bindings cannot establish their runtime return contracts.",
    "Checks discarded calls to source-visible functions with explicit closed two-record outcome return contracts, following bounded local aliases and interfaces. Boolean ok/success tags and conventional success/error, success/failure, accepted/rejected string pairs are recognized.",
    "Awaited Promise outcomes are checked; unawaited promises retain their existing floating-promise owner. Imported functions, unresolved or inferred return types, overloaded functions, arbitrary tagged data, open unions and dynamic method calls abstain. No control flow or variable is synthesized.",
    "For requests, only a visible POST, PUT, PATCH or DELETE counts, sent with the global `fetch` or a helper in the same file that only forwards to it. It is reported when awaited as a whole statement, also with a `.catch` that handles only the network failure, or followed by `.then` with a visible function that takes no parameter. Service bindings and inits that can't be read abstain.",
    "A helper of the same package, also an imported one, is followed to its one request. Its discarded answer is reported when it is awaited as a whole statement, the function calls something afterwards, and the helper gives a refusal back as `false`, `null`, `undefined`, `response.ok`, `{ ok: false }` or `{ success: false }`. A helper stays silent when it may throw, sends two requests, awaits something else first, or calls anything after the request but the console, a logger and functions that only read the answer: it may have told the user.",
    "Telemetry that is awaited before navigation or other work looks like any other change and is reported. Put it in a `try` with an empty `catch`, or don't await it.",
    "Clients that are class instances, and helpers that try again in a loop and then return `false`, aren't followed.",
    "`void helper()` and a helper call without `await` aren't followed.",
    "`helper().then(() => next())` isn't followed.",
    "An answer that is kept in a variable nobody reads isn't reported.",
    "Best-effort requests stay silent: `keepalive`, `no-cors`, no `await`, a `.catch` directly on the request whose handler is empty, only returns a literal, or is an imported `noop`, `ignore…` or `swallow…`, an empty `.then` step, a later `.catch(() => {})` in the chain, or a `try` whose `catch` is empty or holds only a comment. Code that proves the effect in another way, such as reading the state back, is still reported. Test files and end-to-end tools are skipped."
  ],
  "examples": [
    {
      "id": "declared-contract",
      "title": "Preserve the declared boundary",
      "outcome": "no-match",
      "files": [
        {
          "path": "app.ts",
          "source": "type Outcome = { ok: true; value: string } | { ok: false; error: string }; function save(): Outcome { return { ok: true, value: 'saved' }; } const result = save(); if (!result.ok) report(result.error);"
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
          "source": "type Outcome = { ok: true; value: string } | { ok: false; error: string }; function save(): Outcome { return { ok: true, value: 'saved' }; } save();"
        }
      ],
      "focusPath": "app.ts",
      "expectedCount": 1,
      "public": true
    },
    {
      "id": "refused-delete",
      "title": "A refused delete still clears the row",
      "scenarioId": "delete-request",
      "outcome": "match",
      "files": [
        {
          "path": "src/delete-order.ts",
          "source": `export async function deleteOrder(id: string, reload: () => void) {
  await fetch(\`/api/orders/\${id}\`, { method: "DELETE" });
  reload();
}
`
        }
      ],
      "focusPath": "src/delete-order.ts",
      "expectedCount": 1,
      "public": true
    },
    {
      "id": "checked-delete",
      "title": "The caller hears that the delete was refused",
      "scenarioId": "delete-request",
      "outcome": "no-match",
      "files": [
        {
          "path": "src/delete-order.ts",
          "source": `export async function deleteOrder(id: string, reload: () => void) {
  const response = await fetch(\`/api/orders/\${id}\`, { method: "DELETE" });
  if (!response.ok) throw new Error(\`Could not delete the order (\${response.status})\`);
  reload();
}
`
        }
      ],
      "focusPath": "src/delete-order.ts",
      "expectedCount": 0,
      "public": true
    },
    {
      "id": "refused-helper",
      "title": "The helper says no, and the row disappears anyway",
      "scenarioId": "helper-request",
      "outcome": "match",
      "files": [
        {
          "path": "src/orders-client.ts",
          "source": ORDERS_CLIENT
        },
        {
          "path": "src/remove-order.ts",
          "source": `import { deleteOrder } from "./orders-client";

export async function removeOrder(id: string, hideRow: () => void) {
  await deleteOrder(id);
  hideRow();
}
`
        }
      ],
      "focusPath": "src/remove-order.ts",
      "expectedCount": 1,
      "public": true
    },
    {
      "id": "checked-helper",
      "title": "The row stays and the failure is shown",
      "scenarioId": "helper-request",
      "outcome": "no-match",
      "files": [
        {
          "path": "src/orders-client.ts",
          "source": ORDERS_CLIENT
        },
        {
          "path": "src/remove-order.ts",
          "source": `import { deleteOrder } from "./orders-client";

export async function removeOrder(id: string, hideRow: () => void, showError: (text: string) => void) {
  const deleted = await deleteOrder(id);
  if (deleted) hideRow();
  else showError("The order was not deleted. Try again.");
}
`
        }
      ],
      "focusPath": "src/remove-order.ts",
      "expectedCount": 0,
      "public": true
    }
  ]
} as const satisfies RuleDocumentation;
