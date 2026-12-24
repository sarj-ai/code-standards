import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-adjacent-boolean-parameters.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "noAdjacentBooleanParameters" } as const;
const TWO_FLAGS = "function f(a: boolean, b: boolean) {}";

ruleTester().run("no-adjacent-boolean-parameters", rule, {
  valid: [
    "function f(flag: boolean, id: string) {}",
    "function f({ a, b }: { a: boolean; b: boolean }) {}",
    "function f(a: boolean | string, b: boolean | 0, c: null | undefined, d: boolean) {}",
    "function f([a, b] = [true, false], flag: boolean) {}",
    "function f(flag: boolean, ...flags: [boolean, boolean]) {}",
    "function f(this: boolean, flag: boolean) {}",
    "function f(a: true, b: false) {}",
    "type Flag = boolean; function f(a: Flag, b: boolean | undefined) {}",
    "declare function defaultFlag(): boolean; function f(a = defaultFlag(), b: boolean) {}",
    "function f(value: unknown, a: boolean, b: boolean): value is string { return a && b && value === ''; }",
    "function f(value: unknown, a: boolean, b: boolean): asserts value is string {}",
    "items.filter((value, keep: boolean, all: boolean) => keep);",
    "handlers.register(function (active: boolean, pending: boolean) { return active && pending; });",
    "new Source((enabled: boolean, visible: boolean) => enabled && visible);",
    "class Store { set value(flag: boolean) {} }",
    "export function f(a: boolean): void; export function f(a: boolean, b = false) {}",
    "function f(a: boolean): void; function f(a: string, b: boolean): void; function f(a: string | boolean, b = false, c = true) {}",
    "class Store { update(a: boolean): void; update(a: boolean, b = false) {} }",
    "declare const method: unique symbol; class Store { [method](a: boolean): void; [method](a: boolean, b = false) {} }",
    { filename: "src/generated/client.ts", code: TWO_FLAGS },
    { filename: "src/flags.test.ts", code: TWO_FLAGS },
    { filename: "test/helpers/flags.ts", code: TWO_FLAGS },
    `// @generated\n${TWO_FLAGS}`,
  ],
  invalid: [
    {
      name: "reports only the second flag when more than two are present",
      code: "function change(\n  next: boolean,\n  expected: boolean,\n  offerUndo = true,\n  setup?: string,\n  confirmed = false,\n) {}",
      output: null,
      errors: [{ ...ERROR, line: 3, column: 3 }],
    },
    { code: "function tabs(canShowTests: boolean | undefined, canShowRuns?: null | boolean) {}", errors: [ERROR] },
    { code: "declare function on(): boolean; function f(a: boolean = on(), b: boolean) {}", errors: [ERROR] },
    { code: "function label(requesting: boolean, busy: boolean) {}", errors: [ERROR] },
    { code: "function legs(airborne: boolean, running: boolean, phase: number) {}", errors: [ERROR] },
    { code: "function range(min: number, excludeMin: boolean, max: number, excludeMax: boolean) {}\nrange(1, false, 4, true);", errors: [ERROR] },
    { code: "const f = function (a: boolean, b?: boolean) {};", errors: [ERROR] },
    { code: "const f = (a = true, b = false) => a && b;", errors: [ERROR] },
    { code: "((a: boolean, b: boolean) => a && b)(false, true);", errors: [ERROR] },
    { code: "declare function f(a: boolean, b: boolean): void;", errors: [ERROR] },
    { code: "interface Store { update(a: boolean, b: boolean): void }", errors: [ERROR] },
    { code: "type Update = (a: boolean, b: boolean) => void;", errors: [ERROR] },
    { code: "abstract class Store { abstract update(a: boolean, b: boolean): void; }", errors: [ERROR] },
    { code: "class Store { constructor(public active: boolean, private pending = false) {} }", errors: [ERROR] },
    { code: "class Store { static update(a: boolean, b = false) {} }", errors: [ERROR] },
    { code: "function f(a: boolean, b: boolean): void;\nfunction f(a: boolean, b = false) {}", errors: [{ ...ERROR, line: 1 }, { ...ERROR, line: 2 }] },
    { code: "class Store { update(a: boolean): void; update(a: boolean, b: boolean): void; update(a: boolean, b = false) {} }", errors: [ERROR, ERROR] },
    { code: "class Store { update(a: boolean): void; update(a: boolean) {} other(a: boolean, b: boolean) {} }", errors: [ERROR] },
  ],
});

