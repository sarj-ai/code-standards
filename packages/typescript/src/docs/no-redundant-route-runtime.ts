/** @fileoverview no-redundant-route-runtime — the documentation and executable examples of `@sarj/no-redundant-route-runtime`. */

import type { RuleDocumentation } from "../documentation.js";

const NEXT = { path: "package.json", source: '{ "dependencies": { "next": "16.0.0" } }\n' } as const;

export const NO_REDUNDANT_ROUTE_RUNTIME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: 'Remove `runtime = "nodejs"` from Next.js route handlers.',
  rationale:
    "Node.js is the default runtime, and a route handler inherits no other value from a layout. Copied into every route, the line looks like a decision and hides the settings that matter. Next.js doesn't support it once Cache Components is on.",
  remediation: "Delete the export.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Only `route` files under an `app` folder are checked, in a package whose `package.json` lists `next`. Pages and layouts are not, because a page inherits `runtime` from its layouts and may set it back.",
    "The autofix leaves an export that has a comment, shares its line or statement with other code, is read in the same file, or separates two lines that would otherwise join. It cannot see a test that imports `runtime` from the route.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/file-conventions/route-segment-config/runtime",
    "https://nextjs.org/docs/app/guides/migrating-to-cache-components",
  ],
  examples: [
    {
      id: "default-runtime",
      title: "Do not repeat the default runtime",
      outcome: "match",
      files: [NEXT, {
        path: "app/api/orders/route.ts",
        source: 'export const runtime = "nodejs";\n\nexport async function GET() {\n  return Response.json({ orders: [] });\n}\n',
      }],
      fixedFiles: [NEXT, {
        path: "app/api/orders/route.ts",
        source: '\nexport async function GET() {\n  return Response.json({ orders: [] });\n}\n',
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "no-runtime",
      title: "Export only the handlers",
      outcome: "no-match",
      files: [NEXT, {
        path: "app/api/orders/route.ts",
        source: "export async function GET() {\n  return Response.json({ orders: [] });\n}\n",
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
