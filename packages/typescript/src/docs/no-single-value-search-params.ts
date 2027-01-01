/** @fileoverview no-single-value-search-params — the documentation and executable examples of `@sarj/no-single-value-search-params`. */

import type { RuleDocumentation } from "../documentation.js";

const NEXT_APP = { path: "package.json", source: '{ "dependencies": { "next": "16.5.3" } }\n' } as const;

export const NO_SINGLE_VALUE_SEARCH_PARAMS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Type the search parameters of a Next.js page as one value or a list.",
  rationale:
    "Anyone can repeat a parameter in a URL. For `?q=a&q=b`, Next.js passes `q` as `[\"a\", \"b\"]`. Its build doesn't check the value types you write for `searchParams`, so a page that promises one string still compiles, and then `q.trim()` throws and the page fails.",
  remediation:
    "Type each value as `string | string[]`, or take the props as `PageProps<\"/orders\">`, which Next.js generates from version 15.5. The compiler then shows each place that needs one value: choose the first, or parse the object with a schema that decides what a list means.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Only `page.ts` and `page.tsx` files under an `app` folder are checked, in a package whose `package.json` lists `next`: the default export, `generateMetadata` and `generateViewport`.",
    "Types must be written in the same file. Imported types, generic aliases, inherited interface members components wrapped in another function, and functions exported through a list (`export { Page as default }`) are not followed.",
    "A page with `export const dynamic = \"force-static\"` is not reported, because its `searchParams` is always empty.",
    "Each type is reported once, at its first value that can't be a list. The message names the others.",
    "A page that passes the values straight to a schema is reported too. It may handle a list correctly, but its type still says that none can arrive.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/file-conventions/page#searchparams-optional",
    "https://nextjs.org/docs/app/api-reference/file-conventions/page#page-props-helper",
  ],
  examples: [
    {
      id: "one-string",
      scenarioId: "search-page",
      title: "A repeated parameter breaks the page",
      outcome: "match",
      files: [{
        path: "app/orders/page.tsx",
        source: 'interface OrdersPageProps {\n  readonly searchParams: Promise<{ q?: string }>;\n}\n\nexport default async function OrdersPage({ searchParams }: OrdersPageProps) {\n  const { q } = await searchParams;\n  return <h1>Orders for {q?.trim()}</h1>;\n}\n',
      }, NEXT_APP],
      focusPath: "app/orders/page.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "string-or-list",
      scenarioId: "search-page",
      title: "The page chooses one value",
      outcome: "no-match",
      files: [{
        path: "app/orders/page.tsx",
        source: 'interface OrdersPageProps {\n  readonly searchParams: Promise<{ q?: string | string[] }>;\n}\n\nexport default async function OrdersPage({ searchParams }: OrdersPageProps) {\n  const { q } = await searchParams;\n  const query = Array.isArray(q) ? q[0] : q;\n  return <h1>Orders for {query?.trim()}</h1>;\n}\n',
      }, NEXT_APP],
      focusPath: "app/orders/page.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
