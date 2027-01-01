/** @fileoverview no-content-length-only-body-limit — the documentation and executable examples of `@sarj/no-content-length-only-body-limit`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_CONTENT_LENGTH_ONLY_BODY_LIMIT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Count the bytes that arrive when you limit a request body.",
  rationale:
    "`Content-Length` is optional: a chunked request does not have it. Code that compares only this header with a limit then treats the body as empty and loads all of it, so one request can use up the memory of the server. A check of the size after `text()` or `arrayBuffer()` comes too late for that.",
  remediation:
    "In Hono, put the `bodyLimit` middleware from `hono/body-limit` on the route. Elsewhere, read `request.body` as a stream, add up the chunk sizes and stop with status 413 when the total passes the limit. Keep the header check in front if you like: it refuses honest large requests early.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks an `if` that compares `Content-Length` with a limit and leaves the function, when the same function later reads the whole body, or is Hono middleware that calls `next()`. A body read by a helper function is not seen.",
    "The request must be a parameter typed `Request` or `NextRequest`, or the context of a handler on a local `Hono` or `OpenAPIHono` router or a parameter typed `Context`.",
    "Skips code that refuses a missing length in the same `if`, and code that uses the length anywhere else, because that may refuse it. Also skips a handler that uses the body stream or a clone, or that passes on the request after the limit, and files that mention `Transfer-Encoding` or import `hono/body-limit`.",
    "It does not know whether a proxy in front of the server already limits the body, or whether an earlier helper counted it.",
  ],
  examples: [
    {
      id: "counted-bytes",
      scenarioId: "upload",
      title: "The middleware counts the bytes",
      outcome: "no-match",
      files: [
        {
          path: "src/routes.ts",
          source: `import { Hono } from "hono";
import { bodyLimit } from "hono/body-limit";

const MAX_BYTES = 64 * 1024;
const app = new Hono();

app.post("/notes", bodyLimit({ maxSize: MAX_BYTES }), async (c) => {
  return c.json(await saveNote(await c.req.text()));
});`,
        },
      ],
      focusPath: "src/routes.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "declared-length",
      scenarioId: "upload",
      title: "A chunked request passes the check",
      outcome: "match",
      files: [
        {
          path: "src/routes.ts",
          source: `import { Hono } from "hono";

const MAX_BYTES = 64 * 1024;
const app = new Hono();

app.post("/notes", async (c) => {
  const length = Number(c.req.header("content-length") ?? "0");
  if (length > MAX_BYTES) return c.text("Too large", 413);
  return c.json(await saveNote(await c.req.text()));
});`,
        },
      ],
      focusPath: "src/routes.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
