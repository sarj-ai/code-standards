/** @fileoverview require-fastify-body-limit-unit — Documentation and examples for the Fastify byte limit rule. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_FASTIFY_BODY_LIMIT_UNIT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Put bytes in the name of a static Fastify request body limit.",
  rationale:
    "Fastify reads `bodyLimit` in bytes. Naming the byte unit makes it clear how to read and edit a numeric cap away from the Fastify call.",
  remediation:
    "Name the local constant in bytes, such as `MAX_UPLOAD_BYTES`, and use it as the value of Fastify's `bodyLimit` option.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Checks static positive integer limits in TypeScript files passed to a Fastify factory, route or content type parser whose receiver is proven from a local import, type annotation or inline plugin registration.",
    "Follows local numeric aliases and a constant options object used directly as Fastify options. Leaves explicit value types other than `number` and `as const` alone. Skips dynamic values, escaped options, possibly overwritten options, unresolved receiver types, tests and generated files.",
  ],
  examples: [
    {
      id: "unnamed-route-cap",
      scenarioId: "route-cap",
      title: "A numeric cap whose declaration omits the unit",
      outcome: "match",
      files: [
        {
          path: "src/server.ts",
          source: `import fastify from "fastify";
const reportBodyLimit = 2 * 1024 * 1024;
const app = fastify();
app.post("/reports", { bodyLimit: reportBodyLimit }, async () => ({ queued: true }));`,
        },
      ],
      focusPath: "src/server.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-route-cap",
      scenarioId: "route-cap",
      title: "The cap's name tells the reader its unit",
      outcome: "no-match",
      files: [
        {
          path: "src/server.ts",
          source: `import fastify from "fastify";
const reportBodyLimitBytes = 2 * 1024 * 1024;
const app = fastify();
app.post("/reports", { bodyLimit: reportBodyLimitBytes }, async () => ({ queued: true }));`,
        },
      ],
      focusPath: "src/server.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "inline-parser-cap",
      scenarioId: "parser-cap",
      title: "An inline parser cap",
      outcome: "match",
      files: [
        {
          path: "src/server.ts",
          source: `import fastify from "fastify";
const app = fastify();
app.addContentTypeParser("application/octet-stream", { parseAs: "buffer", bodyLimit: 65536 }, (_request, body, done) => done(null, body));`,
        },
      ],
      focusPath: "src/server.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-parser-cap",
      scenarioId: "parser-cap",
      title: "A parser cap named in bytes",
      outcome: "no-match",
      files: [
        {
          path: "src/server.ts",
          source: `import fastify from "fastify";
const MAX_UPLOAD_BYTES = 65536;
const app = fastify();
app.addContentTypeParser("application/octet-stream", { parseAs: "buffer", bodyLimit: MAX_UPLOAD_BYTES }, (_request, body, done) => done(null, body));`,
        },
      ],
      focusPath: "src/server.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
