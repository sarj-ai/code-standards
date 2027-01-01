/** @fileoverview no-redundant-route-handler-config — the documentation and executable examples of `@sarj/no-redundant-route-handler-config`. */

import type { RuleDocumentation } from "../documentation.js";

const NEXT = { path: "package.json", source: '{ "dependencies": { "next": "16.0.0" } }\n' } as const;

export const NO_REDUNDANT_ROUTE_HANDLER_CONFIG_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Remove Next.js route handler settings that only repeat the default.",
  rationale:
    "`runtime = \"nodejs\"` is the default, and a route without a `GET` handler is never cached, so `dynamic = \"force-dynamic\"` does nothing there. Copied into every route, these lines look like decisions and hide the few settings that matter. They also block Cache Components, which supports neither export.",
  remediation:
    "Delete the export. Keep `dynamic` on a route with a `GET` handler until you have checked its caching.",
  category: "maintainability",
  autofix: "safe",
  requiresTypeInformation: false,
  limitations: [
    "Only `route` files under an `app` folder are checked, in a package whose `package.json` lists `next`. Pages and layouts are not, because a page inherits `runtime` from its layouts and may set it back.",
    "`force-dynamic` is not reported when the file exports `GET`, has an `export *`, or contains a `revalidate:` option. Its removal is an editor suggestion and not an autofix: a `fetch` with `revalidate: false` in an imported module would be cached afterwards.",
    "The autofix leaves an export that has a comment, shares its statement with another variable, or is read in the same file. It cannot see a test that imports `runtime` from the route.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/file-conventions/route-segment-config/runtime",
    "https://nextjs.org/docs/app/guides/migrating-to-cache-components",
  ],
  examples: [
    {
      id: "default-runtime",
      scenarioId: "runtime",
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
      scenarioId: "runtime",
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
    {
      id: "dynamic-without-get",
      scenarioId: "dynamic",
      title: "Do not force a `POST` route to be dynamic",
      outcome: "match",
      files: [NEXT, {
        path: "app/api/orders/route.ts",
        source: 'export const dynamic = "force-dynamic";\n\nexport async function POST(request: Request) {\n  return Response.json(await request.json());\n}\n',
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "post-without-dynamic",
      scenarioId: "dynamic",
      title: "A `POST` route needs no setting",
      outcome: "no-match",
      files: [NEXT, {
        path: "app/api/orders/route.ts",
        source: "export async function POST(request: Request) {\n  return Response.json(await request.json());\n}\n",
      }],
      focusPath: "app/api/orders/route.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
