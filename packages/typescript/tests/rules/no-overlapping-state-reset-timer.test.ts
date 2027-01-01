import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-overlapping-state-reset-timer.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const IMPORT = "import { useCallback, useMemo, useRef, useState, useEffect, useLayoutEffect, useInsertionEffect } from 'react';";
const STATE = "const [active, update] = useState(false);";
const RESET = "setTimeout(() => update(false), 2000);";
const HANDLER = `function show() { update(true); ${RESET} }`;
const ERROR = { messageId: "noOverlappingStateResetTimer" };

function view(body: string, state = STATE, imports = IMPORT): string {
  return `${imports} export function View() { ${state} ${body} return null; }`;
}

ruleTester({ lang: "tsx" }).run("no-overlapping-state-reset-timer", rule, {
  valid: [
    { name: "same boolean value", code: view(`function show() { update(false); ${RESET} }`) },
    { name: "same string value with different literal syntax", code: view("function show() { update('idle'); setTimeout(() => update(`idle`), 2000); }", "const [active, update] = useState('idle');") },
    { name: "same value through a named constant", code: view("function show() { update(IDLE); setTimeout(() => update('idle'), 2000); }", "const IDLE = 'idle'; const [active, update] = useState(IDLE);") },
    { name: "named reset value that is not a literal", code: view("function show() { update('done'); setTimeout(() => update(IDLE), 2000); }", "const IDLE = initial(); const [active, update] = useState(IDLE);") },
    { name: "mutable named reset value", code: view("function show() { update('done'); setTimeout(() => update(idle), 2000); }", "let idle = 'idle'; const [active, update] = useState(idle);") },
    { name: "earlier setter in a distinct function", code: view(`function start() { update(true); } function reset() { ${RESET} }`) },
    { name: "earlier setter in nested callback", code: view(`function show() { queueMicrotask(() => update(true)); ${RESET} }`) },
    { name: "setter after timeout", code: view(`function show() { ${RESET} update(true); }`) },
    { name: "updater function", code: view("function show() { update(true); setTimeout(() => update(current => !current), 2000); }") },
    { name: "stored timer handle", code: view("function show() { update(true); const timer = setTimeout(() => update(false), 2000); return timer; }") },
    { name: "returned timer handle", code: view("function show() { update(true); return setTimeout(() => update(false), 2000); }") },
    { name: "timer handle assigned to ref", code: view("function show() { update(true); ref.current = setTimeout(() => update(false), 2000); }") },
    { name: "shadowed timeout", code: view(`function show(setTimeout: Function) { update(true); ${RESET} }`) },
    { name: "shadowed global receiver", code: view("function show(window: Window) { update(true); window.setTimeout(() => update(false), 2000); }") },
    { name: "callback performs other work", code: view("function show() { update(true); setTimeout(() => { update(false); log(); }, 2000); }") },
    { name: "non-React useState", code: view(HANDLER, STATE, "import { useState } from './store';") },
    { name: "non-React setter with React import", code: view(HANDLER, STATE, "import { useState } from './store'; import { useEffect } from 'react';") },
    { name: "generator callback never executes its body", code: view("function show() { update(true); setTimeout(function* () { update(false); }, 2000); }") },
    { name: "callback reference", code: view("function show() { update(true); const reset = () => update(false); setTimeout(reset, 2000); }") },
    { name: "interval", code: view("function show() { update(true); setInterval(() => update(false), 2000); }") },
    { name: "shadowed setter", code: view("function show() { update(true); setTimeout((update: (value: boolean) => void) => update(false), 2000); }") },
    { name: "shadowed undefined", code: view("function show(undefined: boolean) { update(true); setTimeout(() => update(undefined), 2000); }") },
    { name: "different state", code: view(`function show() { mark(true); ${RESET} }`, `${STATE} const [other, mark] = useState(false);`) },
    { name: "mutable tuple", code: view(HANDLER, "let [active, update] = useState(false);") },
    { name: "effect callback", code: view(`useEffect(() => { update(true); ${RESET} }, []);`) },
    { name: "layout effect callback", code: view(`useLayoutEffect(() => { update(true); ${RESET} }, []);`) },
    { name: "insertion effect callback", code: view(`useInsertionEffect(() => { update(true); ${RESET} }, []);`) },
    { name: "nested inside an effect", code: view(`useEffect(() => { ${HANDLER} show(); }, []);`) },
    { name: "effect cleanup and token", code: view("useEffect(() => { const timer = setTimeout(() => update(current => current === token ? null : current), 2000); return () => clearTimeout(timer); }, [token]); function show() { update(Symbol()); }", "const [token, update] = useState<symbol | null>(null);") },
    { name: "test file", filename: "view.test.tsx", code: view(HANDLER) },
    { name: "generated file", code: `// @generated\n${view(HANDLER)}` },
  ],
  invalid: [
    { name: "async feedback handler", code: view("async function show() { await act(); update(true); notify(); setTimeout(() => { update(false); }, 2000); }"), errors: [ERROR] },
    { name: "two reset sites in try and catch", code: view("async function show() { try { await act(); update('done'); setTimeout(() => { update('idle'); }, 2000); } catch { update('failed'); setTimeout(() => update('idle'), 2000); } }", "const [status, update] = useState('idle');"), errors: [ERROR, ERROR] },
    { name: "reset to a named constant", code: `const IDLE = 'idle'; ${view("async function show() { try { await act(); update('done'); } catch { update('failed'); } setTimeout(() => { update(IDLE); }, 2000); }", "const [status, update] = useState(IDLE);")}`, errors: [ERROR] },
    { name: "window receiver", code: view("function show() { update(true); window.setTimeout(() => update(false), 1500); }"), errors: [ERROR] },
    { name: "globalThis receiver and function expression", code: view("function show() { update(true); globalThis.setTimeout(function () { update(false); }, 2000); }"), errors: [ERROR] },
    { name: "self receiver and computed property", code: view("function show() { update(true); self['setTimeout'](() => update(false), 2000); }"), errors: [ERROR] },
    { name: "synchronous feedback handler", code: view(HANDLER), errors: [ERROR] },
    { name: "renamed React import", code: view(HANDLER, "const [active, update] = state(false);", "import { useState as state } from 'react';"), errors: [ERROR] },
    { name: "React namespace import and null", code: view("function show() { update('done'); setTimeout(() => update(null), 2000); }", "const [active, update] = React.useState<string | null>(null);", "import * as React from 'react';"), errors: [ERROR] },
    { name: "undefined literal", code: view("function show() { update(1); setTimeout(() => update(undefined), 2000); }", "const [active, update] = useState<number | undefined>(undefined);"), errors: [ERROR] },
    { name: "static template value", code: view("function show() { update('done'); setTimeout(() => update(`idle`), 2000); }", "const [active, update] = useState('idle');"), errors: [ERROR] },
    { name: "non-React effect name", code: view(`useEffect(() => { update(true); ${RESET} }, []);`, STATE, "import { useState } from 'react'; import { useEffect } from './local';"), errors: [ERROR] },
  ],
});

