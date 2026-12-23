/** @fileoverview prefer-msw-over-fetch-stub — documentation and executable examples for substantial HTTP protocol fakes. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_MSW_OVER_FETCH_STUB_DOCUMENTATION = {
  summary: "Use MSW for global fetch doubles that model multiple HTTP responses.",
  rationale: "Routing and response behavior embedded in a fetch replacement can drift from real requests. MSW models interactions at the HTTP boundary and lets production code call the real fetch API.",
  remediation: "Move the response branches into MSW handlers and reset the handlers in teardown.",
  category: "testing",
  defaultLevel: "error",
  limitations: ["Checks global fetch replacements whose implementation is inline or a stable local const or function declaration, with an explicit branch and at least two statically recognizable native Response results. A single-response stub used as a thin seam, an injected fetch argument, or an imported, reassigned, or computed function reference is excluded."],
  examples: [
    { id: "fetch-protocol-branch", title: "Do not reimplement request routing in a global fetch double", outcome: "match", files: [{ path: "client.test.ts", source: "import { vi } from 'vitest'; vi.stubGlobal('fetch', vi.fn((url: string) => { if (url.endsWith('/health')) return Response.json({ ok: true }); return new Response(null, { status: 404 }); }));" }], focusPath: "client.test.ts", expectedCount: 1, public: true },
    { id: "msw-route-handlers", title: "Define the HTTP responses with MSW", outcome: "no-match", files: [{ path: "client.test.ts", source: "import { http, HttpResponse } from 'msw'; server.use(http.get('/health', () => HttpResponse.json({ ok: true })), http.get('/missing', () => new HttpResponse(null, { status: 404 }))); " }], focusPath: "client.test.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
