import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import rule from "../../src/rules/prefer-shadcn-composites.js";
import { ruleTester, withDefaults } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "shadcn-composites-"));
const uiRoot = join(root, "src/components/ui");
mkdirSync(uiRoot, { recursive: true });
writeFileSync(join(root, "package.json"), "{}");
writeFileSync(join(root, "components.json"), '{"aliases":{"ui":"@/components/ui"}}');
writeFileSync(join(root, "tsconfig.json"), '{"compilerOptions":{"paths":{"@/*":["./src/*"]}}}');
writeFileSync(join(uiRoot, "skeleton.tsx"), "const Placeholder = () => <div />; export { Placeholder as Skeleton };");
writeFileSync(join(uiRoot, "separator.tsx"), "export const Separator = () => <div />;");

writeFileSync(join(uiRoot, "item.tsx"), `
  import { cva as variants } from "class-variance-authority";
  const itemStyles = variants("rounded-lg border", {
    variants: { size: { regular: "px-3 py-2.5" } },
    defaultVariants: { size: "regular" },
  });
  function Item() {
    const props = { className: cn(itemStyles()) };
    return useRender({ props: mergeProps(props, rest) });
  }
  export { Item };
`);
writeFileSync(join(uiRoot, "panel.tsx"), `
  function PrivatePanel() { return <div className="rounded-2xl p-2 shadow-md" />; }
  const Frame = () => <div className={cn("rounded-md p-7 shadow-lg", classes)} {...props} />;
  export { Frame as Panel };
`);
writeFileSync(join(uiRoot, "empty.tsx"), "export const Empty = () => <div />;");

const malformedRoot = join(root, "malformed");
const malformedUi = join(malformedRoot, "ui");
mkdirSync(malformedUi, { recursive: true });
writeFileSync(join(malformedRoot, "package.json"), "{}");
writeFileSync(join(malformedRoot, "components.json"), '{"aliases":{"ui":"./ui"}}');
writeFileSync(join(malformedUi, "skeleton.tsx"), "export function Skeleton(");
writeFileSync(join(malformedUi, "separator.tsx"), "export type Separator = string;");

const filename = join(dirname(uiRoot), "preview.tsx");
const PULSE = '<div className="bg-muted h-32 animate-pulse rounded-lg" />';
const HORIZONTAL_LINE = '<div className="bg-border h-px flex-1" />';

ruleTester({ lang: "tsx", cwd: root }).run("prefer-shadcn-composites", rule, withDefaults({ filename }, {
  valid: [
    '<div className={cn("rounded-lg border", active && "px-3 py-2.5")} />',
    '<div className="rounded-2xl p-2 shadow-md" />',
    '<div className="rounded-full border px-3" />',
    '<div className="rounded-md p-7 hover:shadow-lg" />',
    '<Skeleton className="h-32 rounded-lg" />',
    '<span className="bg-destructive size-3 animate-pulse rounded-full" />',
    '<div className="bg-border absolute inset-x-0 h-px" />',
    '<span className="w-3 border-t border-dashed" />',
    '<div className="bg-border h-px"><span /></div>',
    '<div className="bg-border h-px" children={caption} />',
    '<div className={cn("bg-muted", pending && "animate-pulse")} />',
    '<span>{mounted ? date : <span className="bg-muted animate-pulse">January 1</span>}</span>',
    '<Button><span aria-hidden className="bg-muted size-4 animate-pulse" /></Button>',
    { name: "missing project", code: PULSE, filename: "/repo/src/preview.tsx" },
    { name: "malformed module and type-only export", code: "<>" + PULSE + "<hr /></>", filename: join(malformedRoot, "preview.tsx") },
    { name: "design system implementation", code: HORIZONTAL_LINE, filename: join(uiRoot, "line.tsx") },
  ],
  invalid: [
    { code: '<div className="flex flex-col gap-1 rounded-lg border px-3 py-2.5"><Skeleton /></div>', errors: [{ messageId: "baseClassCopy", data: { component: "Item", classes: "border px-3 py-2.5 rounded-lg" } }] },
    { code: '<div className="rounded-md p-7 shadow-lg">Panel</div>', errors: [{ messageId: "baseClassCopy", data: { component: "Panel", classes: "p-7 rounded-md shadow-lg" } }] },
    { code: '<div className="rounded-lg border border-dashed p-6 text-center">No rules yet</div>', errors: [{ messageId: "surface", data: { candidates: "Empty" } }] },
    { code: PULSE, errors: [{ messageId: "skeleton" }] },
    { code: '<span className={cn("bg-muted/50 h-3 animate-pulse rounded-sm", width)} />', errors: [{ messageId: "skeleton" }] },
    { code: HORIZONTAL_LINE, errors: [{ messageId: "separator" }] },
    { code: '<span className="bg-border mx-1 h-4 w-px" />', errors: [{ messageId: "separator" }] },
    { code: "<hr />", errors: [{ messageId: "separator" }] },
  ],
}));
