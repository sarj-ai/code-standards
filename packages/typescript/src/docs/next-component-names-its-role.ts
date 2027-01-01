/** @fileoverview next-component-names-its-role — the documentation and executable examples of `@sarj/next-component-names-its-role`. */

import type { RuleDocumentation } from "../documentation.js";

export const NEXT_COMPONENT_NAMES_ITS_ROLE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name the component of a Next App Router file after the role Next gives it.",
  rationale:
    "Every route has a `page.tsx`, so stack traces, React DevTools and search tell routes apart by the component's name. `Orders` in `page.tsx` reads like the list component it renders, while `OrdersPage` can only be the route. A component named `Error` in `error.tsx` also hides the built-in `Error`, so `new Error()` in that file calls the component.",
  remediation:
    "End the name in the role: `OrdersPage` in `page.tsx`, `OrdersLayout` in `layout.tsx`, `OrdersLoading` in `loading.tsx`, `OrdersError` in `error.tsx`. The URL does not change, because Next reads only the file's place and its default export. There is no autofix because the new name may already belong to an import.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Checks `page`, `layout`, `template`, `loading`, `error`, `global-error`, `not-found`, `forbidden` and `unauthorized` files under `app` or `src/app` of a package that depends on `next`. Folders that start with `_` are private to Next and are not checked.",
    "`default.tsx` is not checked, because it usually shows the page again or nothing at all.",
    "Checks only components declared in the file. An anonymous default export, a call such as `export default withAccess(Orders)`, and a component that is imported or re-exported are not checked.",
    "The role alone is enough: `Page` and `Loading` are accepted. `Error` is not, because it hides the built-in class. Error files may also end in `ErrorBoundary` or `ErrorPage`, and `not-found`, `forbidden` and `unauthorized` files may add `Page`.",
    "`Home` in the first `page.tsx`, the name `create-next-app` writes, is reported. Name it `HomePage`.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/file-conventions",
  ],
  examples: [
    {
      id: "page-without-role",
      title: "The page has the name of a list",
      outcome: "match",
      files: [
        { path: "package.json", source: "{\"dependencies\":{\"next\":\"16.0.0\"}}\n" },
        { path: "src/app/orders/page.tsx", source: "export default function Orders() {\n  return <h1>Orders</h1>;\n}\n" },
      ],
      focusPath: "src/app/orders/page.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "page-with-role",
      title: "The name says that it is the page",
      outcome: "no-match",
      files: [
        { path: "package.json", source: "{\"dependencies\":{\"next\":\"16.0.0\"}}\n" },
        { path: "src/app/orders/page.tsx", source: "export default function OrdersPage() {\n  return <h1>Orders</h1>;\n}\n" },
      ],
      focusPath: "src/app/orders/page.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
