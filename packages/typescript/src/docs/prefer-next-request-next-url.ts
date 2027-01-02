/** @fileoverview prefer-next-request-next-url — the documentation and executable examples of `@sarj/prefer-next-request-next-url`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_NEXT_REQUEST_NEXT_URL_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Read query parameters from `request.nextUrl` instead of reparsing `new URL(request.url)` on a `NextRequest`.",
  rationale:
    "`NextRequest` already parses the incoming URL into `request.nextUrl` during construction. Calling `new URL(request.url)` only to read `searchParams` reparses the serialized URL string on every request and obscures Next.js's built-in `NextURL` API.",
  remediation:
    "Read `request.nextUrl.searchParams` directly, or replace `new URL(request.url)` with `request.nextUrl`.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Only parameters and variables statically bound to `NextRequest` imported from `next/server` (including local non-generic aliases and `Readonly<NextRequest>`) are checked. Plain Web `Request` handlers and union types stay silent because they do not guarantee `nextUrl`.",
    "Only read-only `searchParams` consumption is reported (direct property reads, `{ searchParams }` destructuring, or a local variable used solely for read-only `searchParams` access). Sites that read `pathname`, pass the `URL` object to a helper, mutate `searchParams` or `request.nextUrl` in the same scope, export the declaration, or call `forEach` stay silent because `NextURL` differs in type and `basePath` handling and mutating `request.nextUrl` modifies the request in place.",
    "The autofix skips declarations with explicit type annotations (such as `const url: URL = ...`) and expressions containing inline comments.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/functions/next-request#nexturl",
    "https://nextjs.org/docs/app/api-reference/file-conventions/route#url-query-parameters",
  ],
  examples: [
    {
      id: "reparse-next-request-url",
      scenarioId: "next-request-search-params",
      title: "Reparsing NextRequest url for searchParams",
      outcome: "match",
      files: [{
        path: "app/api/orders/route.ts",
        source:
          'import { type NextRequest, NextResponse } from "next/server";\n\nexport function GET(request: NextRequest) {\n  const status = new URL(request.url).searchParams.get("status");\n  return NextResponse.json({ status });\n}\n',
      }],
      fixedFiles: [{
        path: "app/api/orders/route.ts",
        source:
          'import { type NextRequest, NextResponse } from "next/server";\n\nexport function GET(request: NextRequest) {\n  const status = request.nextUrl.searchParams.get("status");\n  return NextResponse.json({ status });\n}\n',
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "read-next-url-search-params",
      scenarioId: "next-request-search-params",
      title: "Reading searchParams from request.nextUrl",
      outcome: "no-match",
      files: [{
        path: "app/api/orders/route.ts",
        source:
          'import { type NextRequest, NextResponse } from "next/server";\n\nexport function GET(request: NextRequest) {\n  const status = request.nextUrl.searchParams.get("status");\n  return NextResponse.json({ status });\n}\n',
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