const PICKED = "const [picked, pick] = useState<string | null>(null);";
const UNPICK = "setTimeout(() => pick(null), 2000);";

function picker(body: string, parameters = "id: string", state = PICKED): string {
  return view(`async function show(${parameters}) { ${body} }`, state);
}

ruleTester({ lang: "tsx" }).run("no-overlapping-state-reset-timer values known at run time", rule, {
  valid: [
    { name: "timer replaced", code: picker("clearTimeout(timer.current); pick(id); timer.current = setTimeout(() => pick(null), 2000);") },
    { name: "updater as the earlier value", code: picker(`pick(current => current ?? id); ${UNPICK}`) },
    { name: "function expression as the earlier value", code: picker(`pick(function (current) { return current ?? id; }); ${UNPICK}`) },
    { name: "updater held in a const", code: picker(`const next = (current: string | null) => current ?? id; pick(next); ${UNPICK}`) },
    { name: "updater declared by name", code: picker(`function next() { return id; } pick(next); ${UNPICK}`) },
    { name: "imported value may be the reset or an updater", code: `import { NEXT } from './values'; ${picker(`pick(NEXT); ${UNPICK}`)}` },
    { name: "updater guard in the reset", code: picker("pick(id); setTimeout(() => pick(current => current === id ? null : current), 2000);") },
    { name: "one item added and removed", code: picker("pick(list => [...list, id]); setTimeout(() => pick(list => list.filter(item => item !== id)), 2000);", "id: string", "const [list, pick] = useState<string[]>([]);") },
    { name: "possible boolean before a boolean reset", code: view(`function show(next: boolean) { update(next); ${RESET} }`) },
    { name: "negated state before a boolean reset", code: view(`function show() { update(!active); ${RESET} }`) },
    { name: "conditional whose known outcome is the reset", code: view(`function show(next: boolean) { update(next ? false : ready()); ${RESET} }`) },
    { name: "const conditional whose outcomes are the reset", code: picker(`const next = id ? null : null; pick(next); ${UNPICK}`) },
    { name: "no earlier update", code: picker(UNPICK) },
    { name: "no delay", code: picker("pick(id); setTimeout(() => pick(null));") },
    { name: "zero delay", code: picker("pick(id); setTimeout(() => pick(null), 0);") },
    { name: "update in a branch that returns", code: picker(`if (id) { pick(id); return; } ${UNPICK}`) },
    { name: "update in a nested branch that throws", code: picker(`if (id) { if (ready) { pick(id); } throw new Error(id); } ${UNPICK}`) },
    { name: "update and timer in separate branches", code: picker(`if (id) { pick(id); } else { ${UNPICK} }`) },
    { name: "update and timer in separate cases", code: picker(`switch (id) { case 'a': pick(id); break; default: ${UNPICK} }`) },
    { name: "timer only after the update failed", code: picker(`try { pick(id); await save(id); } catch { ${UNPICK} }`) },
    { name: "early return while the state is set", code: picker(`if (picked !== null) return; pick(id); ${UNPICK}`) },
    { name: "early return in a block around a nested timer", code: picker(`if (picked) { return; } try { pick(id); await save(id); ${UNPICK} } catch { log(); }`) },
    { name: "early return through a derived const", code: picker(`if (busy) return; pick(id); ${UNPICK}`, "id: string", `${PICKED} const shown = picked !== null; const busy = shown || loading;`) },
    { name: "timer started only while the state is empty", code: picker(`if (picked === null) { pick(id); ${UNPICK} }`) },
    { name: "effect callback", code: view(`useEffect(() => { pick(id); ${UNPICK} }, [id]);`, PICKED) },
    { name: "test file", filename: "view.test.tsx", code: picker(`pick(id); ${UNPICK}`) },
  ],
  invalid: [
    { name: "parameter", code: picker(`pick(id); ${UNPICK}`), errors: [ERROR] },
    { name: "object", code: picker(`pick({ id }); ${UNPICK}`), errors: [ERROR] },
    { name: "object before a boolean reset", code: view(`function show(id: string) { update({ id }); ${RESET} }`), errors: [ERROR] },
    { name: "array before a boolean reset", code: view(`function show(id: string) { update([id]); ${RESET} }`), errors: [ERROR] },
    { name: "template before a boolean reset", code: view(`function show(id: string) { update(\`Saved \${id}\`); ${RESET} }`), errors: [ERROR] },
    { name: "call result", code: picker(`pick(translate(id)); ${UNPICK}`), errors: [ERROR] },
    { name: "member of a caught error", code: picker(`try { await save(id); } catch (error) { pick(error.message); ${UNPICK} }`), errors: [ERROR] },
    { name: "conditional with two constants", code: picker("pick(id ? 'copied' : 'failed'); setTimeout(() => pick('idle'), 2000);"), errors: [ERROR] },
    { name: "conditional with one boolean outcome that differs", code: view(`function show(next: boolean) { update(next ? true : false); ${RESET} }`), errors: [ERROR] },
    { name: "const computed from the parameter", code: picker(`const next = id.trim(); pick(next); ${UNPICK}`), errors: [ERROR] },
    { name: "update in a branch that goes on to the timer", code: picker(`if (id) { pick(id); } else { log(); } ${UNPICK}`), errors: [ERROR] },
    { name: "both in one case", code: picker(`switch (id) { case 'a': pick(id); ${UNPICK} break; }`), errors: [ERROR] },
    { name: "early return on something else", code: picker(`if (!id || busy) return; pick(id); ${UNPICK}`, "id: string", `${PICKED} const [busy] = useState(false);`), errors: [ERROR] },
    { name: "condition on the state that does not exit", code: picker(`if (picked) { log(); } pick(id); ${UNPICK}`), errors: [ERROR] },
  ],
});

