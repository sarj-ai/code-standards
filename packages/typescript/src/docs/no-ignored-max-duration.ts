/** @fileoverview no-ignored-max-duration — the documentation and executable examples of `@sarj/no-ignored-max-duration`. */

import type { RuleDocumentation } from "../documentation.js";

const WORKER = { path: "package.json", source: '{ "dependencies": { "@opennextjs/cloudflare": "1.21.2", "next": "16.0.0" } }\n' } as const;

export const NO_IGNORED_MAX_DURATION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not rely on `maxDuration` in a Next.js app that runs on Cloudflare Workers.",
  rationale:
    "Next.js only writes `maxDuration` into its build output, and the hosting platform has to apply it. The OpenNext adapter for Cloudflare never reads it. The route looks as if it ends after 60 seconds, but a call that hangs keeps the user waiting.",
  remediation:
    "Give each slow call its own limit, for example `fetch(url, { signal: AbortSignal.timeout(60_000) })`, and handle the error. `maxDuration` counts seconds, `AbortSignal.timeout` milliseconds. Then delete the export. If the calls already have limits, just delete it.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Only `route`, `page` and `layout` files under an `app` folder are checked, in a package whose `package.json` lists `@opennextjs/cloudflare`. Other hosts may ignore `maxDuration` too.",
    "An app that is also deployed to a host that applies `maxDuration`, such as Vercel, needs the export. Turn the rule off there.",
    "`export { maxDuration }` and `maxDuration` in the `config` export of a Pages Router API route are not reported.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/file-conventions/route-segment-config/maxDuration",
    "https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/timeout_static",
  ],
  examples: [
    {
      id: "ignored-limit",
      scenarioId: "time-limit",
      title: "The adapter ignores this limit",
      outcome: "match",
      files: [{
        path: "app/api/chat/route.ts",
        source: 'export const maxDuration = 60;\n\nexport async function POST(request: Request) {\n  return fetch("https://model.example.com/chat", { method: "POST", body: await request.text() });\n}\n',
      }, WORKER],
      focusPath: "app/api/chat/route.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "limit-on-the-call",
      scenarioId: "time-limit",
      title: "The call has its own limit",
      outcome: "no-match",
      files: [{
        path: "app/api/chat/route.ts",
        source: 'export async function POST(request: Request) {\n  return fetch("https://model.example.com/chat", {\n    method: "POST",\n    body: await request.text(),\n    signal: AbortSignal.timeout(60_000),\n  });\n}\n',
      }, WORKER],
      focusPath: "app/api/chat/route.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
