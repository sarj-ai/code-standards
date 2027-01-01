import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-fastify-body-limit-unit.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const withFastify = (body: string): string =>
  `import fastify from "fastify";\n${body}`;
const withServer = (body: string): string =>
  withFastify(`const app = fastify();\n${body}`);
const report = { messageId: "nameBytes" as const };

ruleTester().run(
  "require-fastify-body-limit-unit",
  rule,
  withDefaults(
    { filename: "src/server.ts" },
    {
      valid: [
        {
          name: "same key in an unrelated options object",
          code: withFastify("makeOtherServer({ bodyLimit: 4096 });"),
        },
        {
          name: "an unrelated method with a shadowed Fastify binding",
          code: withFastify(
            "function configure(fastify: Handler) { fastify({ bodyLimit: 4096 }); }",
          ),
        },
        {
          name: "same route method on an unrelated server",
          code: withServer(
            "other.post('/upload', { bodyLimit: 4096 }, handler);",
          ),
        },
        {
          name: "a local type shadows the imported Fastify type",
          code: `import type { FastifyInstance } from "fastify";
function configure() {
  type FastifyInstance = OtherServer;
  const app: FastifyInstance = other;
  app.post("/upload", { bodyLimit: 4096 }, handler);
}`,
        },
        {
          name: "a route scope from another server",
          code: withServer(
            "other.register(scope => { scope.post('/upload', { bodyLimit: 4096 }, handler); });",
          ),
        },
        {
          name: "a byte-named value",
          code: withServer(
            "const maxUploadBytes = 4096; app.post('/upload', { bodyLimit: maxUploadBytes }, handler);",
          ),
        },
        {
          name: "a value with an explicit byte type",
          code: withFastify(
            "type Bytes = number; const limit: Bytes = 4096; fastify({ bodyLimit: limit });",
          ),
        },
        {
          name: "a qualified byte type",
          code: withFastify(
            "declare namespace units { type Bytes = number; } const limit: units.Bytes = 4096; fastify({ bodyLimit: limit });",
          ),
        },
        {
          name: "a generic byte quantity",
          code: withFastify(
            "type Quantity<Unit> = number & { readonly unit: Unit }; const limit = 4096 as Quantity<'bytes'>; fastify({ bodyLimit: limit });",
          ),
        },
        {
          name: "JavaScript can name the unit in JSDoc",
          filename: "src/server.js",
          code: withFastify(
            "/** @type {Bytes} */ const limit = 4096; fastify({ bodyLimit: limit });",
          ),
        },
        {
          name: "an asserted byte type",
          code: withFastify(
            "type Bytes = number; fastify({ bodyLimit: 4096 as Bytes });",
          ),
        },
        {
          name: "an alias for a byte-named value",
          code: withFastify(
            "const UPLOAD_BYTES = 4096; const bodyLimit = UPLOAD_BYTES; fastify({ bodyLimit });",
          ),
        },
        {
          name: "byte units expressed as octets",
          code: withFastify(
            "const CAP_OCTETS = 4096; fastify({ bodyLimit: CAP_OCTETS });",
          ),
        },
        {
          name: "a row count and a separately named byte cap share a static source",
          code: withServer(
            "const batch = 4096; readRows({ limit: batch }); const importBytes = batch; app.put('/import', { bodyLimit: importBytes }, handler);",
          ),
        },
        {
          name: "properties on the imported server are not options at registration",
          code: withServer("app.register(plugin, { bodyLimit: 4096 });"),
        },
        {
          name: "runtime configuration",
          code: withFastify(
            "const limit = config.payloadLimit; fastify({ bodyLimit: limit });",
          ),
        },
        {
          name: "options may be overwritten by a trailing spread",
          code: withFastify("fastify({ bodyLimit: 4096, ...defaults });"),
        },
        {
          name: "options may be overwritten by a computed key",
          code: withFastify(
            "fastify({ bodyLimit: 4096, [key]: BODY_LIMIT_BYTES });",
          ),
        },
        {
          name: "options may have been mutated",
          code: withServer(
            "const options = { bodyLimit: 4096 }; options.bodyLimit = BODY_LIMIT_BYTES; app.post('/upload', options, handler);",
          ),
        },
        {
          name: "options may have escaped",
          code: withServer(
            "const options = { bodyLimit: 4096 }; applyLimits(options); app.post('/upload', options, handler);",
          ),
        },
        {
          name: "exported options may be mutable outside the module",
          code: withServer(
            "export const options = { bodyLimit: 4096 }; app.post('/upload', options, handler);",
          ),
        },
        {
          name: "test limits",
          filename: "src/server.test.ts",
          code: withFastify("fastify({ bodyLimit: 4096 });"),
        },
      ],
      invalid: [
        {
          name: "static factory cap",
          code: withFastify("fastify({ bodyLimit: 4096 });"),
          errors: [report],
        },
        {
          name: "a plain number annotation",
          code: withFastify(
            "const limit: number = 4096; fastify({ bodyLimit: limit });",
          ),
          errors: [report],
        },
        {
          name: "a const assertion leaves the unit implicit",
          code: withFastify("fastify({ bodyLimit: 4096 as const });"),
          errors: [report],
        },
        {
          name: "one constant used in three Fastify options",
          code: withServer(`const uploadLimit = 4 * 1024;
app.post("/upload", { bodyLimit: uploadLimit }, handler);
app.put("/upload", { bodyLimit: uploadLimit }, handler);
app.addContentTypeParser("application/octet-stream", { parseAs: "buffer", bodyLimit: uploadLimit }, parser);`),
          errors: [{ ...report, line: 3, column: 7 }],
        },
        {
          name: "two independent constants for two routes",
          code: withServer(`const uploadLimit = 4 * 1024;
const importLimit = 8 * 1024;
app.post("/upload", { bodyLimit: uploadLimit }, handler);
app.put("/import", { bodyLimit: importLimit }, handler);`),
          errors: [
            { ...report, line: 3 },
            { ...report, line: 4 },
          ],
        },
        {
          name: "module namespace and quoted key",
          code: 'import * as server from "fastify"; server.default({ "bodyLimit": 4096 });',
          errors: [report],
        },
        {
          name: "a default import aliased by an import specifier",
          code: 'import { default as makeServer } from "fastify"; makeServer({ bodyLimit: 4096 });',
          errors: [report],
        },
        {
          name: "directly imported type alias and options variable",
          code: `import type { FastifyInstance as Server } from "fastify";
function mount(app: Server) {
  const options = { bodyLimit: 4096 };
  app.post("/upload", options, handler);
  app.put("/upload", options, handler);
}`,
          errors: [{ ...report, line: 3 }],
        },
        {
          name: "inline plugin registration and shared options",
          code: withServer(`app.register(scope => {
  const options = { bodyLimit: 4096 };
  scope.post("/upload", options, handler);
  scope.put("/upload", options, handler);
});`),
          errors: [{ ...report, line: 4 }],
        },
        {
          name: "route object and known computed key after a spread",
          code: withServer(
            "const capKey = 'bodyLimit'; app.route({ ...defaults, [capKey]: 4096, method: 'PUT', url: '/upload', handler });",
          ),
          errors: [report],
        },
        {
          name: "the last regular property sets the limit",
          code: withFastify("fastify({ [maybeKey]: other, bodyLimit: 4096 });"),
          errors: [report],
        },
        {
          name: "a chain of numeric local aliases",
          code: withFastify(`const uploadLimit = 4096;
const bodyLimit = uploadLimit;
fastify({ bodyLimit });`),
          errors: [{ ...report, line: 3, column: 7 }],
        },
        {
          name: "independent caps share a static source that is also a row count",
          code: withServer(`const batch = 4096;
readRows({ limit: batch });
const uploadLimit = batch;
const importLimit = batch;
app.post("/upload", { bodyLimit: uploadLimit }, handler);
app.put("/import", { bodyLimit: importLimit }, handler);
app.patch("/import", { bodyLimit: importLimit }, handler);`),
          errors: [
            { ...report, line: 5 },
            { ...report, line: 6 },
          ],
        },
        {
          name: "local fixed alias of a Fastify receiver",
          code: withServer(
            "const router = app; router.post('/upload', { bodyLimit: 4096 }, handler);",
          ),
          errors: [report],
        },
      ],
    },
  ),
);

it("executes the documented examples", async () => {
  await expect(
    verifyRuleExamples(RULES["require-fastify-body-limit-unit"]),
  ).resolves.toBeGreaterThan(0);
});
