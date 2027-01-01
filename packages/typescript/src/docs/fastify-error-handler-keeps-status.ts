/** @fileoverview fastify-error-handler-keeps-status — the documentation and executable examples of `@sarj/fastify-error-handler-keeps-status`. */

import type { RuleDocumentation } from "../documentation.js";

export const FASTIFY_ERROR_HANDLER_KEEPS_STATUS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Keep the status of Fastify's own request errors in a custom error handler.",
  rationale: "`setErrorHandler` replaces the default handler, which answers malformed JSON with 400, a body that is too large with 413 and an unsupported content type with 415. A handler that knows only the application's error classes answers all of these with 500. The caller then retries a request that can never succeed, and the service logs and alerts on a failure it did not have.",
  remediation: "After the application's own error classes, check for Fastify's request errors, for example by parsing a `code` that starts with `FST_ERR_` and a `statusCode` of 400, 413 or 415, and answer with that status. The `code` keeps a dependency's own 4xx a server error. Send a fixed text instead of `error.message`. Keep 500 for everything else.",
  category: "correctness",
  autofix: "none",
  references: ["https://fastify.dev/docs/latest/Reference/Server/#seterrorhandler", "https://fastify.dev/docs/latest/Reference/Errors/"],
  limitations: [
    "Reports a handler passed to `setErrorHandler` on a proven Fastify instance when it sets a literal 5xx status and uses the error only to log it, to copy its text into the reply or to test it with `instanceof` against `Error` or classes from outside Fastify. Constants and functions of the same file are followed.",
    "Silent when the handler reads another member of the error, such as `statusCode`, `code` or `validation`, or passes it to an imported function, a schema or `reply.send`. Any of these can be the check.",
    "Silent when the file gives the instance only GET and HEAD routes without options and no plugin, because Fastify then parses and validates nothing. Routes that a caller adds later are not seen.",
    "Not checked: `reply.statusCode = 500`, handlers imported from another file, and the `errorHandler` option of a single route. Tests and generated files are skipped.",
  ],
  examples: [
    {
      id: "request-errors-first",
      title: "Answer Fastify's request errors with their own status",
      outcome: "no-match",
      files: [{ path: "src/server.ts", source: `import fastify from "fastify";
import { z } from "zod";
import { OrderError } from "./errors.js";
import { createOrder } from "./orders.js";
const RequestErrorSchema = z.object({ code: z.string().startsWith("FST_ERR_"), statusCode: z.literal([400, 413, 415]) });
const app = fastify();
app.post("/orders", createOrder);
app.setErrorHandler((error, request, reply) => {
  if (error instanceof OrderError) return reply.status(error.statusCode).send({ code: error.code });
  const invalid = RequestErrorSchema.safeParse(error);
  if (invalid.success) return reply.status(invalid.data.statusCode).send({ code: "invalid_request" });
  request.log.error({ err: error }, "order request failed");
  return reply.status(500).send({ code: "internal_error" });
});` }],
      focusPath: "src/server.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "fixed-server-error",
      title: "Malformed JSON from the caller becomes a 500",
      outcome: "match",
      files: [{ path: "src/server.ts", source: `import fastify from "fastify";
import { OrderError } from "./errors.js";
import { createOrder } from "./orders.js";
const app = fastify();
app.post("/orders", createOrder);
app.setErrorHandler((error, request, reply) => {
  if (error instanceof OrderError) return reply.status(error.statusCode).send({ code: error.code });
  request.log.error({ err: error }, "order request failed");
  return reply.status(500).send({ code: "internal_error" });
});` }],
      focusPath: "src/server.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
