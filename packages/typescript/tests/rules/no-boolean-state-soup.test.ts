import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-boolean-state-soup.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-boolean-state-soup", rule, {
  valid: [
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