const FIXED = [
  [
    "names every argument in its original order",
    "function label(requesting: boolean, count: number, busy: boolean) { return requesting && busy ? count : 0; }\nexport const text = label(next(), items.length, busy);",
    "function label({ requesting, count, busy }: { requesting: boolean; count: number; busy: boolean }) { return requesting && busy ? count : 0; }\nexport const text = label({ requesting: next(), count: items.length, busy });",
  ],
  [
    "keeps defaults and omitted arguments",
    "export function Row() {\n  function change(next: boolean, undo = false, done?: () => void) { change(!next, true); }\n  return () => change(true, undefined, close);\n}",
    "export function Row() {\n  function change({ next, undo = false, done }: { next: boolean; undo?: boolean | undefined; done?: (() => void) | undefined }) { change({ next: !next, undo: true }); }\n  return () => change({ next: true, undo: undefined, done: close });\n}",
  ],
  [
    "fixes a const arrow function and nested calls",
    "const both = (a: boolean, b: boolean): boolean => a && b;\nexport const all = both(both(x, y), /* last */ z,);",
    "const both = ({ a, b }: { a: boolean; b: boolean }): boolean => a && b;\nexport const all = both({ a: both({ a: x, b: y }), /* last */ b: z },);",
  ],
] as const;

const UNFIXED = [
  ["exported", "export function f(a: boolean, b: boolean) {}\nf(true, false);"],
  ["exported by name", "function f(a: boolean, b: boolean) {}\nexport { f };"],
  ["exported const", "export const f = (a: boolean, b: boolean) => a && b;"],
  ["passed as a value", "function f(a: boolean, b: boolean) {}\nexport const g = [f];"],
  ["read as a type", "function f(a: boolean, b: boolean) {}\nexport type F = typeof f;"],
  ["given a separate type", "const f: F = (a: boolean, b: boolean) => a && b;\nexport const x = f(true, false);"],
  ["called with a spread", "function f(a: boolean, b: boolean) {}\nexport const x = f(...flags);"],
  ["called with parentheses around an argument", "function f(a: boolean, b: boolean) {}\nexport const x = f((p, q), true);"],
  ["called with too few arguments", "function f(a: boolean, b: boolean) {}\nexport const x = f(true);"],
  ["reading arguments", "function f(a: boolean, b: boolean) { return arguments.length; }\nexport const x = f(true, false);"],
  ["holding a directive", 'function f(a: boolean, b: boolean) { "use strict"; }\nexport const x = f(true, false);'],
  ["with a comment in its parameters", "function f(a: boolean, /* why */ b: boolean) {}\nexport const x = f(true, false);"],
  ["with a rest parameter", "function f(a: boolean, b: boolean, ...c: string[]) {}\nexport const x = f(true, false);"],
  ["with a computed default", "function f(a: boolean, b: boolean = a) {}\nexport const x = f(true, false);"],
  ["with a type that reads a parameter", "function f(a: boolean, b: boolean, c: typeof a) {}\nexport const x = f(true, false, true);"],
  ["with an unused parameter", "function f(_a: boolean, b: boolean): boolean { return b; }\nexport const x = f(true, false);"],
  ["with a default for a type that allows undefined", "function f(a: boolean | undefined = true, b: boolean): void { a = undefined; }\nexport const x = f(true, false);"],
  ["with a type that reads this", "export class C { m() { const f = (a: boolean, b: boolean, o: this): void => {}; f(true, false, this); } }"],
  ["whose type predicate may be inferred", "function f(x: string | null, a: boolean, b: boolean) { log(a, b); return x !== null; }\nexport const x = f(s, true, false);"],
  ["with type parameters", "function f<T>(a: boolean, b: boolean, c: T) {}\nexport const x = f(true, false, 1);"],
  ["in a script", "function f(a: boolean, b: boolean) {}\nf(true, false);"],
] as const;

ruleTester().run("no-adjacent-boolean-parameters fix", rule, {
  valid: FIXED.map(([, , output]) => output),
  invalid: [
    ...FIXED.map(([name, code, output]) => ({ name, code, output, errors: [ERROR] })),
    ...UNFIXED.map(([name, code]) => ({ name: `leaves a function ${name}`, code, output: null, errors: [ERROR] })),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-adjacent-boolean-parameters"])).resolves.toBeGreaterThan(0);
});
