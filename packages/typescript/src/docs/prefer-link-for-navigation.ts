/** @fileoverview prefer-link-for-navigation — the documentation and executable examples of `@sarj/prefer-link-for-navigation`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_LINK_FOR_NAVIGATION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "A control that only opens another page is a link, not a button.",
  rationale:
    'A Base UI `Button` with `nativeButton={false}`, which many shared wrappers set by themselves, puts `role="button"` on whatever its `render` prop holds, so a screen reader announces the link as a button and leaves it out of the list of links. A button that calls the router on click has no address at all: it cannot be opened in a new tab, copied or prefetched. The Base UI, shadcn/ui, Next.js and TanStack Router documentation all say to use a link here.',
  remediation:
    "Render the link itself with the button's classes, for example `<Link className={cn(buttonVariants({ variant: \"outline\" }))} href=\"/orders\">`, or put that in one shared `ButtonLink` component.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "A link in `render` is reported on a `Button` imported from a module named `button`, when the element is an `<a>` or its name ends in `Link` and it has `href` or `to`. An explicit `role` on either is accepted.",
    "A handler is reported on `<button>` or `<Button>` when its only statement calls `push` of `useRouter()` from `next/navigation`, or `useNavigate()` from `@tanstack/react-router` with a static `to`. Routers received as props or parameters are not followed.",
    "Handlers that do anything else, addresses that depend on the click, and addresses that start with the current pathname or a query are accepted. An address built by a function or passed in is taken to be another page.",
    "A button with `disabled`, a loading state, `aria-pressed`, `aria-expanded`, `role`, a submit type, another event handler or spread props is accepted, because a link has no counterpart. So is a button passed to another component's `render` or `asChild`, which can add its own handler.",
  ],
  examples: [
    {
      id: "styled-link",
      title: "Style the link like a button",
      outcome: "no-match",
      files: [{
        path: "src/orders-empty.tsx",
        source: 'import Link from "next/link";\nimport { buttonVariants } from "@/components/ui/button";\nimport { cn } from "@/lib/utils";\n\nexport function OrdersEmpty() {\n  return <Link className={cn(buttonVariants({ variant: "outline" }))} href="/orders/new">Create order</Link>;\n}\n',
      }],
      focusPath: "src/orders-empty.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "link-in-button",
      title: "Do not render a link through Button",
      outcome: "match",
      files: [{
        path: "src/orders-empty.tsx",
        source: 'import Link from "next/link";\nimport { Button } from "@/components/ui/button";\n\nexport function OrdersEmpty() {\n  return <Button render={<Link href="/orders/new" />} variant="outline">Create order</Button>;\n}\n',
      }],
      focusPath: "src/orders-empty.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "router-in-button",
      scenarioId: "router-call",
      title: "Do not open a page from a button's handler",
      outcome: "match",
      files: [{
        path: "src/orders-failed.tsx",
        source: 'import { useRouter } from "next/navigation";\nimport { Button } from "@/components/ui/button";\n\nexport function OrdersFailed() {\n  const router = useRouter();\n  return <Button onClick={() => router.push("/orders")}>Back to orders</Button>;\n}\n',
      }],
      focusPath: "src/orders-failed.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "work-before-navigation",
      scenarioId: "router-call",
      title: "A button may navigate after doing work",
      outcome: "no-match",
      files: [{
        path: "src/discard-order.tsx",
        source: 'import { useRouter } from "next/navigation";\nimport { Button } from "@/components/ui/button";\n\nexport function DiscardOrder({ clearDraft }: { readonly clearDraft: () => void }) {\n  const router = useRouter();\n  const discard = () => {\n    clearDraft();\n    router.push("/orders");\n  };\n  return <Button onClick={discard}>Discard</Button>;\n}\n',
      }],
      focusPath: "src/discard-order.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