const BUTTON = "<button onClick={() => show(id)}>{id}</button>";

function rows(jsx: string, constant = false, body = ""): string {
  const update = constant ? "pick('set');" : "pick(id);";
  return `${IMPORT} export function Rows({ ids }: { ids: string[] }) { ${PICKED} const show = (id: string) => { ${body} ${update} ${UNPICK} }; return <>{ids.map(id => ${jsx})}</>; }`;
}

ruleTester({ lang: "tsx" }).run("no-overlapping-state-reset-timer controls gated by the state", rule, {
  valid: [
    ...[false, true].flatMap((constant) => {
      const kind = constant ? "constant" : "run-time value";
      return [
        { name: `rendered only while idle: ${kind}`, code: rows(`picked === null ? ${BUTTON} : <p>{picked}</p>`, constant) },
        { name: `rendered after a logical test: ${kind}`, code: rows(`picked === null && ${BUTTON}`, constant) },
        { name: `handler attached only while idle: ${kind}`, code: rows("<button onClick={picked === null ? () => show(id) : undefined}>{id}</button>", constant) },
        { name: `disabled while set: ${kind}`, code: rows("<button disabled={picked !== null} onClick={() => show(id)}>{id}</button>", constant) },
        { name: `early return: ${kind}`, code: rows(BUTTON, constant, "if (picked) return;") },
        { name: `early return through a local function: ${kind}`, code: rows(BUTTON, constant, "const free = () => picked === null; if (!free()) return;") },
        { name: `once-only ref: ${kind}`, code: rows(BUTTON, constant, "if (seen.current) return; seen.current = true;").replace("const show", "const seen = useRef(false); const show") },
      ];
    }),
    { name: "declared functions", code: picker(`if (!free()) return; pick(id); ${UNPICK}`, "id: string", `${PICKED} function free() { return picked === null; }`) },
    { name: "busy ref released with the reset", code: rows(BUTTON, false, "if (seen.current) return; seen.current = true; setTimeout(() => { seen.current = false; }, 2000);").replace("const show", "const seen = useRef(false); const show") },
    { name: "busy ref tested with another condition", code: rows(BUTTON, false, "if (seen.current || !id) return; seen.current = true;").replace("const show", "const seen = useRef(false); const show") },
    { name: "busy ref compared with true", code: rows(BUTTON, false, "if (seen.current === true) return; seen.current = true;").replace("const show", "const seen = useRef(false); const show") },
    { name: "busy ref in an enclosing condition", code: picker(`if (!seen.current) { seen.current = true; pick(id); ${UNPICK} }`, "id: string", `${PICKED} const seen = useRef(false);`) },
    { name: "loose comparison with null", code: rows("<button disabled={picked != null} onClick={() => show(id)}>{id}</button>").replace("pick(null)", "pick(undefined)") },
    { name: "disabled for every value the state gets", code: view(`const show = () => { update('a'); setTimeout(() => update(null), 2000); }; const other = () => update('b'); return <button disabled={active === 'a' || active === 'b'} onClick={show} />;`, "const [active, update] = useState<string | null>(null);") },
    { name: "case after one that exits", code: picker(`switch (picked) { case 'a': return; case null: pick(id); ${UNPICK} }`) },
    { name: "rendered in the alternate of a test", code: rows(`picked ? <p>{picked}</p> : ${BUTTON}`) },
    { name: "hidden by a logical or", code: rows(`picked || ${BUTTON}`) },
    { name: "state set before the wait", code: picker(`if (picked) return; pick('saving'); await save(); pick('saved'); ${UNPICK}`) },
    { name: "state set before a promise callback", code: picker(`if (picked) return; pick('saving'); save().then(() => { pick('saved'); ${UNPICK} });`) },
    { name: "busy ref cleared by another handler", code: picker(`if (seen.current) return; seen.current = true; pick(id); ${UNPICK}`, "id: string", `${PICKED} const seen = useRef(false); const restart = () => { seen.current = false; };`) },
    { name: "switch on the state", code: picker(`switch (picked) { case null: pick(id); ${UNPICK} break; default: }`) },
    { name: "handler wrapped in useCallback", code: view(`const show = useCallback(() => { update(true); ${RESET} }, []); return <button disabled={active} onClick={show} />;`) },
  ],
  invalid: [
    { name: "constant update keeps its report without a delay", code: view("function show() { update(true); setTimeout(() => update(false)); }"), errors: [ERROR] },
    { name: "early return for the same row through a const", code: rows(BUTTON, false, "const mine = picked === id; if (mine) return;"), errors: [ERROR] },
    { name: "handler runs in the test itself", code: rows("<button onClick={() => { if (show(id) || picked !== null) log(); }}>{id}</button>"), errors: [ERROR] },
    { name: "unmount flag", code: view(`const gone = useRef(false); useEffect(() => () => { gone.current = true; }, []); async function show() { await save(); if (gone.current) return; update(true); ${RESET} }`), errors: [ERROR] },
    { name: "busy ref set after a wait", code: rows(BUTTON, false, "if (seen.current) return; await save(); seen.current = true;").replace("(id: string) =>", "async (id: string) =>").replace("const show", "const seen = useRef(false); const show"), errors: [ERROR] },
    { name: "busy ref set in one branch only", code: rows(BUTTON, false, "if (seen.current) return; if (id) { seen.current = true; }").replace("const show", "const seen = useRef(false); const show"), errors: [ERROR] },
    { name: "answer of a request that sends the state", code: picker("const res = await send(picked); if (!res.ok) return; pick('saved'); setTimeout(() => pick(null), 2000);"), errors: [ERROR] },
    { name: "each button disabled for its own literal", code: view(`const a = () => { pick('a'); ${UNPICK} }; const b = () => { pick('b'); ${UNPICK} }; return <><button disabled={picked === 'a'} onClick={a} /><button disabled={picked === 'b'} onClick={b} /></>;`, PICKED), errors: [ERROR, ERROR] },
    { name: "disabled for a key built from the row", code: rows("<button disabled={picked === `row-${id}`} onClick={() => show(`row-${id}`)}>{id}</button>"), errors: [ERROR] },
    { name: "disabled for a key held in a const", code: rows("<button onClick={() => { const key = `row-${id}`; if (picked === key) return; show(key); }}>{id}</button>"), errors: [ERROR] },
    { name: "shown only while the state is set", code: rows(`picked && ${BUTTON}`), errors: [ERROR] },
    { name: "disabled when another condition holds too", code: rows("<button disabled={picked !== null && slow} onClick={() => show(id)}>{id}</button>"), errors: [ERROR] },
    { name: "case that another one falls through to", code: picker(`switch (picked) { case 'a': case null: pick(id); ${UNPICK} }`), errors: [ERROR] },
    { name: "setter handed to a child", code: view(`const show = () => { update('a'); setTimeout(() => update(null), 2000); }; return <Field set={update}><button disabled={active === 'a'} onClick={show} /></Field>;`, "const [active, update] = useState<string | null>(null);"), errors: [ERROR] },
    { name: "initializers that name each other", code: picker(`if (first) return; pick(id); ${UNPICK}`, "id: string", `${PICKED} const first = second; const second = first + picked;`), errors: [ERROR] },
    { name: "state guard before a wait", code: picker(`if (picked) return; await save(); pick('saved'); ${UNPICK}`), errors: [ERROR] },
    { name: "disabled control before a wait", code: view(`const show = async () => { await save(); pick('saved'); ${UNPICK} }; return <button disabled={picked !== null} onClick={show} />;`, PICKED), errors: [ERROR] },
    { name: "state guard before a promise callback", code: picker(`if (picked) return; save().then(() => { pick('saved'); ${UNPICK} });`), errors: [ERROR] },
    { name: "awaited value behind a state guard", code: picker(`if (picked) return; pick(await read(id)); ${UNPICK}`), errors: [ERROR] },
    { name: "wait around a callback that runs at once", code: picker(`if (picked) return; await save(); [id].forEach(item => { pick(item); ${UNPICK} });`), errors: [ERROR] },
    { name: "state cleared before the wait", code: picker(`if (picked) return; pick(null); await save(); pick('saved'); ${UNPICK}`), errors: [ERROR] },
    { name: "state set before the wait in one branch only", code: picker(`if (picked) return; if (id) { pick('saving'); } await save(); pick('saved'); ${UNPICK}`), errors: [ERROR] },
    { name: "busy ref released when the request ends", code: picker(`if (seen.current) return; seen.current = true; save().finally(() => { seen.current = false; }); pick('saved'); ${UNPICK}`, "id: string", `${PICKED} const seen = useRef(false);`), errors: [ERROR] },
    { name: "one use is not gated", code: rows(`<>{picked === null && ${BUTTON}}${BUTTON}</>`), errors: [ERROR] },
    { name: "one use is not gated, constant", code: rows(`<>{picked === null && ${BUTTON}}${BUTTON}</>`, true), errors: [ERROR] },
    { name: "disabled for its own row only", code: rows("<button disabled={picked === id} onClick={() => show(id)}>{id}</button>"), errors: [ERROR] },
    { name: "early return for the same row only", code: rows(BUTTON, false, "if (picked === id) return;"), errors: [ERROR] },
    { name: "disabled by another state", code: rows("<button disabled={busy} onClick={() => show(id)}>{id}</button>").replace("const show", "const [busy] = useState(false); const show"), errors: [ERROR] },
    { name: "state read only in the test that holds the handler", code: rows("<button onClick={() => show(id)}>{picked === null ? 'Copy' : 'Copied'}</button>"), errors: [ERROR] },
    { name: "busy ref released before the timer ends", code: rows(BUTTON, false, "if (seen.current) return; seen.current = true;").replace("const show", "const seen = useRef(false); const show").replace("pick(null), 2000);", "pick(null), 2000); seen.current = false;"), errors: [ERROR] },
    { name: "recursive handler without a gate", code: view(`function show() { update(true); ${RESET} show(); }`), errors: [ERROR] },
    { name: "readOnly does not lock a button", code: view(`const show = () => { update(true); ${RESET} }; return <button readOnly={active} onClick={show}>Copy</button>;`), errors: [ERROR] },
    { name: "readOnly does not lock a div", code: view(`const show = () => { update(true); ${RESET} }; return <div readOnly={active} onClick={show}>Copy</div>;`), errors: [ERROR] },
    { name: "readOnly does not lock a checkbox", code: view(`const show = () => { update(true); ${RESET} }; return <input type="checkbox" readOnly={active} onChange={show} />;`), errors: [ERROR] },
    { name: "readOnly does not lock onClick on a text input", code: view(`const show = () => { update(true); ${RESET} }; return <input readOnly onClick={show} />;`), errors: [ERROR] },
    { name: "disabled fieldset does not lock a link", code: view(`const show = () => { update(true); ${RESET} }; return <fieldset disabled={active}><a onClick={show}>Copy</a></fieldset>;`), errors: [ERROR] },
    { name: "disabled fieldset does not lock a button inside legend", code: view(`const show = () => { update(true); ${RESET} }; return <fieldset disabled={active}><legend><button onClick={show}>Copy</button></legend></fieldset>;`), errors: [ERROR] },
  ],
});

