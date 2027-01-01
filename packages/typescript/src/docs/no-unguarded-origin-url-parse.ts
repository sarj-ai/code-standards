/** @fileoverview no-unguarded-origin-url-parse — the documentation and executable examples of `@sarj/no-unguarded-origin-url-parse`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNGUARDED_ORIGIN_URL_PARSE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Parse the `Origin` header without throwing on `null`.",
  rationale:
    "A browser sends the text `null` as `Origin` when it hides the real one: from a sandboxed frame, after some redirects to another site, or from a form on a page with the referrer policy `no-referrer`. `new URL(\"null\")` throws, so a check that should answer 403 ends with status 500 and an error report.",
  remediation:
    "Compare with `URL.parse(origin)?.host`, which is `undefined` for text that is not a URL. Make sure that the value you compare with cannot be `undefined` too. Where `URL.parse` is not available, test the header with `URL.canParse` first, or catch the error and refuse the request.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "The request must be a parameter typed `Request` or `NextRequest`, or the context of a handler on a local `Hono` or `OpenAPIHono` router or a parameter typed `Context`. A header passed to another function as text is not followed.",
    "Skips code in a `try` with a `catch`, and a function that the same file calls in one. It does not see a caller in another file, a caller of a class method, a wrapper function or an `onError` that handles the error.",
    "Skips code that uses the header earlier for anything but a test for a missing value, because that may refuse `null`. This includes a helper named like an origin check that gets the whole request. A check through a copy of `request.headers` is not seen.",
    "Skips `new URL(origin, base)`, which reads `null` as a path and does not throw.",
  ],
  examples: [
    {
      id: "parsed-origin",
      scenarioId: "same-origin",
      title: "A null origin is refused",
      outcome: "no-match",
      files: [
        {
          path: "src/app.ts",
          source: `import { Hono } from "hono";

const app = new Hono();

app.use("*", async (c, next) => {
  const origin = c.req.header("origin");
  if (origin !== undefined && URL.parse(origin)?.host !== new URL(c.req.url).host) {
    return c.text("Bad origin", 403);
  }
  await next();
});`,
        },
      ],
      focusPath: "src/app.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "throwing-origin",
      scenarioId: "same-origin",
      title: "A null origin ends with status 500",
      outcome: "match",
      files: [
        {
          path: "src/app.ts",
          source: `import { Hono } from "hono";

const app = new Hono();

app.use("*", async (c, next) => {
  const origin = c.req.header("origin");
  if (origin !== undefined && new URL(origin).host !== new URL(c.req.url).host) {
    return c.text("Bad origin", 403);
  }
  await next();
});`,
        },
      ],
      focusPath: "src/app.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
