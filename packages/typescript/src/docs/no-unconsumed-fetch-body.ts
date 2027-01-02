/** @fileoverview no-unconsumed-fetch-body — the documentation and executable examples of `@sarj/no-unconsumed-fetch-body`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNCONSUMED_FETCH_BODY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Consume, cancel, or hand off every server `fetch()` response body before returning or throwing.",
  rationale:
    "In Cloudflare Workers and Node Undici, binding a `fetch()` `Response` and returning or throwing on an early branch without reading or cancelling `res.body` keeps the underlying connection slot occupied until timeout or garbage collection. Under concurrent load, leaked slots starve subsequent outbound requests.",
  remediation:
    "Consume the response body (`await res.text()`, `await res.json()`, `await res.arrayBuffer()`), return or hand off `res` or `res.body` to a helper, or cancel the stream before exiting: `await res.body?.cancel()`. For multiple exit branches, cancel inside a `try { ... } finally { ... }` block.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Reports native `fetch()`, Worker service binding `env.<BINDING>.fetch()`, and Durable Object `stub.fetch()` calls in server or Worker TypeScript modules when a reachable return, throw, loop-iteration exit, overwrite, metadata-only property read, or function fallthrough leaves the response body unconsumed, uncancelled, and not handed off.",
    "Skips `HEAD` requests, `no-cors` requests (including inside `new Request(...)`), browser `keepalive: true` beacons, `credentials: \"same-origin\"` or `\"include\"` requests, and branches guarded by null-body or upgrade statuses (`101`, `204`, `205`, `304`, `< 200`), `!res.body`, or `res.bodyUsed`.",
    "Excludes test files, generated files, JSX/TSX modules, `\"use client\"` modules, `components/` and `hooks/` paths, files using browser globals, `import.meta.env`, `URL.createObjectURL`, or frontend framework imports outside explicit server paths, unproved modules inside `apps/web/` or `apps/*-web/`, and relative, `blob:`, `data:`, or base-path helper URLs outside explicit server modules unless server-only options such as `redirect: \"manual\"` or an `Authorization` header are passed.",
    "Passing `res` or `res.body` to a non-console helper call, constructor, return value, or outer storage counts as a handoff; whether a callee actually drains the stream is not verified across module boundaries.",
  ],
  references: [
    "https://developers.cloudflare.com/workers/platform/limits/#simultaneous-open-connections",
    "https://undici.nodejs.org/#/?id=garbage-collection",
  ],
  examples: [
    {
      id: "early-return-without-cancel",
      title: "Early return leaves the upstream response body open",
      outcome: "match",
      scenarioId: "upstream-fetch",
      files: [{
        path: "src/server/upstream.ts",
        source: 'export async function fetchProfile(url: string): Promise<string | null> {\n  const res = await fetch(url, { signal: AbortSignal.timeout(5000) });\n  if (!res.ok) return null;\n  return await res.text();\n}\n',
      }],
      focusPath: "src/server/upstream.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "cancel-before-early-return",
      title: "Cancel the response body before returning early",
      outcome: "no-match",
      scenarioId: "upstream-fetch",
      files: [{
        path: "src/server/upstream.ts",
        source: 'export async function fetchProfile(url: string): Promise<string | null> {\n  const res = await fetch(url, { signal: AbortSignal.timeout(5000) });\n  if (!res.ok) {\n    await res.body?.cancel();\n    return null;\n  }\n  return await res.text();\n}\n',
      }],
      focusPath: "src/server/upstream.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
