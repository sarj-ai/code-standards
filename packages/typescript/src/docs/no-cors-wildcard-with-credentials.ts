/** @fileoverview no-cors-wildcard-with-credentials — the documentation and executable examples of `@sarj/no-cors-wildcard-with-credentials`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_CORS_WILDCARD_WITH_CREDENTIALS_DOCUMENTATION = {
  summary: "Review wildcard or reflecting CORS origins combined with an explicit credentials opt-in.",
  rationale: "Browsers block credentialed cross-origin responses when Access-Control-Allow-Origin is '*', and reflecting any request origin with credentials enabled lets untrusted origins read authenticated responses.",
  remediation: "Use a trusted explicit origin allowlist for credentialed callers, or omit the credentials opt-in for a credentialless endpoint.",
  category: "correctness",
  defaultLevel: "error",
  autofix: "none",
  references: ["https://fetch.spec.whatwg.org/#cors-protocol-and-credentials"],
  limitations: [
    "Options require a stable official cors default import, hono/cors named or namespace import, or @fastify/cors registration on a proven Fastify receiver, with credentials true (including via unmutated local const bindings and spreads). Flags explicit '*' origins, omitted/undefined origins (which default to '*'), boolean origin: true, universal RegExp origins (.*, ^.*$, (?:.*), ^(?:.*)$) in Express cors and @fastify/cors, and unconditional origin-reflecting or wildcard callbacks. Literal ['*'] arrays and conditional allowlist callbacks are kept valid.",
    "Literal header maps use effective case-sensitive JavaScript property writes followed by native Headers combination of differently-cased header names. Unknown values/spreads/computed keys, accessors and non-null prototypes lose proof; literals used only inside object spreads are not reported independently.",
    "Manual set/setHeader/delete/removeHeader calls (including static computed method names) use direct identifier receivers and literal arguments in straight-line program or function bodies. Control-flow bodies, member receivers, aliases and unknown operations are excluded. Append requires a proven empty native Headers constructor or a preceding known write/removal.",
    "The rule reviews a local configuration contract, not actual request credentials or a data disclosure. Runtime patches, custom header method implementations, interprocedural mutation and later consumers are not resolved. No autofix.",
  ],
  examples: [
    {
      id: "trusted-origin-with-credentials",
      title: "Use a trusted origin for credentialed callers",
      outcome: "no-match",
      files: [{ path: "src/server.ts", source: "import cors from 'cors'; cors({ origin: 'https://app.example.com', credentials: true });" }],
      focusPath: "src/server.ts", expectedCount: 0, public: true,
    },
    {
      id: "wildcard-origin-with-credentials",
      title: "Review a wildcard that blocks access to credentialed responses",
      outcome: "match",
      files: [{ path: "src/server.ts", source: "import cors from 'cors'; cors({ origin: '*', credentials: true });" }],
      focusPath: "src/server.ts", expectedCount: 1, public: true,
    },
    {
      id: "reflecting-origin-with-credentials",
      scenarioId: "reflection",
      title: "Reject unconditional origin reflection with credentials",
      outcome: "match",
      files: [{ path: "src/hono.ts", source: "import { cors } from 'hono/cors'; cors({ origin: (origin) => origin, credentials: true });" }],
      focusPath: "src/hono.ts", expectedCount: 1, public: true,
    },
    {
      id: "allowlisted-origin-callback",
      scenarioId: "reflection",
      title: "Check an explicit allowlist before returning the origin",
      outcome: "no-match",
      files: [{ path: "src/hono.ts", source: "import { cors } from 'hono/cors'; const allowed = new Set(['https://app.example.com']); cors({ origin: (origin) => (allowed.has(origin) ? origin : ''), credentials: true });" }],
      focusPath: "src/hono.ts", expectedCount: 0, public: true,
    },
  ],
} as const satisfies RuleDocumentation;
