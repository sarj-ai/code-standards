/** @fileoverview no-unchecked-error-status-in-response — the documentation and executable examples of `@sarj/no-unchecked-error-status-in-response`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNCHECKED_ERROR_STATUS_IN_RESPONSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Answer with an error's HTTP status only when it is a failure status, and not with the status that a provider gave to this server's own key.",
  rationale: "HTTP clients can throw an error that carries status 200, for example when the reply is not valid JSON or fails validation. `errorDetails(error)?.status ?? 500` replaces only a missing status, so the handler answers 200 with an error body and the caller treats the failure as success. `Response` also throws a RangeError for a status outside 200 to 599. A provider's refusal is also not about the caller when the request carried this server's key: a revoked key becomes the caller's 401, so the client signs the user out, and a server fault is counted among the client errors.",
  remediation: "Put the check in one helper, such as `status >= 400 && status < 600 ? status : 500`, and use it in every handler that answers with a caught error's status. For a provider's refusal, answer 502 (503 for a limit), and pass on only the statuses you list.",
  category: "correctness",
  autofix: "none",
  references: ["https://fetch.spec.whatwg.org/#initialize-a-response"],
  limitations: [
    "Reports only `helper(error)?.status` with a `??` or `||` fallback of 400 or more, where `error` is the binding of a catch clause and the value is the `status` option of `Response.json`, `new Response` or their imported `NextResponse` forms. One constant for the helper's result and one for the status are followed, and so are both branches of an `instanceof` condition.",
    "The helper is not read. If its client throws only for failure replies, or the helper already checks the range, the report is a false positive.",
    "Not checked: a status read from the error itself, as in `error.status`, because a project's own error classes often hold only failure statuses; a helper that returns the status directly; other fallbacks; and errors from `.catch()` callbacks.",
    "Silent when the code reads `status`, `statusCode`, `ok` or `response` of the helper's result elsewhere or passes that result on, when the status constant has a second use, and when an `if` in the catch block passes the error to a function. Any of these can be the check.",
    "A provider's status is reported only when the response variable holds nothing but awaited global `fetch` calls of the same function, each with a visible credential of this server: a header such as `Authorization` or `x-api-key` in an object literal, a const or `new Headers`, or a query parameter such as `?key=` in a template. The answer must be an object literal, or `JSON.stringify` of one, that only a failure check such as `!response.ok` or `status >= 400` leads to. `Response`, imported `NextResponse` and the `json` method of a Hono context are checked.",
    "A credential counts as this server's when it comes from `env`, an import, a module variable, or a call whose name or argument names a setting, as in `readEnv(\"API_KEY\")`. Values from parameters, cookies, headers, sessions, other replies and unclear helpers are silent, and so are headers that are added to an object later.",
    "Silent when code before or in the answer compares the provider's status with a particular failure status, looks it up, destructures the response, or passes the response or its status to a function. Logging, a thrown error, and a function in the same file that only reads the body do not count. Relays of the provider's body are silent.",
    "If the provider's refusal can only be about the caller's input, or the code reads the provider's error code from the body instead of the status, the report is a false positive; list the statuses that you pass on.",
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
    {
      id: "provider-refusal-mapped",
      scenarioId: "provider-refusal",
      title: "Answer 502 when the provider refuses this server's key",
      outcome: "no-match",
      files: [{ path: "src/rates/route.ts", source: `export async function GET() {
  const upstream = await fetch("https://api.example.com/rates", {
    headers: { Authorization: \`Bearer \${process.env.RATES_API_KEY}\` },
  });
  if (!upstream.ok) {
    return Response.json({ error: "Could not load rates" }, { status: upstream.status === 404 ? 404 : 502 });
  }
  return Response.json(await upstream.json());
}` }],
      focusPath: "src/rates/route.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "provider-refusal-repeated",
      scenarioId: "provider-refusal",
      title: "A revoked server key reaches the caller as their own 401",
      outcome: "match",
      files: [{ path: "src/rates/route.ts", source: `export async function GET() {
  const upstream = await fetch("https://api.example.com/rates", {
    headers: { Authorization: \`Bearer \${process.env.RATES_API_KEY}\` },
  });
  if (!upstream.ok) {
    return Response.json({ error: "Could not load rates" }, { status: upstream.status });
  }
  return Response.json(await upstream.json());
}` }],
      focusPath: "src/rates/route.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