const ERASES = { messageId: "resetErasesInput" };
const WRONG = "setState('wrong');";
const EMPTY = "setTimeout(() => { setCode(''); setState('idle'); }, 1200);";
const CHECK = `const check = async (full: string) => { setState('checking'); if (await verify(full)) return; ${WRONG} ${EMPTY} };`;
const TYPE = "const type = (next: string) => { setCode(next); setState('idle'); if (next.length === 4) void check(next); };";
const INPUT = "<input onChange={event => { type(event.target.value); }} value={code} />";

interface Field {
  readonly check?: string;
  readonly type?: string;
  readonly jsx?: string;
  readonly start?: string;
}

function field({ check = CHECK, type = TYPE, jsx = INPUT, start = "''" }: Field = {}): string {
  return `${IMPORT} export function Code({ verify, line }: Props) { const [code, setCode] = useState(${start}); const [state, setState] = useState('idle'); const lock = useRef(false); ${check} ${type} return ${jsx}; }`;
}

const KEYS = "const type = (key: string) => { setState('idle'); setCode(old => [...old, key]); };";
const EFFECT = `useEffect(() => { if (code.length < 4) return; let cancelled = false; verify(code).then(ok => { if (cancelled || ok) return; ${WRONG} setTimeout(() => { setCode(['', '']); setState('idle'); }, 1200); }); return () => { cancelled = true; }; }, [code]);`;

