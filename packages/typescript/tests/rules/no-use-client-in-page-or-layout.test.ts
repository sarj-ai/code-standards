import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-use-client-in-page-or-layout.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-use-client-in-page-or-layout", rule, {
  valid: [
    {
      name: "Server Component page.tsx",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page() { return <main />; }",
    },
    {
      name: "Server Component layout.tsx",
      filename: "src/app/layout.tsx",
      code: "export default function Layout({ children }: { children: React.ReactNode }) { return <div>{children}</div>; }",
    },
    {
      name: "Client Component leaf in app directory",
      filename: "src/app/calls/calls-table.tsx",
      code: "'use client';\nexport function CallsTable() { return <div />; }",
    },
    {
      name: "error.tsx requires use client",
      filename: "src/app/calls/error.tsx",
      code: "'use client';\nexport default function ErrorView() { return <div />; }",
    },
    {
      name: "non-app page.tsx file",
      filename: "src/components/page.tsx",
      code: "'use client';\nexport function Page() { return <div />; }",
    },
    {
      name: "Server Component not-found.tsx",
      filename: "src/app/not-found.tsx",
      code: "export default function NotFound() { return <main />; }",
    },
    {
      name: "Server Component default.tsx",
      filename: "src/app/@modal/default.tsx",
      code: "export default function Default() { return null; }",
    },
    {
      name: "test file matching app/page.tsx",
      filename: "tests/app/page.tsx",
      code: "'use client';\nexport default function Page() { return <div />; }",
    },
  ],
  invalid: [
    {
      name: "use client in nested app page.tsx",
      filename: "src/app/calls/page.tsx",
      code: "'use client';\nexport default function CallsPage() { return <div />; }",
      errors: [{ messageId: "noUseClientInPageOrLayout" }],
    },
    {
      name: "use client in root app layout.tsx",
      filename: "src/app/layout.tsx",
      code: '"use client";\nexport default function RootLayout({ children }: { children: React.ReactNode }) { return <html><body>{children}</body></html>; }',
      errors: [{ messageId: "noUseClientInPageOrLayout" }],
    },
    {
      name: "use client in route group page.tsx",
      filename: "app/(dashboard)/scenarios/page.tsx",
      code: "'use client';\nexport default function ScenariosPage() { return <section />; }",
      errors: [{ messageId: "noUseClientInPageOrLayout" }],
    },
    {
      name: "use client in app not-found.tsx",
      filename: "src/app/not-found.tsx",
      code: "'use client';\nexport default function NotFound() { return <main />; }",
      errors: [{ messageId: "noUseClientInPageOrLayout" }],
    },
    {
      name: "use client in parallel-route default.tsx",
      filename: "src/app/@modal/default.tsx",
      code: '"use client";\nexport default function Default() { return null; }',
      errors: [{ messageId: "noUseClientInPageOrLayout" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-use-client-in-page-or-layout"])).resolves.toBeGreaterThan(0);
});
