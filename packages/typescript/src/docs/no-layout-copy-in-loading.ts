/** @fileoverview no-layout-copy-in-loading — document a shared shell for a page and its loading state. */

import type { RuleDocumentation } from "../documentation.js";

const PATH = "src/app/(playground)/loading.tsx";
const PROJECT = { path: "package.json", source: '{"private":true}' } as const;
const SHARED_SHELL = `import type { ReactNode } from "react";

export function PlaygroundShell({ children }: { children: ReactNode }) {
  return (
    <main className="grid min-h-screen grid-cols-2">
      <section className="flex min-w-0 flex-col">
        <div className="flex gap-2 px-3">{children}</div>
      </section>
    </main>
  );
}
`;

export const NO_LAYOUT_COPY_IN_LOADING_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Share a Next.js route's layout when its loading component repeats the same JSX class lists.",
  rationale: "A shared route shell keeps the geometry of the page and its placeholder aligned when styling changes.",
  remediation: "Extract the repeated layout into a component that takes its content as children. Render it from the page and the loading file, using Item and Skeleton for placeholder rows where appropriate.",
  category: "maintainability",
  limitations: [
    "The loading file must be app/**/loading.tsx. The rule reads page, layout and default modules in that segment and follows their direct application imports.",
    "It compares complete static class lists on intrinsic JSX elements, ignoring class order. It reports once per file. The minimumCopies and minimumClasses options both default to three.",
    "The rule skips other loading files, shared UI modules, and imports that cannot be resolved inside the same package.",
  ],
  examples: [
    {
      id: "shared-playground-shell",
      title: "Share the playground shell between the page and its loading state",
      outcome: "no-match",
      files: [
        PROJECT,
        { path: PATH, source: `import { Item, ItemContent, ItemGroup } from "@/components/ui/item";
import { Skeleton } from "@/components/ui/skeleton";

import { PlaygroundShell } from "./playground-shell";

export default function Loading() {
  return (
    <PlaygroundShell>
      <ItemGroup>
        <Item variant="outline">
          <ItemContent>
            <Skeleton className="h-5 w-40" />
            <Skeleton className="h-5 w-16" />
          </ItemContent>
        </Item>
      </ItemGroup>
    </PlaygroundShell>
  );
}
` },
        { path: "src/app/(playground)/page.tsx", source: `import { PlaygroundShell } from "./playground-shell";
import { ScenarioList } from "./scenario-list";

export default function Page() {
  return <PlaygroundShell><ScenarioList /></PlaygroundShell>;
}
` },
        { path: "src/app/(playground)/playground-shell.tsx", source: SHARED_SHELL },
      ],
      focusPath: PATH,
      expectedCount: 0,
      public: true,
    },
    {
      id: "duplicate-playground-shell",
      title: "Share the repeated layout between the page and the loading state",
      outcome: "match",
      files: [
        PROJECT,
        { path: PATH, source: `import { Skeleton } from "@/components/ui/skeleton";

export default function Loading() {
  return (
    <main className="grid min-h-screen grid-cols-2">
      <section className="flex min-w-0 flex-col">
        <div className="flex gap-2 px-3"><Skeleton /></div>
      </section>
    </main>
  );
}
` },
        { path: "src/app/(playground)/page.tsx", source: `import { ScenarioList } from "./scenario-list";

export default function Page() {
  return (
    <main className="grid min-h-screen grid-cols-2">
      <section className="flex min-w-0 flex-col">
        <div className="flex gap-2 px-3"><ScenarioList /></div>
      </section>
    </main>
  );
}
` },
      ],
      focusPath: PATH,
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
