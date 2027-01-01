/** @fileoverview no-json-throw-before-safe-parse — the documentation and executable examples of `@sarj/no-json-throw-before-safe-parse`. */

import type { RuleDocumentation } from "../documentation.js";

const SCHEMA = { path: "src/order-schema.ts", source: 'import { z } from "zod";\n\nexport const OrderSchema = z.object({ id: z.string() });\n' } as const;

export const NO_JSON_THROW_BEFORE_SAFE_PARSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Let broken JSON reach the failure branch of `safeParse` instead of throwing before it runs.",
  rationale:
    "`JSON.parse(text)` and `await response.json()` throw a `SyntaxError` on broken text. `safeParse` then never runs, and neither does the branch written for bad data. Unless a caller catches the error, a route answers 500 instead of its own 400.",
  remediation:
    "For a body, write `await response.json().catch(() => undefined)`. The schema then rejects `undefined`; if it accepts a missing value, check for it first. That `catch` also turns an abort or a timeout while reading the body into a failed parse, so rethrow those where they matter. For text, decode in a `try` whose `catch` takes the failure branch, or decode in the schema: `z.string().transform((text, ctx) => { try { return JSON.parse(text); } catch { ctx.addIssue({ code: \"custom\", message: \"Invalid JSON\" }); return z.NEVER; } }).pipe(OrderSchema)`.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Reports only an input decoded in the call itself, or in a `const` of the same function that only `safeParse` calls read. A body read in a `then` callback is not followed.",
    "Silent when every failure path throws, or when a `catch` in the same file receives the error. A `catch` in another file is not seen.",
    "Silent for `Schema.safeParse(…).success` read without the result, and in a private function that is passed on by name.",
    "An imported function counts as throwing by its name only, such as `fail`, `abort`, `notFound`, `redirect` or `assertRow`. Silent when the same block later throws at its end or in an `if`, because that check may be about the failure.",
    "Still reported although the error is handled: a function caught only through `useCallback`, an object method, a local wrapper or a promise awaited later, a framework error handler such as `app.onError`, and text that a helper checked before.",
    "`json()` counts as a body read unless its receiver is an import, `this`, an object literal or an instance of a class whose name doesn't end in `Request` or `Response`.",
  ],
  references: [
    "https://zod.dev/basics",
    "https://developer.mozilla.org/en-US/docs/Web/API/Request/json",
  ],
  examples: [
    {
      id: "throws-first",
      title: "Do not decode a body where its error skips the branch",
      outcome: "match",
      scenarioId: "broken-body",
      files: [SCHEMA, {
        path: "src/orders.ts",
        source: 'import { OrderSchema } from "./order-schema";\n\nexport async function POST(request: Request): Promise<Response> {\n  const order = OrderSchema.safeParse(await request.json());\n  if (!order.success) return new Response("Invalid order", { status: 400 });\n  return Response.json({ id: order.data.id });\n}\n',
      }],
      focusPath: "src/orders.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "reaches-branch",
      title: "Send a broken body to the same branch",
      outcome: "no-match",
      scenarioId: "broken-body",
      files: [SCHEMA, {
        path: "src/orders.ts",
        source: 'import { OrderSchema } from "./order-schema";\n\nexport async function POST(request: Request): Promise<Response> {\n  const order = OrderSchema.safeParse(await request.json().catch(() => undefined));\n  if (!order.success) return new Response("Invalid order", { status: 400 });\n  return Response.json({ id: order.data.id });\n}\n',
      }],
      focusPath: "src/orders.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
