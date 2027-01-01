/** @fileoverview no-redundant-route-runtime — the documentation and executable examples of `@sarj/no-redundant-route-runtime`. */

import type { RuleDocumentation } from "../documentation.js";

const NEXT = { path: "package.json", source: '{ "dependencies": { "next": "16.0.0" } }\n' } as const;

export const NO_REDUNDANT_ROUTE_RUNTIME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: 'Remove redundant `runtime = "nodejs"` from Next.js App Router segments.',
  rationale:
    "Node.js is the default runtime for Next.js App Router route handlers, pages, layouts, and default fallbacks. Repeating `export const runtime = \"nodejs\"` when no ancestor layout overrides the runtime hides real segment settings and blocks Cache Components, which does not support the `runtime` export.",
  remediation: "Delete the export.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Checks `route`, `page`, `layout`, and `default` files under an `app` folder (excluding `pages/` and private `_` folders) in a package whose `package.json` lists `next`.",
    "For `page`, `layout`, and `default` files, the rule stays silent when an ancestor `layout` exports a non-`\"nodejs\"` or non-literal `runtime`, because the child may intentionally restore Node.js.",
    "The autofix leaves an export that has a comment, shares its line or statement with other code, is read in the same file, or separates two lines that would otherwise join. It cannot see a test that imports `runtime` from the segment.",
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
      files: [{
        path: "app/api/orders/route.ts",
        source: 'export const runtime = "nodejs";\n\nexport async function GET() {\n  return Response.json({ orders: [] });\n}\n',
      }, NEXT],
      fixedFiles: [{
        path: "app/api/orders/route.ts",
        source: '\nexport async function GET() {\n  return Response.json({ orders: [] });\n}\n',
      }, NEXT],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "no-runtime",
      title: "Export only the handlers",
      outcome: "no-match",
      files: [{
        path: "app/api/orders/route.ts",
        source: "export async function GET() {\n  return Response.json({ orders: [] });\n}\n",
      }, NEXT],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "default-page-runtime",
      scenarioId: "page-segment",
      title: "Do not repeat the default runtime in a page",
      outcome: "match",
      files: [{
        path: "app/orders/page.tsx",
        source: 'export const runtime = "nodejs";\n\nexport default function OrdersPage() {\n  return null;\n}\n',
      }, NEXT],
      fixedFiles: [{
        path: "app/orders/page.tsx",
        source: '\nexport default function OrdersPage() {\n  return null;\n}\n',
      }, NEXT],
      focusPath: "app/orders/page.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "page-overrides-edge-layout",
      scenarioId: "page-segment",
      title: "Allow restoring Node.js under an Edge layout",
      outcome: "no-match",
      files: [{
        path: "app/layout.tsx",
        source: 'export const runtime = "edge";\n\nexport default function RootLayout({ children }: { readonly children: React.ReactNode }) {\n  return children;\n}\n',
      }, {
        path: "app/orders/page.tsx",
        source: 'export const runtime = "nodejs";\n\nexport default function OrdersPage() {\n  return null;\n}\n',
      }, NEXT],
      focusPath: "app/orders/page.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
