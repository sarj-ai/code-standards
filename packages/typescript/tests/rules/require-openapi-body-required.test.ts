import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-openapi-body-required.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const IMPORT = 'import { createRoute } from "@hono/zod-openapi";\n';
const JSON_CONTENT = 'content: { "application/json": { schema: ImportSchema } }';
const withBody = (body: string): string => `${IMPORT}createRoute({ method: "post", path: "/x", request: { body: ${body} }, responses });`;
const report = { messageId: "stateRequired" as const };

ruleTester().run("require-openapi-body-required", rule, withDefaults({ filename: "src/routes.ts" }, {
  valid: [
    { name: "a required body", code: withBody(`{ ${JSON_CONTENT}, required: true }`) },
    { name: "a body stated to be optional", code: withBody(`{ required: false, ${JSON_CONTENT} }`) },
    { name: "a flag passed in by the caller", code: withBody(`{ ${JSON_CONTENT}, required }`) },
    { name: "a quoted flag", code: withBody(`{ ${JSON_CONTENT}, "required": true }`) },
    { name: "a spread that may set the flag", code: withBody(`{ ...defaults, ${JSON_CONTENT} }`) },
    { name: "a computed key that may set the flag", code: withBody(`{ ${JSON_CONTENT}, [flag]: true }`) },
    { name: "a body from a helper", code: withBody("jsonBody(ImportSchema)") },
    { name: "a body from another module", code: `import { Body } from "./bodies.js";\n${withBody("Body")}` },
    { name: "content from a helper", code: withBody("{ content: jsonContent(ImportSchema) }") },
    { name: "a constant that gets the flag later", code: `${IMPORT}const body = { ${JSON_CONTENT} }; body.required = true; createRoute({ request: { body } });` },
    { name: "a request replaced by a later spread", code: `${IMPORT}createRoute({ request: { body: { ${JSON_CONTENT} } }, ...overrides });` },
    { name: "a body replaced by a later spread", code: `${IMPORT}createRoute({ request: { body: { ${JSON_CONTENT} }, ...overrides } });` },
    { name: "a media type the library only documents", code: withBody('{ content: { "text/csv": { schema: CsvSchema } } }') },
    { name: "a media type that only starts like JSON", code: withBody('{ content: { "application/jsonl": { schema: LinesSchema } } }') },
    { name: "a plain OpenAPI schema is not run", code: withBody('{ content: { "application/json": { schema: { type: "object" } } } }') },
    { name: "a route without a body", code: `${IMPORT}createRoute({ request: { query: ReportQuerySchema }, responses });` },
    { name: "response content has no flag", code: `${IMPORT}createRoute({ responses: { 200: { ${JSON_CONTENT} } } });` },
    { name: "the same call from another library", code: `import { createRoute } from "other-router"; createRoute({ request: { body: { ${JSON_CONTENT} } } });` },
    { name: "a shadowed import", code: `${IMPORT}function make(createRoute: Factory) { createRoute({ request: { body: { ${JSON_CONTENT} } } }); }` },
    { name: "a local function that sets the request itself", code: `${IMPORT}function make(route: Route) { return createRoute({ ...route, request: strict(route) }); }\nmake({ request: { body: { ${JSON_CONTENT} } } });` },
    { name: "a local function that adds other defaults last", code: `${IMPORT}function make(route: Route) { return createRoute({ ...route, ...defaults }); }\nmake({ request: { body: { ${JSON_CONTENT} } } });` },
    { name: "a local function that changes the route first", code: `${IMPORT}function make(route: Route) { route.request.body.required = true; return createRoute({ ...route }); }\nmake({ request: { body: { ${JSON_CONTENT} } } });` },
    { name: "a local function that makes something else", code: `${IMPORT}function make(route: Route) { return describeRoute({ ...route }); }\nmake({ request: { body: { ${JSON_CONTENT} } } });` },
    { name: "a test route", filename: "src/routes.test.ts", code: withBody(`{ ${JSON_CONTENT} }`) },
  ],
  invalid: [
    { name: "a JSON body", code: withBody(`{ ${JSON_CONTENT} }`), errors: [report] },
    { name: "a described body", code: withBody(`{ description: "The import.", ${JSON_CONTENT} }`), errors: [report] },
    { name: "a URL-encoded form", code: withBody('{ content: { "application/x-www-form-urlencoded": { schema: FormSchema } } }'), errors: [report] },
    { name: "a multipart form", code: withBody('{ content: { "multipart/form-data": { schema: FormSchema } } }'), errors: [report] },
    { name: "a vendor JSON type with a charset", code: withBody('{ content: { "application/problem+json; charset=utf-8": { schema: ImportSchema } } }'), errors: [report] },
    { name: "an inline schema beside a documented media type", code: withBody('{ content: { "text/csv": { schema: CsvSchema }, "application/json": { schema: z.object({ id: z.string() }) } } }'), errors: [report] },
    { name: "an aliased import", code: `import { createRoute as route } from "@hono/zod-openapi"; route({ request: { body: { ${JSON_CONTENT} } } });`, errors: [report] },
    { name: "a namespace import", code: `import * as openapi from "@hono/zod-openapi"; openapi.createRoute({ request: { body: { ${JSON_CONTENT} } } });`, errors: [report] },
    { name: "a route returned by a local factory", code: `${IMPORT}function webhook(path: string) { return createRoute({ path, request: { body: { ${JSON_CONTENT} } }, responses }); }`, errors: [report] },
    {
      name: "a local function that adds tags to each route",
      code: `${IMPORT}function adminRoute<const R extends RouteConfig>(route: R) { return createRoute({ ...route, tags: ["Admin"] }); }\nadminRoute({ request: { body: { ${JSON_CONTENT} } } });\nconst request = { body: { ${JSON_CONTENT} } } as const;\nadminRoute({ request });`,
      errors: [{ ...report, line: 3 }, { ...report, line: 4 }],
    },
    { name: "an earlier spread cannot replace the body", code: `${IMPORT}createRoute({ ...defaults, request: { ...shared, body: { ${JSON_CONTENT} } } });`, errors: [report] },
    {
      name: "one constant shared by two routes",
      code: `${IMPORT}const body = { ${JSON_CONTENT} } as const;\ncreateRoute({ path: "/a", request: { body } });\ncreateRoute({ path: "/b", request: { body } });`,
      errors: [{ ...report, line: 2 }],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-openapi-body-required"])).resolves.toBeGreaterThan(0);
});
