/** @fileoverview no-success-status-for-missing-configuration — the documentation and executable examples of `@sarj/no-success-status-for-missing-configuration`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SUCCESS_STATUS_FOR_MISSING_CONFIGURATION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Answer with an error status when the server lacks a database or a setting that the request needs.",
  rationale:
    "A response without a status is sent with 200. When a deployment loses its database binding or API key, every request fails, but access logs, uptime checks and alerts count successes, and a caller that checks `response.ok` shows an empty list.",
  remediation: "Pass 503. When the same condition also refuses a wrong request, answer that part on its own with 400. Make sure that the caller reads the body of an error response if it shows the reason.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Checks an answer returned directly in an `if` that tests for an absent value with `!`, or with `===` or `==` against `null`, `undefined`, `false` or an empty string. An `else`, a conditional expression, and an answer after the `if` are not checked.",
    "The absent value must come from the environment: a variable or binding of `env`, a function such as `getEnvVar(name)`, or a function without arguments whose name ends in a word such as `DB`, `Config`, `Configured`, `ApiKey` or `Env`. A result of a binding, such as a record of `env.SESSIONS.get(id)`, is not a setting. Other names, a list of missing settings and a destructured binding are not recognized.",
    "A variable named as a switch, such as `ENABLE_SIGNUP` or `CALLS_ENABLED`, is skipped. Disable the rule where another setting is left out to turn a feature off and the caller expects status 200.",
    "The answer is `NextResponse.json`, `Response.json` or Hono's `c.json` with an object literal that holds `ok: false`, `success: false` or a non-empty `error`. Fallback data without such a field is accepted, and so is a Hono handler that calls `c.status(...)`.",
    "Skips files with the name `agent`, `mcp`, `tool`, `voice` or `webhook`, in singular or plural, and files below such a folder. A voice agent or a webhook sender may need status 200 to read the body or to stop retrying. Disable the rule in such a route elsewhere.",
  ],
  examples: [
    {
      id: "missing-key-503",
      scenarioId: "missing-key",
      title: "A missing API key gets status 503",
      outcome: "no-match",
      files: [{
        path: "src/calls.ts",
        source: `import { Hono } from "hono";
import { startCall } from "./provider.js";

export const calls = new Hono<{ Bindings: Env }>();

calls.post("/", async (c) => {
  const apiKey = c.env.PROVIDER_API_KEY;
  if (!apiKey) return c.json({ ok: false, error: "not_configured" }, 503);
  return c.json({ ok: true, call: await startCall(apiKey) });
});`,
      }],
      focusPath: "src/calls.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "missing-key-200",
      scenarioId: "missing-key",
      title: "A missing API key gets status 200",
      outcome: "match",
      files: [{
        path: "src/calls.ts",
        source: `import { Hono } from "hono";
import { startCall } from "./provider.js";

export const calls = new Hono<{ Bindings: Env }>();

calls.post("/", async (c) => {
  const apiKey = c.env.PROVIDER_API_KEY;
  if (!apiKey) return c.json({ ok: false, error: "not_configured" });
  return c.json({ ok: true, call: await startCall(apiKey) });
});`,
      }],
      focusPath: "src/calls.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
