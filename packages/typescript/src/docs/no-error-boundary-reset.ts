/** @fileoverview no-error-boundary-reset — the documentation and executable examples of `@sarj/no-error-boundary-reset`. */

import type { RuleDocumentation } from "../documentation.js";

const NEXT_APP = { path: "package.json", source: '{ "dependencies": { "next": "16.5.3" } }\n' } as const;

export const NO_ERROR_BOUNDARY_RESET_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Let the retry button of a Next.js error page fetch the page again.",
  rationale:
    "`reset` only clears the error and renders the same server response again. When a Server Component failed, that response holds the failure, so the error page comes straight back and the button seems broken. `retry` fetches the route first.",
  remediation:
    "On Next.js 16.3 and later, take the `retry` prop instead of `reset`. Next.js 16.2 calls it `unstable_retry`. On older versions, call `router.refresh()` and then `reset()` inside one `startTransition`, which is what `retry` does. In `global-error` on early Next.js 15 releases such as 15.1, the router is not available: call `window.location.reload()` there.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Only the default export of `error` and `global-error` files under an `app` folder is checked, in a package whose `package.json` lists `next`.",
    "`reset` is reported as a whole event handler: `onClick={reset}` or `onClick={() => reset()}`. A handler with a second step, a handler stored in a variable, `reset` taken out of `props` in the function body, and `reset` passed to another component under a name that doesn't start with `on` are not reported. Neither is a page that also takes `retry`.",
    "`<Failure onRetry={reset} />` is reported even if `Failure` refreshes the route itself before it calls `onRetry`.",
    "If the page can only fail in the browser, `reset` is enough. `retry` works there too and costs one request.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/file-conventions/error#retry",
    "https://nextjs.org/docs/app/api-reference/file-conventions/error#reset",
  ],
  examples: [
    {
      id: "reset-only",
      scenarioId: "retry-button",
      title: "The button shows the same failure again",
      outcome: "match",
      files: [{
        path: "app/orders/error.tsx",
        source: '"use client";\n\nexport default function OrdersError({ reset }: { readonly reset: () => void }) {\n  return <button onClick={reset} type="button">Try again</button>;\n}\n',
      }, NEXT_APP],
      focusPath: "app/orders/error.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "retry",
      scenarioId: "retry-button",
      title: "The button fetches the page again",
      outcome: "no-match",
      files: [{
        path: "app/orders/error.tsx",
        source: '"use client";\n\nexport default function OrdersError({ retry }: { readonly retry: () => void }) {\n  return <button onClick={retry} type="button">Try again</button>;\n}\n',
      }, NEXT_APP],
      focusPath: "app/orders/error.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
