/** @fileoverview no-hono-header-before-next — the documentation and executable examples of `@sarj/no-hono-header-before-next`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_HONO_HEADER_BEFORE_NEXT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Set response headers in Hono middleware after `next()`.",
  rationale:
    "Hono keeps a header that middleware sets before `next()` only for responses made with the context, such as `c.json(...)`. When a handler returns its own `Response`, from `Response.json(...)`, `new Response(...)`, `Response.redirect(...)` or `fetch`, the header is lost without an error. A private answer can then go out without `Cache-Control: no-store`. A header that is set after `next()` is on every response, including the one from `onError`.",
  remediation:
    "Call `await next()` first and set the header after it. This replaces a value that the handler chose. Where a handler may choose its own, set the header only if `c.res.headers.has(name)` is false.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports one header for each middleware, also when every handler behind it uses `c.json(...)` today, because those handlers are often in other files.",
    "The context must belong to a handler on a local `Hono` or `OpenAPIHono` router, to the imported `createMiddleware` or `defineMiddleware`, or to a function typed `MiddlewareHandler` or `Handler`, or be a parameter typed `Context`. `createFactory()`, `basePath()` and the later calls of a chain are not followed, nor is a header set in a callback such as `forEach`.",
    "Skips middleware that reads `c.res` before `next()`, because Hono then keeps the header, and middleware that sets or tests the same header again after `next()`. It does not see that other middleware, such as `cors()`, reads `c.res`.",
    "Skips `Content-Type`. Cookies from `hono/cookie`, `c.status(...)` and a header that a handler sets before it returns its own `Response` are lost in the same way and are not reported.",
  ],
  examples: [
    {
      id: "header-after-next",
      scenarioId: "private-answers",
      title: "Every response gets the header",
      outcome: "no-match",
      files: [
        {
          path: "src/app.ts",
          source: `import { Hono } from "hono";

const app = new Hono();

app.use("/admin/*", async (c, next) => {
  await next();
  c.header("cache-control", "no-store");
});

app.get("/admin/report", () => Response.json({ total: 3 }));`,
        },
      ],
      focusPath: "src/app.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "header-before-next",
      scenarioId: "private-answers",
      title: "The report goes out without the header",
      outcome: "match",
      files: [
        {
          path: "src/app.ts",
          source: `import { Hono } from "hono";

const app = new Hono();

app.use("/admin/*", async (c, next) => {
  c.header("cache-control", "no-store");
  await next();
});

app.get("/admin/report", () => Response.json({ total: 3 }));`,
        },
      ],
      focusPath: "src/app.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
