import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/prefer-shadcn-surfaces.js";
import { ruleTester, withDefaults } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "shadcn-surfaces-"));
const uiRoot = join(root, "ui");
mkdirSync(uiRoot);
writeFileSync(join(root, "package.json"), "{}");
writeFileSync(join(root, "components.json"), '{"aliases":{"ui":"./ui"}}');
writeFileSync(join(uiRoot, "empty.tsx"), "export const Empty = () => <div />;");
writeFileSync(join(uiRoot, "card.tsx"), "export const Card = () => <div />;");
writeFileSync(join(uiRoot, "item.tsx"), 'export const Item = () => <div className="rounded-lg border px-3 py-2.5" />;');
writeFileSync(join(uiRoot, "input-group.tsx"), "export const InputGroup = () => <div />;");
writeFileSync(join(uiRoot, "skeleton.tsx"), "export const Skeleton = () => <div />;");

const EMPTY_STATE = '<section className="rounded-lg border border-dashed p-6 text-center">No results</section>';

ruleTester({ lang: "tsx", cwd: root }).run("prefer-shadcn-surfaces", rule, withDefaults({ filename: join(root, "preview.tsx") }, {
  valid: [
    { name: "only exact composites reports the installed Item copy", code: '<div className="rounded-lg border px-3 py-2.5">Item</div>' },
    { name: "only exact composites reports the recognized Skeleton", code: '<div className="rounded-md border p-8 animate-pulse bg-muted" />' },
    { name: "unavailable Badge", code: '<div className="rounded-full border px-3" />' },
    { name: "inline switch frame", code: '<div className="inline-flex h-8 items-center rounded-lg border px-2.5">Live</div>' },
    { name: "padding completed by an expression", code: '<div className={`rounded-md border p-${size}`} />' },
    { name: "border chosen by an expression", code: '<div className={`rounded-md p-4 ${open ? "border" : ""}`} />' },
    { name: "missing project", code: EMPTY_STATE, filename: "/repo/src/preview.tsx" },
    { name: "design system implementation", code: EMPTY_STATE, filename: join(uiRoot, "results.tsx") },
  ],
  invalid: [
    { code: EMPTY_STATE, errors: [{ messageId: "surface", data: { candidates: "Empty" } }] },
    { code: '<article className="rounded-md border p-4">Settings</article>', errors: [{ messageId: "surface", data: { candidates: "Card or Item" } }] },
    { code: '<div className={`rounded-md border p-4 ${open ? "bg-muted" : ""}`} />', errors: [{ messageId: "surface", data: { candidates: "Card or Item" } }] },
    { code: '<div className="flex rounded-lg border px-1 focus-within:ring-3"><input /></div>', errors: [{ messageId: "surface", data: { candidates: "InputGroup" } }] },
  ],
}));
