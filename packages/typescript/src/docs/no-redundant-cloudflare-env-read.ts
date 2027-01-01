/** @fileoverview no-redundant-cloudflare-env-read — the documentation and executable examples of `@sarj/no-redundant-cloudflare-env-read`. */

import type { RuleDocumentation } from "../documentation.js";

const CONFIG = { path: "next.config.ts", source: 'export default { reactStrictMode: true };\n' } as const;

export const NO_REDUNDANT_CLOUDFLARE_ENV_READ_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Read Worker variables from `process.env` only, not again from the Cloudflare context.",
  rationale:
    "On the first request, the OpenNext adapter for Cloudflare copies every string variable and secret of the Worker into `process.env`. Under `next dev`, `getCloudflareContext()` throws unless the Next config calls `initOpenNextCloudflareForDev()`. So a second read from the context never finds more. Its `try` hides the error, and the helper gets copied from app to app.",
  remediation:
    "Delete the second read with its `try` and `require`, and return the value from `process.env`. Keep local values in `.env.local`. Objects such as a D1 database are only in the context, so keep reading those from there.",
  category: "maintainability",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Both reads must be in one function and use the same name or the same unchanged variable. A second read in another function is not reported.",
    "An app whose Next config mentions `initOpenNextCloudflareForDev` is not checked: there the context also holds the values of `.dev.vars` under `next dev`, and `process.env` does not.",
    "`getCloudflareContext({ async: true })` is not reported, because it finds a context under `next dev` without the setup.",
    "`NEXT_PUBLIC_` variables and `NODE_ENV` are not reported, because Next.js writes their value into the code at build time. A name in the `env` setting of the Next config is written in too, but the rule does not read that setting.",
    "The adapter copies only strings. A variable that the Wrangler config sets to a number, `true` or an object is only in the context. Write it as a string.",
  ],
  references: [
    "https://opennext.js.org/cloudflare/howtos/env-vars",
    "https://opennext.js.org/cloudflare/bindings",
  ],
  examples: [
    {
      id: "second-read",
      scenarioId: "worker-secret",
      title: "The fallback never finds a value",
      outcome: "match",
      files: [{
        path: "lib/env.ts",
        source: 'import { getCloudflareContext } from "@opennextjs/cloudflare";\n\nexport function readApiKey(): string | undefined {\n  if (process.env.API_KEY) return process.env.API_KEY;\n  try {\n    return getCloudflareContext().env.API_KEY;\n  } catch {\n    return undefined;\n  }\n}\n',
      }, CONFIG],
      focusPath: "lib/env.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "one-read",
      scenarioId: "worker-secret",
      title: "One read from process.env",
      outcome: "no-match",
      files: [{
        path: "lib/env.ts",
        source: "export function readApiKey(): string | undefined {\n  return process.env.API_KEY;\n}\n",
      }, CONFIG],
      focusPath: "lib/env.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