ruleTester({ lang: "tsx" }).run("no-overlapping-state-reset-timer resets that empty an input", rule, {
  valid: [
    { name: "writer returns while wrong", code: field({ type: TYPE.replace("{ setCode", "{ if (state !== 'idle') return; setCode") }) },
    { name: "writer returns while a released ref is set", code: field({ check: CHECK.replace(WRONG, `lock.current = true; ${WRONG}`).replace("setCode('')", "lock.current = false; setCode('')"), type: TYPE.replace("{ setCode", "{ if (lock.current) return; setCode") }) },
    { name: "disabled while wrong", code: field({ jsx: INPUT.replace("<input", "<input disabled={state !== 'idle'}") }) },
    { name: "read-only while wrong", code: field({ jsx: INPUT.replace("<input", "<input readOnly={state !== 'idle'}") }) },
    { name: "disabled fieldset", code: field({ jsx: `<fieldset disabled={state !== 'idle'}>${INPUT}</fieldset>` }) },
    { name: "inert container", code: field({ jsx: `<div inert={state !== 'idle'}><p>${INPUT}</p></div>` }) },
    { name: "another view while wrong", code: field({ type: `${TYPE} if (state === 'wrong') return null;` }) },
    { name: "field gone after the reset", code: field({ jsx: `state === 'idle' ? null : ${INPUT}` }) },
    { name: "submit button guarded and textarea readOnly", code: field({ check: `const check = () => { if (state === 'wrong') return; ${WRONG} ${EMPTY} };`, jsx: `<><textarea readOnly={state !== 'idle'} onChange={event => type(event.target.value)} value={code} /><button disabled={state !== 'idle'} onClick={() => check()}>Send</button></>` }) },
    { name: "clear updater does not type text", code: field({ type: "const clear = () => { setCode(prev => (prev ? '' : prev)); };", jsx: "<button onClick={clear}>Clear</button>" }) },
    { name: "backspace updater does not type text", code: field({ type: "const del = () => { setCode(prev => prev.slice(0, -1)); };", jsx: "<button onClick={del}>Delete</button>" }) },
    { name: "conditional clear referencing state does not type text", code: field({ type: "const clear = () => { setCode(code ? '' : code); };", jsx: "<button onClick={clear}>Clear</button>" }) },
    { name: "map updater emptying array does not type text", code: field({ check: CHECK.replace("setCode('')", "setCode(['', ''])"), type: "const clear = () => { setCode(prev => prev.map(() => '')); };", jsx: "<button onClick={clear}>Clear</button>", start: "['', '']" }) },
    { name: "prop named target is not an event", code: `${IMPORT} export function Code({ verify, target }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); ${CHECK} const pick = () => { setCode(target); }; return <button onClick={pick}>{code}</button>; }` },
    { name: "string literal target is not an event", code: field({ type: "const pick = () => { setCode('target'); };", jsx: "<button onClick={pick}>{code}</button>" }) },
    { name: "map item parameter inside JSX is not typed input", code: `${IMPORT} export function Code({ verify, items }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); ${CHECK} return <>{items.map((item: { id: string }) => <button key={item.id} onClick={() => setCode(item.id)}>{item.id}</button>)}</>; }` },
    { name: "empty array reset is not empty text", code: field({ check: CHECK.replace("setCode('')", "setCode([])"), type: KEYS, jsx: "<button onClick={() => type('1')}>1</button>", start: "[]" }) },
    { name: "outer handler lock state held before then timer", code: field({ check: `const check = (full: string) => { setState('checking'); verify(full).then(ok => { if (ok) return; setTimeout(() => { setCode(''); setState('idle'); }, 1200); }); };`, jsx: INPUT.replace("<input", "<input disabled={state === 'checking'}") }) },
    { name: "non-reset view-switch state hides input", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [step, setStep] = useState('entry'); const check = () => { setStep('done'); ${WRONG} ${EMPTY} }; ${TYPE} if (step === 'done') return <p>Done</p>; return ${INPUT}; }` },
    { name: "non-reset lock state disables input", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [locked, setLocked] = useState(false); const check = () => { setLocked(true); ${WRONG} ${EMPTY} }; ${TYPE} return ${INPUT.replace("<input", "<input disabled={locked}")}; }` },
    { name: "Dialog open prop closing animation", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [open, setOpen] = useState(true); const check = () => { setOpen(false); ${WRONG} ${EMPTY} }; ${TYPE} return <Dialog open={open}>${INPUT}</Dialog>; }` },
    { name: "Sheet isOpen prop closing animation", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [open, setOpen] = useState(true); const check = () => { setOpen(false); ${WRONG} ${EMPTY} }; ${TYPE} return <Sheet isOpen={open}>${INPUT}</Sheet>; }` },
    { name: "Modal show prop closing animation", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [open, setOpen] = useState(true); const check = () => { setOpen(false); ${WRONG} ${EMPTY} }; ${TYPE} return <Modal show={open}>${INPUT}</Modal>; }` },
    { name: "Drawer visible prop closing animation", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [open, setOpen] = useState(true); const check = () => { setOpen(false); ${WRONG} ${EMPTY} }; ${TYPE} return <Drawer visible={open}>${INPUT}</Drawer>; }` },
    { name: "boolean shorthand readOnly locks input", code: field({ jsx: INPUT.replace("<input", "<input readOnly") }) },
    { name: "custom component isReadOnly locks onValueChange", code: field({ type: "const type = useCallback((next: string) => { setCode(next); }, []);", jsx: "<PinInput isReadOnly={state !== 'idle'} onValueChange={type} value={code} />" }) },
    { name: "boolean shorthand disabled fieldset locks input", code: field({ jsx: `<fieldset disabled>${INPUT}</fieldset>` }) },
    { name: "disabled fieldset locks PascalCase custom component", code: field({ type: KEYS, jsx: "<fieldset disabled={state !== 'idle'}><NumberPad onClick={() => type('1')} /></fieldset>", start: "['', '']" }) },
    { name: "boolean shorthand inert locks input", code: field({ jsx: `<div inert>${INPUT}</div>` }) },
    { name: "React 18 empty-string inert locks input", code: field({ jsx: `<div inert={state !== 'idle' ? '' : undefined}>${INPUT}</div>` }) },
    { name: "hidden attribute locks container", code: field({ jsx: `<div hidden={state !== 'idle'}>${INPUT}</div>` }) },
    { name: "boolean shorthand hidden locks input", code: field({ jsx: INPUT.replace("<input", "<input hidden") }) },
    { name: "custom component isDisabled locks input", code: field({ type: "const type = useCallback((next: string) => { setCode(next); }, []);", jsx: "<PinInput isDisabled={state !== 'idle'} onChange={type} value={code} />" }) },
    { name: "custom form component locked prop locks input", code: field({ type: "const type = useCallback((next: string) => { setCode(next); }, []);", jsx: "<PinInput locked={state !== 'idle'} onChange={type} value={code} />" }) },
    { name: "constant array includes blocks input", code: `const LOCKED = ['checking', 'wrong'] as const; ${field({ jsx: INPUT.replace("<input", "<input disabled={LOCKED.includes(state)}") })}` },
    { name: "Set.has blocks input", code: `const LOCKED = new Set(['checking', 'wrong']); ${field({ jsx: INPUT.replace("<input", "<input disabled={LOCKED.has(state)}") })}` },
    { name: "record lookup blocks input", code: `const LOCKED = { checking: true, wrong: true } as const; ${field({ jsx: INPUT.replace("<input", "<input disabled={LOCKED[state]}") })}` },
    { name: "Boolean call blocks input", code: field({ jsx: INPUT.replace("<input", "<input disabled={Boolean(state === 'wrong')}") }) },
    { name: "numeric comparison blocks input", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [attempts, setAttempts] = useState(0); const check = () => { setAttempts(1); ${WRONG} ${EMPTY} }; ${TYPE} return ${INPUT.replace("<input", "<input disabled={attempts > 0}")}; }` },
    { name: "useMemo derived lock blocks input", code: field({ type: `const isLocked = useMemo(() => state !== 'idle', [state]); ${TYPE}`, jsx: INPUT.replace("<input", "<input disabled={isLocked}") }) },
    { name: "1-arg pure local predicate blocks input", code: field({ type: `const isLocked = (s: string) => s === 'wrong'; ${TYPE}`, jsx: INPUT.replace("<input", "<input disabled={isLocked(state)}") }) },
    { name: "conditional expression blocks input", code: field({ jsx: INPUT.replace("<input", "<input disabled={state === 'wrong' ? true : line === 'busy'}") }) },
    { name: "switch default skipped when matching case returns", code: field({ type: "const type = (next: string) => { switch (state) { case 'wrong': return; default: setCode(next); } };" }) },
    { name: "if/else with terminating sibling holds lock state", code: `${IMPORT} export function Code({ verify, ok }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [step, setStep] = useState('entry'); const check = () => { if (ok) { setStep('done'); } else { return; } ${WRONG} ${EMPTY} }; ${TYPE} if (step === 'done') return <p>Done</p>; return ${INPUT}; }` },
    { name: "permanent ref lock before timer blocks writer", code: field({ check: CHECK.replace(WRONG, `lock.current = true; ${WRONG}`), type: TYPE.replace("{ setCode", "{ if (lock.current) return; setCode") }) },
    { name: "non-typing events onSubmit and onTransitionEnd do not count as input", code: field({ type: "const type = () => { setCode(code + '1'); };", jsx: "<form onSubmit={type} onTransitionEnd={type}>{code}</form>" }) },
    { name: "listener ref written in empty-deps effect is not an unmount-only ref", code: field({ check: `const edited = useRef(false); useEffect(() => { const onBefore = () => { edited.current = true; }; window.addEventListener('beforeinput', onBefore); return () => window.removeEventListener('beforeinput', onBefore); }, []); ${CHECK.replace("setCode('');", "if (edited.current) return; setCode('');")}` }) },
    { name: "ticket checked in the callback", code: field({ check: CHECK.replace("setCode('');", "if (mine !== ticket.current) return; setCode('');") }) },
    { name: "updaters check a ticket", code: field({ check: CHECK.replace("setCode('')", "setCode(now => mine === ticket.current ? '' : now)") }) },
    { name: "id kept", code: field({ check: CHECK.replace("setTimeout", "timer.current = setTimeout") }) },
    { name: "text filled from a prop", code: field({ type: "const type = () => { setCode(line); };", jsx: "<button onClick={type}>{code}</button>" }) },
    { name: "text typed by an effect", code: field({ type: "useEffect(() => { setCode(old => old + line); }, [line]);", jsx: "<p>{code}</p>" }) },
    { name: "toggle", code: field({ check: CHECK.replace("setCode('')", "setCode(false)"), type: KEYS.replace("[...old, key]", "!old"), start: "false" }) },
    { name: "callback does other work", code: field({ check: CHECK.replace("setCode('');", "send(code); setCode('');") }) },
    { name: "no update before the timer", code: field({ check: CHECK.replace(WRONG, "").replace("setState('checking');", "") }) },
    { name: "no delay", code: field({ check: CHECK.replace("1200", "0") }) },
  ],
  invalid: [
    { name: "typed text", code: field(), errors: [ERASES] },
    { name: "blocked only while checking", code: field({ type: TYPE.replace("{ setCode", "{ if (state === 'checking') return; setCode"), jsx: INPUT.replace("<input", "<input disabled={state === 'checking'}") }), errors: [ERASES] },
    { name: "the filling function starts the timer", code: field({ check: "", type: `const type = async (key: string) => { const next = code + key; setCode(next); if (await verify(next)) return; ${WRONG} ${EMPTY} };`, jsx: "<button onClick={() => type('1')}>{code}</button>" }), errors: [ERASES] },
    { name: "local function that also writes a ref", code: field({ check: `const clear = () => { sent.current = ''; setCode(''); }; ${CHECK.replace("setCode('')", "clear()")}` }), errors: [ERASES] },
    { name: "focus moved after the reset", code: field({ check: CHECK.replace("setCode('');", "setCode(''); input.current.focus();") }), errors: [ERASES] },
    { name: "promise in an effect and a list of empty strings", code: field({ check: EFFECT, type: KEYS, jsx: "<button onClick={() => type('1')}>1</button>", start: "['', '']" }), errors: [ERASES] },
    { name: "named empty list", code: `const NONE: readonly string[] = ['', '']; ${field({ check: CHECK.replace("setCode('')", "setCode(NONE)"), type: KEYS, jsx: "<button onClick={() => type('1')}>1</button>", start: "NONE" })}`, errors: [ERASES] },
    { name: "event handler passed by name", code: field({ type: "const type = useCallback((next: string) => { setCode(next); }, []);", jsx: "<Pin onChange={type} value={code} />" }), errors: [ERASES] },
    { name: "one of two writers is blocked", code: field({ jsx: `<>${INPUT.replace("<input", "<input disabled={state !== 'idle'}")}${INPUT}</>` }), errors: [ERASES] },
    { name: "submit handler guarded but input unlocked", code: field({ check: `const check = () => { if (state === 'wrong') return; ${WRONG} ${EMPTY} };`, jsx: `<>${INPUT}<button disabled={state !== 'idle'} onClick={() => check()}>Submit</button></>` }), errors: [ERASES] },
    { name: "optional-chained focus after reset", code: field({ check: CHECK.replace("setCode('');", "setCode(''); input.current?.focus();") }), errors: [ERASES] },
    { name: "guarded focus statement after reset", code: field({ check: CHECK.replace("setCode('');", "setCode(''); if (input.current) input.current.focus();") }), errors: [ERASES] },
    { name: "unmount-only ref early return in callback", code: field({ check: `const mounted = useRef(true); useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []); ${CHECK.replace("setCode('');", "if (!mounted.current) return; setCode('');")}` }), errors: [ERASES] },
    { name: "ref assigned truthy in timeout does not release a lock", code: field({ check: CHECK.replace("setCode('')", "lock.current = true; setCode('')"), type: TYPE.replace("{ setCode", "{ if (lock.current) return; setCode") }), errors: [ERASES] },
    { name: "ref assigned false in timeout without prior lock does not guard", code: field({ check: CHECK.replace("setCode('')", "lock.current = false; setCode('')"), type: TYPE.replace("{ setCode", "{ if (lock.current) return; setCode") }), errors: [ERASES] },
    { name: "Array.fill empty strings reset", code: field({ check: CHECK.replace("setCode('')", "setCode(Array(4).fill(''))"), type: KEYS, jsx: "<button onClick={() => type('1')}>1</button>", start: "Array(4).fill('')" }), errors: [ERASES] },
    { name: "Array.from empty strings reset", code: field({ check: CHECK.replace("setCode('')", "setCode(Array.from({ length: 4 }, () => ''))"), type: KEYS, jsx: "<button onClick={() => type('1')}>1</button>", start: "Array.from({ length: 4 }, () => '')" }), errors: [ERASES] },
    { name: "block updater with nested callback before indexed slot write", code: field({ check: EFFECT, type: "const type = (n: string) => { setState('idle'); setCode(prev => { const idx = prev.findIndex(d => !d); if (idx === -1) return prev; const next = [...prev]; next[idx] = n; return next; }); };", jsx: "<>{['1', '2', '3'].map((k, i) => <button key={i} onClick={() => type(k)}>{k}</button>)}</>", start: "['', '']" }), errors: [ERASES] },
    { name: "readOnly does not block onKeyDown typing", code: field({ type: "const type = (key: string) => { setCode(prev => prev + key); };", jsx: "<input readOnly={state !== 'idle'} onKeyDown={e => type(e.key)} value={code} />" }), errors: [ERASES] },
    { name: "Popover open prop does not hide children", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [open, setOpen] = useState(true); const check = () => { setOpen(false); ${WRONG} ${EMPTY} }; ${TYPE} return <Popover open={open}>${INPUT}</Popover>; }`, errors: [ERASES] },
    { name: "DialogTrigger inside Dialog is not hidden by open prop", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [open, setOpen] = useState(true); const check = () => { setOpen(false); ${WRONG} ${EMPTY} }; ${KEYS} return <Dialog open={open}><DialogTrigger><button onClick={() => type('1')}>1</button></DialogTrigger></Dialog>; }`, errors: [ERASES] },
    { name: "finally clears lock state after timer in catch", code: `${IMPORT} export function Code({ verify }: Props) { const [code, setCode] = useState(''); const [state, setState] = useState('idle'); const [locked, setLocked] = useState(false); const check = async (full: string) => { setLocked(true); try { await verify(full); } catch { ${WRONG} ${EMPTY} } finally { setLocked(false); } }; ${TYPE} return ${INPUT.replace("<input", "<input disabled={locked}")}; }`, errors: [ERASES] },
  ],
});

const DOM_LOOKUP = "const element = document.getElementById(id); if (!element) return;";
const DOM_ADD = "element.classList.add('highlight');";
const DOM_REMOVE = "setTimeout(() => element.classList.remove('highlight'), 2000);";
const DOM_SELECT = "let element: Element | null = null; const matches = document.querySelectorAll('[data-feedback]'); for (const match of matches) { if (match.id === id) { element = match; break; } } if (!element) element = document.getElementById(id); if (!element) return;";

function domHandler(body: string, lookup = DOM_LOOKUP): string {
  return `function show(id: string) { ${lookup} ${body} }`;
}

ruleTester({ lang: "tsx" }).run("no-overlapping-state-reset-timer DOM classes", rule, {
  valid: [
    { name: "reassigns the selected receiver after scheduling", code: domHandler(`${DOM_ADD} ${DOM_REMOVE} element = document.getElementById('other');`, DOM_SELECT) },
    { name: "may select a newly created element", code: domHandler(`${DOM_ADD} ${DOM_REMOVE}`, DOM_SELECT.replace("element = match", "element = document.createElement('div')")) },
    { name: "a deferred class field may reassign the receiver", code: domHandler(`${DOM_ADD} ${DOM_REMOVE} queueMicrotask(() => new Replacement());`, `${DOM_SELECT} class Replacement { selected = (element = document.getElementById('other')); }`) },
    {
      name: "a local eval binding may invoke direct eval in a script",
      languageOptions: { sourceType: "script" },
      code: `function show(id, eval) { ${DOM_SELECT.replace(": Element | null", "")} ${DOM_ADD} ${DOM_REMOVE} eval("element = document.getElementById('other')"); }`,
    },
    { name: "different token", code: domHandler(`${DOM_ADD} setTimeout(() => element.classList.remove('other'), 2000);`) },
    { name: "different binding", code: domHandler(`${DOM_ADD} const other = document.getElementById('other')!; setTimeout(() => other.classList.remove('highlight'), 2000);`) },
    { name: "fresh element", code: domHandler(`${DOM_ADD} ${DOM_REMOVE}`, "const element = document.createElement('div');") },
    { name: "unknown provenance", code: domHandler(`${DOM_ADD} ${DOM_REMOVE}`, "const element = selectElement(id);") },
    { name: "mutable receiver", code: domHandler(`${DOM_ADD} ${DOM_REMOVE}`, "let element = document.getElementById(id)!;") },
    { name: "shadowed document", code: `function show(document: Document) { ${DOM_LOOKUP} ${DOM_ADD} ${DOM_REMOVE} }` },
    { name: "shadowed timeout", code: `function show(setTimeout: Timer) { ${DOM_LOOKUP} ${DOM_ADD} ${DOM_REMOVE} }` },
    { name: "conditional addition", code: domHandler(`if (enabled) ${DOM_ADD} ${DOM_REMOVE}`) },
    { name: "nested addition", code: domHandler(`function start() { ${DOM_ADD} } ${DOM_REMOVE}`) },
    { name: "stored timeout", code: domHandler(`${DOM_ADD} const handle = ${DOM_REMOVE} return handle;`) },
    { name: "returned timeout", code: domHandler(`${DOM_ADD} return ${DOM_REMOVE}`) },
    { name: "guard checks another element", code: domHandler(`${DOM_ADD} setTimeout(() => { if (other.isConnected) element.classList.remove('highlight'); }, 2000);`) },
    { name: "first expiry kept explicitly", code: domHandler(`if (element.classList.contains('highlight')) return; ${DOM_ADD} ${DOM_REMOVE}`) },
    { name: "generation checked", code: domHandler(`${DOM_ADD} setTimeout(() => { if (token === currentToken) element.classList.remove('highlight'); }, 2000);`) },
    { name: "guard with other work", code: domHandler(`${DOM_ADD} setTimeout(() => { if (element.isConnected) { element.classList.remove('highlight'); log(); } }, 2000);`) },
    { name: "one-shot top level", code: `${DOM_LOOKUP.replace('if (!element) return;', '')} ${DOM_ADD} ${DOM_REMOVE}` },
    { name: "effect callback", code: `import { useEffect } from 'react'; useEffect(() => { ${DOM_LOOKUP} ${DOM_ADD} ${DOM_REMOVE} }, []);` },
    { name: "synchronous removal", code: domHandler(`${DOM_ADD} element.classList.remove('highlight');`) },
    { name: "test file", filename: "feedback.test.tsx", code: domHandler(`${DOM_ADD} ${DOM_REMOVE}`) },
    { name: "generated file", code: `// @generated\n${domHandler(`${DOM_ADD} ${DOM_REMOVE}`)}` },
  ],
  invalid: [
    { name: "discarded reset of an existing element selected by query with an ID fallback", code: domHandler(`${DOM_ADD} ${DOM_REMOVE}`, DOM_SELECT), errors: [ERROR] },
    { name: "discarded DOM reset", code: domHandler(`${DOM_ADD} ${DOM_REMOVE}`), errors: [ERROR] },
    { name: "connectivity guard in delayed lookup", code: `function scroll(id: string) { setTimeout(() => { ${DOM_LOOKUP} ${DOM_ADD} setTimeout(() => { if (element.isConnected) { element.classList.remove('highlight'); } }, 2000); }, 150); }`, errors: [ERROR] },
    { name: "named class token", code: `const HIGHLIGHT = 'highlight'; ${domHandler("element.classList.add(HIGHLIGHT); setTimeout(() => element.classList.remove(HIGHLIGHT), 2000);")}`, errors: [ERROR] },
    { name: "global receiver", code: domHandler(`${DOM_ADD} window.setTimeout(() => element.classList.remove('highlight'), 2000);`), errors: [ERROR] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-overlapping-state-reset-timer"])).resolves.toBeGreaterThan(0);
});
