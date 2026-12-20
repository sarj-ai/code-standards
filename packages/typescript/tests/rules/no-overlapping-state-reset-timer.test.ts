import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-overlapping-state-reset-timer.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const IMPORT = "import { useState, useEffect, useLayoutEffect, useInsertionEffect } from 'react';";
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

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-overlapping-state-reset-timer"])).resolves.toBeGreaterThan(0);
});
