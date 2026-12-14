// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/no-duplicate-type-declaration.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-duplicate-type-declaration-"));
const files: Record<string, string> = {
  "src/models/slots.ts": "export type SlotKind = 'text' | 'number';\nexport interface Slot {\n  id: string;\n  kind: SlotKind;\n}\n",
  "src/audio/worklet.ts": "import { z } from 'zod';\nconst TapMessageSchema = z.discriminatedUnion('type', [\n  z.object({ type: z.literal('frames'), frames: z.instanceof(Float32Array) }),\n  z.object({ type: z.literal('done') }),\n]);\n",
  "src/runs/history.tsx": "export interface RunsPage {\n  nextCursor: null | string;\n  runs: readonly string[];\n}\n",
  "src/editor/toolbar.tsx": "type Direction = \"ltr\" | \"rtl\";\n",
  "src/calls/bubble.tsx": "interface BubbleStyle {\n  label: string;\n  side: 'left' | 'right';\n}\n",
  "src/pages/list.tsx": "import { z } from 'zod';\nconst SearchParamsSchema = z.object({ cursor: z.string().optional(), limit: z.coerce.number() });\n",
  "src/errors/detail.ts": "import { z } from 'zod';\nconst DetailSchema = z.object({ detail: z.string() });\n",
  "src/models/slots.test.ts": "interface Probe {\n  id: string;\n  kind: string;\n}\n",
};
for (const [path, source] of Object.entries(files)) {
  mkdirSync(join(root, path, ".."), { recursive: true });
  writeFileSync(join(root, path), source);
}
const at = (path: string): string => join(root, path);

ruleTester({ cwd: root }).run("no-duplicate-type-declaration", rule, {
  valid: [
    { filename: at("src/models/slots.ts"), code: files["src/models/slots.ts"] ?? "" },
    { filename: at("src/editor/slot-config.tsx"), code: "import type { Slot } from '../models/slots';\nexport const first = (slots: readonly Slot[]) => slots[0];\n" },
    { filename: at("src/calls/transcript.tsx"), code: "interface RoleStyle {\n  label: string;\n  side: 'left' | 'right';\n}\n" },
    { filename: at("src/pages/approvals.tsx"), code: "import { z } from 'zod';\nconst SearchParamsSchema = z.object({ cursor: z.string().optional(), name: z.string() });\n" },
    { filename: at("src/connectors/actions.ts"), code: "import { z } from 'zod';\nconst DetailSchema = z.object({ detail: z.string() });\n" },
    { filename: at("src/models/slots-copy.test.ts"), code: "interface Slot {\n  id: string;\n  kind: SlotKind;\n}\n" },
    { filename: at("src/probe.ts"), code: "export function probe() {\n  interface Slot {\n    id: string;\n    kind: string;\n  }\n  return {} as Slot;\n}\n" },
    { filename: at("src/runs/card.tsx"), code: "export interface RunsPage {\n  nextCursor: null | string;\n  runs: readonly number[];\n}\n" },
    { filename: at("src/editor/direction.ts"), code: "export type Direction = 'ltr' | 'rtl';\n" },
  ],
  invalid: [
    { filename: at("src/editor/slot-config.tsx"), code: "import type { SlotKind } from '../models/slots';\ninterface Slot {\n  id: string; kind: SlotKind\n}\n", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/record/recorder.tsx"), code: "import { z } from 'zod';\nconst TapMessageSchema = z.discriminatedUnion(\"type\", [\n  z.object({ type: z.literal(\"frames\"), frames: z.instanceof(Float32Array) }),\n  z.object({ type: z.literal(\"done\") })\n]);\n", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/runs/card.tsx"), code: "export interface RunsPage {\n  // the next page\n  nextCursor: null | string;\n  runs: readonly string[];\n}\n", errors: [{ messageId: "duplicateType" }] },
    { filename: at("src/editor/rich-text.tsx"), code: "type Direction = 'ltr' | 'rtl';\n", errors: [{ messageId: "duplicateType" }] },
  ],
});
