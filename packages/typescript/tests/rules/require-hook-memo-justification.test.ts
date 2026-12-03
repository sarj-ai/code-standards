import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-hook-memo-justification.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const HEAD = "import { useMemo, useCallback } from 'react';\n";
const missing = [{ messageId: "requireMemoJustification" }];

ruleTester().run("require-hook-memo-justification", rule, {
  valid: [
    { name: "comment above names reference equality", code: `${HEAD}function F() {\n  // Reference equality: Child is memoized on this callback.\n  const go = useCallback(() => 1, []);\n}` },
    { name: "comment names profiling", code: `${HEAD}function F() {\n  /* Profiled: 30ms on 5k rows. */\n  const rows = useMemo(() => sort(data), [data]);\n}` },
    { name: "trailing comment on the call line", code: `${HEAD}function F() {\n  const go = useCallback(() => 1, []); // memo: stable identity for the effect\n}` },
    { name: "comment before the callback", code: `${HEAD}function F() {\n  const rows = useMemo(\n    // why: sorting is slow\n    () => sort(data),\n    [data],\n  );\n}` },
    { name: "comment above an exported statement", code: `${HEAD}// stable identity for the context value\nexport const value = useMemo(() => 1, []);` },
    { name: "not from react", code: "import { useMemo } from './local';\nfunction F() { const a = useMemo(() => 1, []); }" },
    { name: "other hook", code: `${HEAD}function F() { const a = useRef(0); }` },
    { name: "doc comment above", code: `${HEAD}function F() {\n  /** Profiled: the sort is slow. */\n  const a = useMemo(() => sort(d), [d]);\n}` },
    { name: "test file", filename: "form.test.tsx", code: `${HEAD}function F() { const a = useMemo(() => 1, []); }` },
    { name: "custom marker", options: [{ marker: "PERF-\\d+" }], code: `${HEAD}function F() {\n  // PERF-12 measured\n  const a = useMemo(() => 1, []);\n}` },
  ],
  invalid: [
    { name: "bare useMemo", code: `${HEAD}function F() { const a = useMemo(() => 1, []); }`, errors: missing },
    { name: "bare useCallback", code: `${HEAD}function F() { const a = useCallback(() => 1, []); }`, errors: missing },
    { name: "comment does not justify", code: `${HEAD}function F() {\n  // compute the total\n  const a = useMemo(() => total(items), [items]);\n}`, errors: missing },
    { name: "comment too far above", code: `${HEAD}function F() {\n  // Reference equality for the child.\n\n  const a = useMemo(() => total(items), [items]);\n}`, errors: missing },
    { name: "namespace import", code: "import * as React from 'react';\nfunction F() { const a = React.useMemo(() => 1, []); }", errors: missing },
    { name: "default React import", code: "import React from 'react';\nfunction F() { const a = React.useCallback(() => 1, []); }", errors: missing },
    { name: "aliased import", code: "import { useMemo as memoize } from 'react';\nfunction F() { const a = memoize(() => 1, []); }", errors: missing },
    { name: "justification for another statement", code: `${HEAD}function F() {\n  // Reference equality for b.\n  const b = useMemo(() => 2, []);\n  const a = useMemo(() => 1, []);\n}`, errors: missing },
    { name: "generic call", code: `${HEAD}function F() { const a = useMemo<number>(() => 1, []); }`, errors: missing },
    { name: "return statement", code: `${HEAD}function useThing() { return useMemo(() => ({ a: 1 }), []); }`, errors: missing },
    { name: "custom marker rejects default words", options: [{ marker: "PERF-\\d+" }], code: `${HEAD}function F() {\n  // Reference equality\n  const a = useMemo(() => 1, []);\n}`, errors: missing },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-hook-memo-justification"])).resolves.toBeGreaterThan(0);
});
