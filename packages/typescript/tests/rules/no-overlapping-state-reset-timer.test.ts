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
