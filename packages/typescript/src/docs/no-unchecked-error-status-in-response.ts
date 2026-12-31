/** @fileoverview no-unchecked-error-status-in-response — the documentation and executable examples of `@sarj/no-unchecked-error-status-in-response`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNCHECKED_ERROR_STATUS_IN_RESPONSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Check that a caught error's HTTP status is a failure status before answering with it.",
  rationale: "HTTP clients can throw an error that carries status 200, for example when the reply is not valid JSON or fails validation. `errorDetails(error)?.status ?? 500` replaces only a missing status, so the handler answers 200 with an error body and the caller treats the failure as success. `Response` also throws a RangeError for a status outside 200 to 599.",
  remediation: "Put the check in one helper, such as `status >= 400 && status < 600 ? status : 500`, and use it in every handler that answers with a caught error's status.",
  category: "correctness",
  autofix: "none",
  references: ["https://fetch.spec.whatwg.org/#initialize-a-response"],
  limitations: [
    "Reports only `helper(error)?.status` with a `??` or `||` fallback of 400 or more, where `error` is the binding of a catch clause and the value is the `status` option of `Response.json`, `new Response` or their imported `NextResponse` forms. One constant for the helper's result and one for the status are followed, and so are both branches of an `instanceof` condition.",
    "The helper is not read. If its client throws only for failure replies, or the helper already checks the range, the report is a false positive.",
    "Not checked: a status read from the error itself, as in `error.status`, because a project's own error classes often hold only failure statuses; a helper that returns the status directly; other fallbacks; and errors from `.catch()` callbacks.",
    "Silent when the code reads `status`, `statusCode`, `ok` or `response` of the helper's result elsewhere or passes that result on, when the status constant has a second use, and when an `if` in the catch block passes the error to a function. Any of these can be the check.",
    "Tests and generated files are skipped.",
  ],
  examples: [
    {
      id: "checked-status",
      title: "Answer 500 when the error does not carry a failure status",
      outcome: "no-match",
      files: [{ path: "src/orders/route.ts", source: `function failureStatus(error: unknown): number {
  const status = errorDetails(error)?.status ?? 500;
  return status >= 400 && status < 600 ? status : 500;
}
export async function GET() {
  try {
    return Response.json(await loadOrders());
  } catch (error) {
    return Response.json({ error: "Could not load orders" }, { status: failureStatus(error) });
  }
}` }],
      focusPath: "src/orders/route.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unchecked-status",
      title: "A fallback for a missing status does not stop a success status",
      outcome: "match",
      files: [{ path: "src/orders/route.ts", source: `export async function GET() {
  try {
    return Response.json(await loadOrders());
  } catch (error) {
    return Response.json({ error: "Could not load orders" }, { status: errorDetails(error)?.status ?? 500 });
  }
}` }],
      focusPath: "src/orders/route.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
