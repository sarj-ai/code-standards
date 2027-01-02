import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-literal-argument-domain.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const NAME = "prefer-literal-argument-domain";
const SAVE = "declare const save: (...values: unknown[]) => void;\n";
const audit = (parameter: string, ...passed: readonly string[]): string =>
  `${SAVE}function audit(${parameter}, id = ''): void { save(action, id); }\n${passed.map((value) => `audit(${value});`).join("\n")}`;

function finding(code: string, name: string, union: string) {
  const count = String(union.split(" | ").length);
  const output = code.replace(`${name}: string`, `${name}: ${union}`);
  return { code, errors: [{ messageId: "openChoice", data: { name, count }, suggestions: [{ messageId: "nameChoices", output }] }] };
}

const TWO = '"create" | "delete"';

ruleTester().run(NAME, rule, {
  valid: [
    { name: "already a union", code: audit(`action: ${TWO}`, "'create'", "'delete'") },
    { name: "one word", code: audit("action: string", "'create'", "'create'") },
    { name: "a caller passes any text", code: `${audit("action: string", "'create'", "'delete'")}\nexport const run = (text: string) => audit(text);` },
    { name: "a constant typed string", code: `const word: string = 'delete';\n${audit("action: string", "'create'", "word")}` },
    { name: "a call result", code: audit("action: string", "'create'", "String(1)") },
    { name: "a sentence", code: audit("action: string", "'create'", "'Delete the row'") },
    { name: "single letters", code: audit("action: string", "'a'", "'b'") },
    { name: "exported", code: `export ${audit("action: string", "'create'", "'delete'").slice(SAVE.length)}` },
    { name: "passed as a value", code: `${audit("action: string", "'create'", "'delete'")}\n['x'].forEach(audit);` },
    { name: "spread arguments", code: `${audit("action: string", "'create'", "'delete'")}\naudit(...row);` },
    { name: "changed in the body", code: `${SAVE}function audit(action: string): void { action += '!'; save(action); }\naudit('create'); audit('delete');` },
    { name: "only a piece of a path", code: "declare const get: (path: string) => void;\nconst call = (action: string) => get(`/orders/${action}`);\ncall('create'); call('delete');" },
    { name: "a name for open text", code: `${SAVE}function read(key: string): void { save(key); }\nread('create'); read('delete');` },
    { name: "a name that only ends like a choice", code: `${SAVE}function read(prop: string): void { save(prop); }\nread('create'); read('delete');` },
    { name: "error sentences of one word", code: `${SAVE}function fail(error: string): void { save(error); }\nfail('offline'); fail('busy');` },
    { name: "default that can be any text", code: audit("action: string = location.hash", "'create'", "'delete'") },
    { name: "default of an option that can be any text", code: `${SAVE}function audit({ action = location.hash }: { action?: string }): void { save(action); }\naudit({ action: 'create' }); audit({ action: 'delete' });` },
    { name: "a shared options type", code: `${SAVE}interface Row { action: string }\nexport const last: Row | null = null;\nfunction audit(row: Row): void { save(row); }\naudit({ action: 'create' }); audit({ action: 'delete' });` },
    { name: "options built elsewhere", code: `${SAVE}function audit(row: { action: string }): void { save(row); }\naudit({ action: 'create' }); audit({ action: 'delete' }); audit(JSON.parse(''));` },
    { name: "options with a spread", code: `${SAVE}function audit(row: { action: string }): void { save(row); }\naudit({ action: 'create' }); audit({ ...other, action: 'delete' });` },
    { name: "two classes with one method name", code: `${SAVE}class A { #log(event: string) { save(event); } run() { this.#log('start'); this.#log('stop'); } }\nclass B { #log(event: string) { save(event); } run(text: string) { this.#log(text); } }` },
    { name: "a method that is handed on", code: `${SAVE}class A { #log(event: string) { save(event); } run() { this.#log('start'); this.#log('stop'); return this.#log; } }` },
    { name: "test", code: audit("action: string", "'create'", "'delete'"), filename: "src/audit.test.ts" },
    { name: "JavaScript", code: "function audit(action) { return action; }\naudit('create'); audit('delete');", filename: "src/audit.js" },
  ],
  invalid: [
    { name: "two words", ...finding(audit("action: string", "'create'", "'delete'"), "action", TWO) },
    { name: "condition and constant", ...finding(`const word = 'create';\n${audit("action: string", "word", "ok ? 'create' : 'delete'")}`, "action", TWO) },
    { name: "missing values", ...finding(audit("action: string | null | undefined", "'create'", "'delete'", "null", "undefined", ""), "action", TWO) },
    { name: "fixed default", ...finding(audit("action: string = 'create'", "'delete'", ""), "action", TWO) },
    { name: "fixed default of an option", ...finding(`${SAVE}function audit({ action = 'create' }: { action: string }): void { save(action); }\naudit({}); audit({ action: 'delete' });`, "action", TWO) },
    { name: "later parameter of an arrow function", ...finding(`${SAVE}const send = (path: unknown, method: string) => save(path, method);
send(a, 'GET'); send(b, 'POST');`, "method", '"GET" | "POST"') },
    { name: "dotted and hyphenated words", ...finding(`${SAVE}function log(eventType: string) { save(eventType); }\nlog('call.start'); log('call-end');`, "eventType", '"call-end" | "call.start"') },
    { name: "error codes", ...finding(`${SAVE}const fail = (error: string) => save({ error });\nfail('not_found'); fail('expired');`, "error", '"expired" | "not_found"') },
    { name: "private method", ...finding(`${SAVE}class Session { #log(event: string) { save(event); } start() { this.#log('start'); } stop() { this.#log('stop'); } }`, "event", '"start" | "stop"') },
    { name: "options object", ...finding(`${SAVE}function audit({ action }: { action: string }): void { save(action); }\naudit({ action: 'create' }); audit({ action: 'delete' });`, "action", TWO) },
    { name: "options type used once", ...finding(`${SAVE}interface Row { readonly action: string }\nfunction audit(row: Row): void { save(row); }\naudit({ action: 'create' }); audit({ action: 'delete' });`, "action", TWO) },
  ],
});

ruleTester({ lang: "tsx" }).run(NAME, rule, {
  valid: [
    { name: "props with a spread", code: "const Pill = ({ kind }: { kind: string }) => <p data-kind={kind} />;\nexport const Page = () => <><Pill kind=\"good\" /><Pill {...rest} /></>;", filename: "src/page.tsx" },
  ],
  invalid: [
    { name: "component props", ...finding("const Pill = ({ kind }: { kind: string }) => <p data-kind={kind} />;\nexport const Page = () => <><Pill kind=\"good\" /><Pill kind={bad ? 'bad' : 'good'} /></>;", "kind", '"bad" | "good"'), filename: "src/page.tsx" },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES[NAME])).resolves.toBeGreaterThan(0);
});
