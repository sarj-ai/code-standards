import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-hook-memo-justification.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const HEAD = "import { useMemo, useCallback } from 'react';\n";
const REF_GETTER = [
  "import { useCallback, useEffect, useRef } from 'react';",
  "function F() {",
  "  const alive = useRef(true);",
  "  const read = CURRENT_GETTER;",
  "  const refresh = useCallback(() => reload(alive.current), [alive]);",
  "  useEffect(refresh, [refresh]);",
  "  return read();",
  "}",
].join("\n");
const missing = [{ messageId: "requireMemoJustification" }];

ruleTester({ lang: "tsx" }).run("require-hook-memo-justification", rule, {
  valid: [
    { name: "plain ref getter stays unchanged", code: REF_GETTER.replace("CURRENT_GETTER", "() => alive.current") },
    { name: "comment above names reference equality", code: `${HEAD}function F() {\n  // Reference equality: Child is memoized on this callback.\n  const go = useCallback(() => 1, []);\n}` },
    { name: "comment names profiling", code: `${HEAD}function F() {\n  /* Profiled: 30ms on 5k rows. */\n  const rows = useMemo(() => sort(data), [data]);\n}` },
    { name: "trailing comment on the call line", code: `${HEAD}function F() {\n  const go = useCallback(() => 1, []); // memo: stable identity for the effect\n}` },
    { name: "comment before the callback", code: `${HEAD}function F() {\n  const rows = useMemo(\n    // why: sorting is slow\n    () => sort(data),\n    [data],\n  );\n}` },
    { name: "comment above an exported statement", code: `${HEAD}// stable identity for the context value\nexport const value = useMemo(() => 1, []);` },
    { name: "comment block with a disable line under it", code: `${HEAD}function F() {\n  // Profiled: 30ms on 5k rows.\n  // eslint-disable-next-line react-hooks/exhaustive-deps\n  const rows = useMemo(() => sort(data), [data]);\n}` },
    { name: "marker on the first line of a two-line comment", code: `${HEAD}function F() {\n  // expensive: sorts 5k rows,\n  // so keep it out of render.\n  const rows = useMemo(() => sort(data), [data]);\n}` },
    { name: "memo word names the reason", code: `${HEAD}function F() {\n  // Child is wrapped in React.memo, keep the handler stable.\n  const go = useCallback(() => 1, []);\n}` },
    { name: "perf marker", code: `${HEAD}function F() {\n  // perf: avoids a 40ms recompute\n  const a = useMemo(() => 1, []);\n}` },
    { name: "callback used in an effect dependency array", code: `${HEAD}function F() { const load = useCallback(() => 1, []); useEffect(() => { load(); }, [load]); }` },
    { name: "value passed to a context provider", code: `${HEAD}function F() { const value = useMemo(() => ({ a: 1 }), []); return <Ctx.Provider value={value}>x</Ctx.Provider>; }` },
    { name: "object literal around the memo in a provider value", code: `${HEAD}function F() { const a = useMemo(() => 1, []); return <ThemeProvider value={{ a }}>x</ThemeProvider>; }` },
    { name: "handler passed to a React.memo child", code: `import { memo, useCallback } from 'react';\nconst Child = memo(function Child(p) { return null; });\nfunction F() { const go = useCallback(() => 1, []); return <Child onPick={go} />; }` },
    { name: "result returned from a custom hook", code: `${HEAD}function useThing() { return useMemo(() => ({ a: 1 }), []); }` },
    { name: "memo returned in an object from a custom hook", code: `${HEAD}function useThing() { const api = useCallback(() => 1, []); return { api }; }` },
    { name: "callback ref", code: `${HEAD}function F() { const attach = useCallback((node) => { register(node); }, []); return <audio ref={attach} />; }` },
    { name: "callback ref forwarded through a Ref prop", code: `${HEAD}function F() { const read = useCallback((handle) => { set(handle); }, []); return <Panel blockRef={read} />; }` },
    { name: "value passed to a context bridge component", code: `${HEAD}function F() { const value = useMemo(() => ({ session }), [session]); return <AuthBridge value={value}>x</AuthBridge>; }` },
    { name: "callback passed to a provider prop", code: `${HEAD}function F() { const refresh = useCallback(() => { reload(); }, []); return <AnswersProvider refresh={refresh}>x</AnswersProvider>; }` },
    { name: "argument of a custom hook", code: `${HEAD}function F() { const update = useCallback((v) => set(v), []); const s = useRefresh(client, update); }` },
    { name: "object property argument of a custom hook", code: `${HEAD}function F() { const base = useMemo(() => build(a), [a]); useFormReset({ initialValues: base }); }` },
    { name: "array argument of a custom hook", code: `${HEAD}function F() { const names = useMemo(() => ["a", b], [b]); useWatch({ control, name: names }); }` },
    { name: "not from react", code: "import { useMemo } from './local';\nfunction F() { const a = useMemo(() => 1, []); }" },
    { name: "other hook", code: `${HEAD}function F() { const a = useRef(0); }` },
    { name: "doc comment above", code: `${HEAD}function F() {\n  /** Profiled: the sort is slow. */\n  const a = useMemo(() => sort(d), [d]);\n}` },
    { name: "test file", filename: "form.test.tsx", code: `${HEAD}function F() { const a = useMemo(() => 1, []); }` },
    { name: "custom marker", options: [{ marker: "PERF-\\d+" }], code: `${HEAD}function F() {\n  // PERF-12 measured\n  const a = useMemo(() => 1, []);\n}` },
    { name: "computed React.memo child", code: "import * as React from 'react';\nconst Child = React['memo'](function Child(p) { return null; });\nfunction F() { const go = React['useCallback'](() => 1, []); return <Child onPick={go} />; }" },
    { name: "computed custom hook call argument", code: `${HEAD}import * as Hooks from './hooks';\nfunction F() { const update = useCallback((v) => set(v), []); return Hooks['useRefresh'](update); }` },
    { name: "aliased useEffect dependency array", code: `import { useCallback, useEffect as runEffect } from 'react';\nfunction F() { const load = useCallback(() => 1, []); runEffect(() => { load(); }, [load]); }` },
    { name: "useImperativeHandle dependency array", code: `import { useCallback, useImperativeHandle } from 'react';\nfunction F(ref) { const focus = useCallback(() => 1, []); useImperativeHandle(ref, () => ({ focus }), [focus]); }` },
    { name: "aliased useMemo dependency array", code: `import { useMemo as memoize } from 'react';\nfunction F(x) { const a = memoize(() => ({ x }), [x]); // Reference equality: downstream consumer.\nconst b = memoize(() => ({ a }), [a]); return b; }` },
    { name: "const-asserted effect dependency array", code: `import { useCallback, useEffect } from 'react';\nfunction F() { const load = useCallback(() => 1, []); useEffect(() => { load(); }, [load] as const); }` },
    { name: "const-asserted tuple returned from custom hook", code: `${HEAD}function useThing(state) { const api = useCallback(() => 1, []); return [state, api] as const; }` },
    { name: "typed object literal in provider value", code: `${HEAD}function F() { const a = useMemo(() => 1, []); return <Ctx.Provider value={{ a } as CtxValue}>x</Ctx.Provider>; }` },
    { name: "conditional and member expressions inside effect dependency array", code: `import { useCallback, useEffect, useMemo } from 'react';\nfunction F(enabled, fallback) { const cb = useCallback(() => 1, []); const parsed = useMemo(() => ({ filters: [1] }), []); useEffect(() => { cb(); }, [enabled ? cb : fallback, parsed.filters]); }` },
  ],
  invalid: [
    {
      name: "unwrap a local React ref getter that is only called",
      code: REF_GETTER.replace("CURRENT_GETTER", "useCallback(() => alive.current, [])"),
      output: REF_GETTER.replace("CURRENT_GETTER", "() => alive.current"),
      errors: missing,
    },
    {
      name: "keep the hook when the getter can escape",
      code: REF_GETTER.replace("CURRENT_GETTER", "useCallback(() => alive.current, [])").replace("return read();", "return { read };"),
      output: null,
      errors: missing,
    },
    {
      name: "keep the hook when the ref comes from the current render's props",
      code: REF_GETTER.replace("CURRENT_GETTER", "useCallback(() => alive.current, [])").replace("useRef(true)", "props.alive"),
      output: null,
      errors: missing,
    },
    {
      name: "keep the hook when the ref is declared after the getter",
      code: REF_GETTER.replace(
        "  const alive = useRef(true);\n  const read = CURRENT_GETTER;",
        "  const read = useCallback(() => alive.current, []);\n  const observed = readNow && read();\n  const alive = useRef(true);",
      ),
      output: null,
      errors: missing,
    },
    {
      name: "keep the hook when a callee assertion changes the callback type",
      code: REF_GETTER.replace(
        "CURRENT_GETTER",
        "(useCallback as (fn: () => boolean, deps: readonly unknown[]) => (value: number) => boolean)(() => alive.current, [])",
      ).replace("return read();", "return read(1);"),
      output: null,
      errors: missing,
    },
    {
      name: "a React reducer initializer array does not track memo identity",
      code: "import { useMemo, useReducer } from 'react';\nfunction F() { const value = useMemo(() => build(), []); useReducer(reducer, [value]); }",
      errors: missing,
    },
    {
      name: "a React state initializer array does not track memo identity",
      code: "import { useMemo, useState as useValue } from 'react';\nfunction F() { const value = useMemo(() => build(), []); useValue([value]); }",
      errors: missing,
    },
    { name: "bare useMemo", code: `${HEAD}function F() { const a = useMemo(() => 1, []); }`, errors: missing },
    { name: "bare useCallback", code: `${HEAD}function F() { const a = useCallback(() => 1, []); }`, errors: missing },
    { name: "comment does not justify", code: `${HEAD}function F() {\n  // compute the total\n  const a = useMemo(() => total(items), [items]);\n}`, errors: missing },
    { name: "comment too far above", code: `${HEAD}function F() {\n  // Reference equality for the child.\n\n  const a = useMemo(() => total(items), [items]);\n}`, errors: missing },
    { name: "namespace import", code: "import * as React from 'react';\nfunction F() { const a = React.useMemo(() => 1, []); }", errors: missing },
    { name: "default React import", code: "import React from 'react';\nfunction F() { const a = React.useCallback(() => 1, []); }", errors: missing },
    { name: "aliased import", code: "import { useMemo as memoize } from 'react';\nfunction F() { const a = memoize(() => 1, []); }", errors: missing },
    { name: "justification for another statement", code: `${HEAD}function F() {\n  // Reference equality for b.\n  const b = useMemo(() => 2, []);\n  const a = useMemo(() => 1, []);\n}`, errors: missing },
    { name: "generic call", code: `${HEAD}function F() { const a = useMemo<number>(() => 1, []); }`, errors: missing },
    { name: "return statement outside a hook", code: `${HEAD}function compute() { return useMemo(() => ({ a: 1 }), []); }`, errors: missing },
    { name: "bare identity is not a reason", code: `${HEAD}function F() {\n  // user identity lookup\n  const a = useMemo(() => find(user), [user]);\n}`, errors: missing },
    { name: "callback passed to a plain component", code: `${HEAD}function F() { const go = useCallback(() => 1, []); return <Plain onPick={go} />; }`, errors: missing },
    { name: "value passed to a non-provider attribute", code: `${HEAD}function F() { const v = useMemo(() => 1, []); return <Ctx.Provider other={v}>x</Ctx.Provider>; }`, errors: missing },
    { name: "value passed to an intrinsic element", code: `${HEAD}function F() { const v = useMemo(() => format(n), [n]); return <input value={v} />; }`, errors: missing },
    { name: "initial state of useState", code: `${HEAD}function F() { const v = useMemo(() => build(n), [n]); const [s] = useState(v); }`, errors: missing },
    { name: "memoized callback called inside a custom hook argument", code: `${HEAD}function F() { const f = useCallback(() => 1, []); useThing(f()); }`, errors: missing },
    { name: "plain function argument", code: `${HEAD}function F() { const f = useCallback(() => 1, []); register(f); }`, errors: missing },
    { name: "plain function array argument is not a dependency list", code: `${HEAD}function F() { const f = useCallback(() => 1, []); register([f]); }`, errors: missing },
    { name: "useEffect setup argument without dependency listing", code: `import { useCallback, useEffect } from 'react';\nfunction F() { const load = useCallback(() => { work(); }, []); useEffect(load, []); }`, errors: missing },
    { name: "useImperativeHandle createHandle argument without dependency listing", code: `import { useCallback, useImperativeHandle } from 'react';\nfunction F(ref) { const create = useCallback(() => ({ focus() {} }), []); useImperativeHandle(ref, create, []); }`, errors: missing },
    { name: "useReducer aliased as useEffect still does not track array identity", code: `import { useMemo, useReducer as useEffect } from 'react';\nfunction F() { const value = useMemo(() => build(), []); useEffect(reducer, [value]); }`, errors: missing },
    { name: "useEffectEvent does not need useCallback", code: `import { useCallback, useEffectEvent } from 'react';\nfunction F() { const onTick = useCallback(() => 1, []); useEffectEvent(onTick); }`, errors: missing },
    { name: "aliased useEffectEvent does not need useCallback", code: `import { useCallback, useEffectEvent as makeEvent } from 'react';\nfunction F() { const onTick = useCallback(() => 1, []); makeEvent(onTick); }`, errors: missing },
    { name: "useActionState initial value does not track identity", code: `import { useMemo, useActionState } from 'react';\nfunction F() { const initial = useMemo(() => ({ count: 0 }), []); useActionState(step, initial); }`, errors: missing },
    { name: "memo used only as conditional test in provider value", code: `${HEAD}function F() { const ready = useMemo(() => check(a), [a]); return <Ctx.Provider value={ready ? 'yes' : 'no'}>x</Ctx.Provider>; }`, errors: missing },
    { name: "memo used only as computed property key in provider value", code: `${HEAD}function F() { const key = useMemo(() => buildKey(a), [a]); return <Ctx.Provider value={{ [key]: 1 }}>x</Ctx.Provider>; }`, errors: missing },
    { name: "custom marker rejects default words", options: [{ marker: "PERF-\\d+" }], code: `${HEAD}function F() {\n  // Reference equality\n  const a = useMemo(() => 1, []);\n}`, errors: missing },
    { name: "computed namespace useMemo", code: "import * as React from 'react';\nfunction F() { const a = React['useMemo'](() => 1, []); }", errors: [{ messageId: "requireMemoJustification", data: { hook: "useMemo" } }] },
    { name: "computed default React useCallback", code: "import React from 'react';\nfunction F() { const a = React['useCallback'](() => 1, []); }", errors: [{ messageId: "requireMemoJustification", data: { hook: "useCallback" } }] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-hook-memo-justification"])).resolves.toBeGreaterThan(0);
});
