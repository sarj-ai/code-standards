/** @fileoverview no-throwing-parse-in-hono-handler — the documentation and executable examples of `@sarj/no-throwing-parse-in-hono-handler`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_THROWING_PARSE_IN_HONO_HANDLER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Validate request data in a Hono handler with `safeParse`.",
  rationale:
    "A Zod schema's `parse` throws when the request is invalid. Hono has no special case for `ZodError`, so the client gets status 500 for its own mistake, and the error counts as a server failure in logs and alerts.",
  remediation:
    "Use `safeParse` and return status 400 when `success` is false. If every invalid value has a good replacement, add `.catch(...)` to the schema and keep `parse`.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks `parse` and `parseAsync` on `c.req.json()`, `parseBody()`, `formData()`, `query()`, `queries()`, `param()` and `header()`, directly, in an object literal or through a constant. `c` must be the context of a handler on a local `Hono` or `OpenAPIHono` router, or a parameter typed `Context` in a function declared to return `Response`.",
    "The schema is a local Zod schema or an imported name that ends in `Schema` or starts with `Z` and a capital. A local schema that accepts every value the client can send is not reported, such as one with `.catch(...)` or a query object with only optional strings. An imported schema is assumed to reject something. Schemas built with the `z` that `@hono/zod-openapi` exports are not followed.",
    "Skips a parse inside a `try` with a `catch`, and files that test for `ZodError`. An `onError` handler in another file that turns `ZodError` into status 400 is not seen; disable the rule for that app.",
  ],
  examples: [
    {
      id: "safe-query",
      scenarioId: "query",
      title: "An invalid query gets status 400",
      outcome: "no-match",
      files: [
        {
          path: "src/routes.ts",
          source: `import { Hono } from "hono";
import { z } from "zod";

const QuerySchema = z.object({ name: z.string().max(100).optional() });
const app = new Hono();

app.get("/events", async (c) => {
  const query = QuerySchema.safeParse(c.req.query());
  if (!query.success) return c.json({ error: "Invalid query" }, 400);
  return c.json(await listEvents(query.data));
});`,
        },
      ],
      focusPath: "src/routes.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "throwing-query",
      scenarioId: "query",
      title: "An invalid query gets status 500",
      outcome: "match",
      files: [
        {
          path: "src/routes.ts",
          source: `import { Hono } from "hono";
import { z } from "zod";

const QuerySchema = z.object({ name: z.string().max(100).optional() });
const app = new Hono();

app.get("/events", async (c) => {
  const query = QuerySchema.parse(c.req.query());
  return c.json(await listEvents(query));
});`,
        },
      ],
      focusPath: "src/routes.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
