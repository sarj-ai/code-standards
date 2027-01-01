/** @fileoverview require-openapi-body-required — the documentation and executable examples of `@sarj/require-openapi-body-required`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_OPENAPI_BODY_REQUIRED_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "State whether a validated OpenAPI request body may be absent.",
  rationale:
    "In `@hono/zod-openapi`, `request.body.required` defaults to false. A request without a body then skips the schema, and `c.req.valid('json')` or `c.req.valid('form')` returns `{}` although its type promises every field. The generated OpenAPI document also tells clients that the body is optional.",
  remediation:
    "Add `required: true` next to `content`, so a request without a body gets status 400. Write `required: false` when the body really is optional, and handle `{}`.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks `createRoute` from `@hono/zod-openapi` when the route, request, body and content are object literals or local constants. Follows a local function that only returns `createRoute({ ...route })` with other properties added. Skips a body that a spread, a computed key, a helper or another module may complete.",
    "Checks JSON and form media types with a Zod schema. The library doesn't validate other media types or plain OpenAPI schemas. Skips tests and generated files.",
    "Accepts an explicit `required: false` without checking that the handler accepts `{}`.",
  ],
  examples: [
    {
      id: "required-body",
      scenarioId: "json-body",
      title: "A request without a body gets status 400",
      outcome: "no-match",
      files: [
        {
          path: "src/routes.ts",
          source: `import { createRoute, z } from "@hono/zod-openapi";

const ImportSchema = z.object({ cursor: z.string().max(200) });

export const ImportRoute = createRoute({
  method: "post",
  path: "/imports",
  request: {
    body: { content: { "application/json": { schema: ImportSchema } }, required: true },
  },
  responses: { 202: { description: "The import was queued." } },
});`,
        },
      ],
      focusPath: "src/routes.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unstated-body",
      scenarioId: "json-body",
      title: "A request without a body skips the schema",
      outcome: "match",
      files: [
        {
          path: "src/routes.ts",
          source: `import { createRoute, z } from "@hono/zod-openapi";

const ImportSchema = z.object({ cursor: z.string().max(200) });

export const ImportRoute = createRoute({
  method: "post",
  path: "/imports",
  request: {
    body: { content: { "application/json": { schema: ImportSchema } } },
  },
  responses: { 202: { description: "The import was queued." } },
});`,
        },
      ],
      focusPath: "src/routes.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
