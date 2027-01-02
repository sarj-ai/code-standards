/** @fileoverview no-success-status-for-invalid-request — the documentation and executable examples of `@sarj/no-success-status-for-invalid-request`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SUCCESS_STATUS_FOR_INVALID_REQUEST_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Answer a request that fails validation with an error status.",
  rationale:
    "A response without a status is sent with 200. A caller that checks `response.ok` then treats the refused request as done, and access logs and alerts count it as a success. The body alone says that nothing happened.",
  remediation: "Pass an error status with the answer, for example `{ status: 400 }`. Make sure that the caller reads the body of an error response if it shows the reason.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks an answer returned directly in `if (!parsed.success)`, where `parsed` is a `safeParse` or `safeParseAsync` of request data. The handler has a first parameter typed `Request` or `NextRequest`, or a Hono context. An `else` branch, a conditional expression, a destructured `success` and a handler without that type are not checked.",
    "A helper called with the request counts as request data only when its name says that it reads the body, form, JSON, query or parameters.",
    "The answer is `NextResponse.json`, `Response.json` or Hono's `c.json` with an object literal that holds `ok: false`, `success: false` or a non-empty `error`. JSON-RPC answers are skipped. A local helper that builds the response is not followed.",
    "An endpoint whose purpose is to validate input may correctly answer 200 with `success: false`. Disable the rule there.",
    "Skips files below a folder named `agent`, `mcp`, `tool`, `voice` or `webhook`, in singular or plural. A voice agent or a webhook sender may need status 200 to read the body or to stop retrying.",
  ],
  examples: [
    {
      id: "invalid-body-400",
      scenarioId: "invalid-body",
      title: "An invalid body gets status 400",
      outcome: "no-match",
      files: [{
        path: "app/api/orders/route.ts",
        source: `import { NextResponse } from "next/server";
import { OrderSchema } from "@/lib/orders";

export async function POST(request: Request) {
  const order = OrderSchema.safeParse(await request.json().catch(() => null));
  if (!order.success) return NextResponse.json({ error: "invalid_order" }, { status: 400 });
  return NextResponse.json(await createOrder(order.data));
}`,
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "invalid-body-200",
      scenarioId: "invalid-body",
      title: "An invalid body gets status 200",
      outcome: "match",
      files: [{
        path: "app/api/orders/route.ts",
        source: `import { NextResponse } from "next/server";
import { OrderSchema } from "@/lib/orders";

export async function POST(request: Request) {
  const order = OrderSchema.safeParse(await request.json().catch(() => null));
  if (!order.success) return NextResponse.json({ error: "invalid_order" });
  return NextResponse.json(await createOrder(order.data));
}`,
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
