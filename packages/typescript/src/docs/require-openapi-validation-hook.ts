/** @fileoverview require-openapi-validation-hook — the documentation and executable examples of `@sarj/require-openapi-validation-hook`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_OPENAPI_VALIDATION_HOOK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Answer invalid requests to an OpenAPI route in the error shape its contract documents.",
  rationale:
    "`@hono/zod-openapi` checks the request before the handler runs. With no hook it answers an invalid request itself: status 400 with `success: false` and a `ZodError` object in `error`. A route that documents `{ error: string }` for 400 then sends an object in `error`, and a route that documents no 400 sends an answer its clients do not know. Neither the compiler nor the handler sees this.",
  remediation:
    "Set `defaultHook` once on the outermost `OpenAPIHono`, and return the documented error from it: `new OpenAPIHono({ defaultHook: (result, c) => result.success ? undefined : c.json({ error: \"invalid request\" }, 400) })`. Before version 1.5 a mounted router does not inherit it, so set it on each router there. Pass a hook as the third argument of `openapi` where one route needs another answer.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "For a JSON body, a query or a form, reports a route only if its handler is written in the `openapi` call and reads `c.req.valid(\"json\")`, `\"query\"` or `\"form\"` from its first parameter. There, a handler passed by name and a destructured context or `c.req` are not followed. Routes passed to `openapiRoutes` are not checked.",
    "For path parameters, headers and cookies, reads the schemas in the route's `createRoute` call, which must be in the same file, directly, in a constant, in an object of routes or through a function that only forwards the route. It reports a schema that is known to refuse some value, such as a required header or a path parameter with a format or a length limit. It stays silent for plain path strings, for imported schemas, for checks it does not know, such as `refine`, and for path parameters with a pattern in the route, such as `:id{[0-9]+}`, or a route path that is not a string known in this file.",
    "The router must be a local `OpenAPIHono`, a readonly class field or a parameter typed `OpenAPIHono`. A file that creates one with options from a variable or a spread is skipped.",
    "Silent if a source file of the same package names `defaultHook`, because a parent router may hand it down. It does not check that the parent mounts this router, or that the installed version hands it down. Silent too for a router parameter if no source file of the package has `new OpenAPIHono`, a class that extends it or an import that renames it: the router then comes from another package, which may set the hook. Otherwise a hook on a parent in another package is not seen.",
    "Silent in a file that documents `success: z.literal(false)` or uses `createErrorSchema`, which describes the library's own answer, unless `error: z.string()` follows. A file that imports such a schema is still reported.",
  ],
  examples: [
    {
      id: "documented-error-shape",
      scenarioId: "invalid-report-date",
      title: "An invalid date gets the documented error",
      outcome: "no-match",
      files: [
        {
          path: "src/reports.ts",
          source: `import { createRoute, OpenAPIHono, z } from "@hono/zod-openapi";

const json = (schema: z.ZodType) => ({ description: "", content: { "application/json": { schema } } });
const reportRoute = createRoute({
  method: "get",
  path: "/report",
  request: { query: z.object({ date: z.iso.date() }) },
  responses: { 200: json(z.object({ date: z.string() })), 400: json(z.object({ error: z.string() })) },
});

const app = new OpenAPIHono({
  defaultHook: (result, c) => (result.success ? undefined : c.json({ error: "invalid request" }, 400)),
});

app.openapi(reportRoute, (c) => c.json({ date: c.req.valid("query").date }, 200));`,
        },
      ],
      focusPath: "src/reports.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "library-error-shape",
      scenarioId: "invalid-report-date",
      title: "An invalid date gets an undocumented body",
      outcome: "match",
      files: [
        {
          path: "src/reports.ts",
          source: `import { createRoute, OpenAPIHono, z } from "@hono/zod-openapi";

const json = (schema: z.ZodType) => ({ description: "", content: { "application/json": { schema } } });
const reportRoute = createRoute({
  method: "get",
  path: "/report",
  request: { query: z.object({ date: z.iso.date() }) },
  responses: { 200: json(z.object({ date: z.string() })), 400: json(z.object({ error: z.string() })) },
});

const app = new OpenAPIHono();

app.openapi(reportRoute, (c) => c.json({ date: c.req.valid("query").date }, 200));`,
        },
      ],
      focusPath: "src/reports.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
