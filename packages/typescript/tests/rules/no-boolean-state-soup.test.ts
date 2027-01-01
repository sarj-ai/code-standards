import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-boolean-state-soup.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const FLAGS = "const [menu, setMenu] = useState(false); const [tip, setTip] = useState(false); const [full, setFull] = useState(false); const [saving, setSaving] = useState(false);";
const panel = (...body: string[]): string => `import { useState } from 'react'; export function Panel() { ${FLAGS} ${body.join(" ")} return { menu, tip, full, saving }; }`;
const ALONE = "const a = () => setMenu(true); const b = () => setTip(!tip); const c = () => setFull((old) => !old); async function save() { setSaving(true); await send(); setSaving(false); }";

ruleTester().run("no-boolean-state-soup", rule, {
  valid: [
    { name: "flags that never change together", filename: "src/panel.tsx", code: panel(ALONE) },
    { name: "flags that are only reset together", filename: "src/panel.tsx", code: panel(ALONE, "const close = () => { setMenu(false); setTip(false); };") },
    { name: "one setter handed to other code", filename: "src/panel.tsx", code: panel(ALONE, "connect({ onMenu: setMenu });") },
    { name: "setters in a list of dependencies", filename: "src/panel.tsx", code: panel(ALONE, "useEffect(() => {}, [setMenu, setTip]);") },
    { name: "one flag whose setter is never used", filename: "src/panel.tsx", code: panel("const a = () => setMenu(true); const b = () => setTip(true); const c = () => setFull(true);") },
    { name: "a flag that opens in a nested function", filename: "src/panel.tsx", code: panel(ALONE, "const start = () => { setTip(false); later(() => { setMenu(true); }); };") },
    {
      name: "false denotes absence of a failure payload alongside three flags",
      filename: "src/components/preview.tsx",
      code: `import { useState } from 'react';
        export function usePreview() {
          const [failure, setFailure] = useState<{ error: unknown } | false>(false);
          const [selecting] = useState(false);
          const [submitting] = useState(false);
          const [expanded] = useState(true);
          return { failure, selecting, submitting, expanded, fail: (error: unknown) => setFailure({ error }) };
        }`,
    },
    ...[
      "{ error?: unknown }", "string[]", "[number]", "string", "number", "bigint", "symbol", "object",
      "'pending'", "-1", "(number | string)", "readonly [string]", "readonly number[]", "(() => string)",
      "({ detail: string } & { size: number })",
    ].map((payload) => ({
      name: `a lazy true sentinel can also hold ${payload}`,
      filename: "src/components/preview.tsx",
      options: [{ max: 2 }],
      code: `import { useState } from 'react';
        export function usePreview() {
          const [result] = useState<true | ${payload}>(() => true);
          const [expanded] = useState(true);
          return { result, expanded };
        }`,
    })),
    {
      name: "three boolean flags stays under default max of 4",
      filename: "src/components/drawer.tsx",
      code: "import { useState } from 'react'; export function Drawer() { const [open] = useState(false); const [saving] = useState(false); const [dirty] = useState(false); return <div>{String(open)}{String(saving)}{String(dirty)}</div>; }",
    },
    {
      name: "discriminated union state instead of booleans",
      filename: "src/components/drawer.tsx",
      code: "import { useState } from 'react'; export function Drawer() { const [phase] = useState<'idle' | 'open' | 'saving'>('idle'); return <div>{phase}</div>; }",
    },
    {
      name: "non-boolean useState calls do not count",
      filename: "src/components/form.tsx",
      code: "import { useState } from 'react'; export function Form() { const [a] = useState(''); const [b] = useState(0); const [c] = useState<string | null>(null); const [d] = useState(false); return <div>{a}{b}{c}{String(d)}</div>; }",
    },
    {
      name: "test file is skipped",
      filename: "src/components/drawer.test.tsx",
      code: "import { useState } from 'react'; export function Drawer() { const [a] = useState(false); const [b] = useState(false); const [c] = useState(false); const [d] = useState(false); return <div>{String(a && b && c && d)}</div>; }",
    },
  ],
  invalid: [
    { name: "one flag opens when another closes", filename: "src/panel.tsx", code: panel(ALONE, "const swap = () => { setMenu(true); setTip(false); };"), errors: [{ messageId: "booleanStateSoup" }] },
    { name: "one flag is copied when another resets", filename: "src/panel.tsx", code: panel(ALONE, "const swap = (next) => { setTip(false); setMenu(next); };"), errors: [{ messageId: "booleanStateSoup" }] },
    { name: "two setters handed to other code", filename: "src/panel.tsx", code: panel(ALONE, "connect({ onMenu: setMenu, onTip: setTip });"), errors: [{ messageId: "booleanStateSoup" }] },
    { name: "two setters in a list of arguments", filename: "src/panel.tsx", code: panel(ALONE, "reset([setMenu, setTip]);"), errors: [{ messageId: "booleanStateSoup" }] },
    { name: "two setters passed as arguments", filename: "src/panel.tsx", code: panel(ALONE, "connect(setMenu); connect(setTip);"), errors: [{ messageId: "booleanStateSoup" }] },
    { name: "two flags whose setters are never used", filename: "src/panel.tsx", code: panel("const a = () => setMenu(true); const b = () => setTip(true);"), errors: [{ messageId: "booleanStateSoup" }] },
    ...[
      "boolean | { reason: never }", "boolean | { reason: string }", "(true | false) | string",
      "false | Flag | string", "false | {}", "false | { 'valueOf': () => boolean }", "false | { valueOf: () => boolean }",
      "false | { toString(): string; detail?: string }", "false | { detail?: string; valueOf: () => boolean }",
      "false | keyof { error: unknown }", "false | keyof string[]",
      "false | keyof {}", "false | (Flag & string)", "false | { [key: string]: unknown }",
      "false | (true & true)", "false | { [key]: () => boolean }", "| false",
    ].map((state) => ({
      name: `does not infer a single sentinel for ${state}`,
      filename: "src/components/preview.tsx",
      options: [{ max: 2 }],
      code: `import { useState } from 'react';
        type Flag = boolean;
        const key = 'valueOf';
        export function usePreview() {
          const [failed] = useState<${state}>(false);
          const [expanded] = useState(true);
          return { failed, expanded };
        }`,
      errors: [{ messageId: "booleanStateSoup" }],
    })),
    {
      name: "boolean aliases and literal unions still count at the correct position after a payload",
      filename: "src/components/preview.tsx",
      code: `import { useState } from 'react';
        type Flag = boolean;
        export function usePreview() {
          const [failure] = useState<false | { error: unknown }>(false);
          const [open] = useState<true | false>(false);
          const [saving] = useState<Flag>(true);
          const [dirty] = useState<Flag | false>(false);
          const [submitted] = useState(true);
          return { failure, open, saving, dirty, submitted };
        }`,
      errors: [{ messageId: "booleanStateSoup", line: 8 }],
    },
    {
      name: "four boolean useState calls trigger default max",
      filename: "src/components/clone-voice.tsx",
      code: "import { useState } from 'react'; export function CloneVoice() { const [open] = useState(false); const [recording] = useState(false); const [submitting] = useState(false); const [confirmed] = useState(true); return <div>{String(open && recording && submitting && confirmed)}</div>; }",
      errors: [{ messageId: "booleanStateSoup" }],
    },
    {
      name: "typed useState<boolean> counts toward threshold",
      filename: "src/components/sheet.tsx",
      code: "import { useState } from 'react'; export function Sheet({ init }: { init: boolean }) { const [a] = useState(false); const [b] = useState<boolean>(init); const [c] = useState(true); const [d] = useState(false); return <div>{String(a && b && c && d)}</div>; }",
      errors: [{ messageId: "booleanStateSoup" }],
    },
    {
      name: "custom max option of 3",
      filename: "src/components/sheet.tsx",
      options: [{ max: 3 }],
      code: "import { useState } from 'react'; export function Sheet() { const [a] = useState(false); const [b] = useState(false); const [c] = useState(false); return <div>{String(a && b && c)}</div>; }",
      errors: [{ messageId: "booleanStateSoup" }],
    },
    {
      name: "lazy boolean initializers and Boolean()/negation expressions count toward threshold",
      filename: "src/components/sheet.tsx",
      code: "import { useState } from 'react'; export function Sheet({ raw }: { raw: string }) { const [a] = useState(() => false); const [b] = useState(() => { return true; }); const [c] = useState(Boolean(raw)); const [d] = useState(!raw); return <div>{String(a && b && c && d)}</div>; }",
      errors: [{ messageId: "booleanStateSoup" }],
    },
    {
      name: "comparison initializers and computed React['useState'] count toward threshold",
      filename: "src/components/sheet.tsx",
      code: "import * as React from 'react'; export function Sheet({ items }: { items: string[] }) { const [a] = React['useState'](items.length > 0); const [b] = React['useState'](items[0] === 'x'); const [c] = React.useState(items !== null); const [d] = React.useState(false); return <div>{String(a && b && c && d)}</div>; }",
      errors: [{ messageId: "booleanStateSoup" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-boolean-state-soup"])).resolves.toBeGreaterThan(0);
});
