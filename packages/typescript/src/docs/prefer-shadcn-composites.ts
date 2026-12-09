/** @fileoverview prefer-shadcn-composites — document how installed shadcn components replace hand-built JSX. */

import type { RuleDocumentation } from "../documentation.js";

const PROJECT = [
  { path: "components.json", source: '{"aliases":{"ui":"./src/components/ui"}}' },
  { path: "package.json", source: '{"private":true}' },
] as const;
const SKELETON_FILE = { path: "src/components/ui/skeleton.tsx", source: 'export function Skeleton() { return <div className="animate-pulse bg-muted" />; }' } as const;
const ITEM_PROJECT = [
  ...PROJECT,
  {
    path: "src/components/ui/item.tsx",
    source: `import { cva } from "class-variance-authority";
const itemVariants = cva("rounded-lg border", {
  variants: { size: { default: "px-3 py-2.5", compact: "px-1 py-1" } },
  defaultVariants: { size: "default" },
});
export function Item({ variant, children }: React.PropsWithChildren<{ variant: "outline" }>) {
  return <div data-variant={variant} className={itemVariants()}>{children}</div>;
}
export function ItemGroup({ children }: React.PropsWithChildren) { return <div>{children}</div>; }
export function ItemContent({ children }: React.PropsWithChildren) { return <div>{children}</div>; }
`,
  },
] as const;
const FOCUS = "src/loading-state.tsx";

export const PREFER_SHADCN_COMPOSITES_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Use installed shadcn components for recognizable hand-built UI.",
  rationale: "Shared components keep placeholders, dividers, and styled surfaces consistent across the interface.",
  remediation: "Render the named component from the project's shared UI directory.",
  category: "style",
  limitations: [
    "The nearest package must provide components.json with a resolvable aliases.ui and the named runtime export.",
    "Only unconditional static classes count. Tests, stories, generated files, and the shared UI implementation are excluded.",
    "Shape matches require at least three exact unprefixed radius, border-width, padding, or shadow classes. They come from exported component roots or static CVA defaults in the shared UI directory.",
    "Bordered surfaces get broader advice only when a matching component is installed.",
    "Pulsing placeholders inside inline wrappers or buttons are left alone because the shared Skeleton may render a div.",
  ],
  examples: [
    {
      id: "shared-skeleton",
      title: "Use the installed Skeleton",
      outcome: "no-match",
      files: [...PROJECT, SKELETON_FILE, { path: FOCUS, source: 'import { Skeleton } from "./components/ui/skeleton";\nexport const Placeholder = () => <Skeleton />;' }],
      focusPath: FOCUS,
      expectedCount: 0,
      public: true,
    },
    {
      id: "raw-skeleton",
      title: "Use Skeleton for a pulsing placeholder",
      outcome: "match",
      files: [...PROJECT, SKELETON_FILE, { path: FOCUS, source: 'export const Placeholder = () => <div className="animate-pulse bg-muted h-8" />;' }],
      focusPath: FOCUS,
      expectedCount: 1,
      public: true,
    },
    {
      id: "shared-item-row",
      scenarioId: "item-row",
      title: "Compose a loading row from Item and Skeleton",
      outcome: "no-match",
      files: [...ITEM_PROJECT, SKELETON_FILE, { path: FOCUS, source: `import { Item, ItemContent, ItemGroup } from "./components/ui/item";
import { Skeleton } from "./components/ui/skeleton";

export function LoadingRows() {
  return (
    <ItemGroup>
      <Item variant="outline">
        <ItemContent><Skeleton /><Skeleton /></ItemContent>
      </Item>
    </ItemGroup>
  );
}
` }],
      focusPath: FOCUS,
      expectedCount: 0,
      public: true,
    },
    {
      id: "copied-item-row",
      scenarioId: "item-row",
      title: "Use Item when a raw row repeats its classes",
      outcome: "match",
      files: [...ITEM_PROJECT, SKELETON_FILE, { path: FOCUS, source: `import { Skeleton } from "./components/ui/skeleton";

export function LoadingRows() {
  return (
    <div className="flex flex-col gap-1 rounded-lg border px-3 py-2.5">
      <Skeleton /><Skeleton />
    </div>
  );
}
` }],
      focusPath: FOCUS,
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
