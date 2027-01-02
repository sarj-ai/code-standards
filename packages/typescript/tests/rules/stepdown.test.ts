// vitest: shared-module-graph
import { expect, it } from "vitest";

import rule from "../../src/rules/stepdown.js";
import {
  ErasedPrivate,
  ReorderedPrivate,
} from "../fixtures/private-member-reflection.js";
import { ruleTester, RuleTester } from "./_tester.js";

const RULE_TESTER = new RuleTester({
  eslintCompat: true,
  languageOptions: { parserOptions: { lang: "ts" } },
});

const CALLER_FIRST_EXAMPLE =
  "function run() { return load(); }\nfunction load() { return 1; }";
const HELPER_FIRST_EXAMPLE =
  "function load() { return 1; }\nfunction run() { return load(); }";

const DEEP_CYCLE_SIZE = 12_000;
const DEEP_CYCLE = Array.from(
  { length: DEEP_CYCLE_SIZE },
  (_unused, index) =>
    `function f${index}() { return f${(index + 1) % DEEP_CYCLE_SIZE}(); }`,
).join("\n");
const DEEP_CHAIN_SIZE = 14;
const DEEP_CHAIN = `class Service { ${Array.from(
  { length: DEEP_CHAIN_SIZE },
  (_unused, offset) => {
    const index = DEEP_CHAIN_SIZE - offset - 1;
    return index === DEEP_CHAIN_SIZE - 1
      ? `private helper${index}() { return 1; }`
      : `private helper${index}() { return this.helper${index + 1}(); }`;
  },
).join(" ")} }`;

function helperAbove(data: { helper: string; caller: string }) {
  return { messageId: "helperAboveOnlyCaller", data };
}

RULE_TESTER.run("stepdown", rule, {
  valid: [
    {
      name: "delegates public callers to accessibility ordering in private-band mode",
      code: "class Service { private load() { return 1; } public run() { return this.load(); } }",
      options: [{ privateBandOnly: true }],
    },
    {
      name: "delegates implicit public callers in private-band mode",
      code: "class Service { private load() { return 1; } run() { return this.load(); } }",
      options: [{ privateBandOnly: true }],
    },
    {
      name: "delegates protected callers in private-band mode",
      code: "class Service { private load() { return 1; } protected run() { return this.load(); } }",
      options: [{ privateBandOnly: true }],
    },
    {
      name: "delegates public constructors and accessors in private-band mode",
      code: "class Service { private load() { return 1; } public constructor() { this.load(); } } class Reader { private load() { return 1; } public get value() { return this.load(); } } class Writer { private save(value: number) {} public set value(value: number) { this.save(value); } }",
      options: [{ privateBandOnly: true }],
    },
    {
      name: "delegates public static callers in private-band mode",
      code: "class Service { private static load() { return 1; } static run() { return this.load(); } }",
      options: [{ privateBandOnly: true }],
    },
    {
      name: "does not infer ordering across conditional block scopes",
      code: "function outer(flag: boolean) { if (flag) { function load() { return 1; } function run() { return load(); } run(); } }",
    },
    {
      name: "does not assume a cyclic receiver alias is unrelated",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } const a = b; const b = a; a['load']();",
    },
    {
      name: "keeps a nested helper below its caller",
      code: "function outer() { function run() { return load(); } function load() { return 1; } return run(); }",
    },
    {
      name: "pins an escaped nested helper",
      code: "function outer() { function load() { return 1; } function run() { return load(); } consume(load); return run(); }",
    },
    {
      name: "pins a nested helper captured by a deeper callback",
      code: "function outer() { function load() { return 1; } function run() { return () => load(); } return run(); }",
    },
    {
      name: "keeps nested mutual recursion together",
      code: "function outer() { function load() { return run(); } function run() { return load(); } return run(); }",
    },
    {
      name: "does not move a nested const across eager execution",
      code: "function outer() { const load = () => 1; run(); function run() { return load(); } }",
    },
    {
      name: "does not move a nested const past a return",
      code: "function outer() { const load = () => 1; return run(); function run() { return load(); } }",
    },
    {
      name: "does not move a nested const across an initializer",
      code: "function outer() { const load = () => 1; const value = run(); function run() { return load(); } return value; }",
    },
    {
      name: "does not move a nested multi-declarator",
      code: "function outer() { const load = () => 1, other = 2; function run() { return load(); } return run(); }",
    },
    {
      name: "does not confuse shadowed nested bindings",
      code: "function outer() { function load() { return 1; } function run(load: () => number) { return load(); } return run(load); }",
    },
    {
      name: "pins a nested helper with two callers",
      code: "function outer() { function load() { return 1; } function run() { return load(); } function again() { return load(); } return run() + again(); }",
    },
    {
      name: "pins a nested helper used in a class initializer",
      code: "function outer() { function load() { return 1; } class Nested { static value = load(); } function run() { return load(); } return run(); }",
    },
    {
      name: "pins a nested mutable alias",
      code: "function outer() { function load() { return 1; } function run() { let call = load; return call(); } return run(); }",
    },
    {
      name: "keeps nested overload implementations together",
      code: "function outer() { function load(): number; function load() { return 1; } function run() { return load(); } return run(); }",
    },
    {
      name: "pins an external instance alias with bracket access",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } const service = new Service(); service['load']();",
    },
    {
      name: "pins a wrapped external instance alias with bracket access",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } const service = new Service(); const alias = service as Service; alias['load']();",
    },
    {
      name: "pins an external static alias with bracket access",
      code: "class Service { private static load() { return 1; } static run() { return this.load(); } } const alias = Service; alias['load']();",
    },
    {
      name: "pins a dynamic external access on a known instance",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } const service = new Service(); service[key]();",
    },
    {
      name: "keeps ambiguous external receivers conservative",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } const other = unknown(); other['load']();",
    },
    {
      name: "keeps reassigned external receivers conservative",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } let other = {}; other = new Service(); other['load']();",
    },
    {
      name: "accepts the documented caller-first order (documented path keeps it distinct from a same-code case)",
      filename: "src/run.ts",
      code: CALLER_FIRST_EXAMPLE,
    },
    {
      name: "handles a deep cyclic graph without recursive stack overflow",
      code: DEEP_CYCLE,
    },
    {
      name: "allows a module helper below its sole caller",
      code: "function run() { return load(); }\nfunction load() { return 1; }",
    },
    {
      name: "allows an exported helper",
      code: "export function load() { return 1; }\nfunction run() { return load(); }",
    },
    {
      name: "allows helpers with multiple callers",
      code: "function load() { return 1; }\nfunction first() { return load(); }\nfunction second() { return load(); }",
    },
    {
      name: "allows callback references",
      code: "function normalize(v: string) { return v.trim(); }\nfunction run(xs: string[]) { return xs.map(normalize); }",
    },
    {
      name: "allows references from nested callbacks",
      code: "function load() { return 1; }\nfunction run(xs: number[]) { return xs.map(() => load()); }",
    },
    {
      name: "allows a helper below its arrow-function caller",
      code: "const run = () => load();\nconst load = () => 1;",
    },
    {
      name: "does not reason about a reassigned function binding",
      code: "let load = () => 1;\nload = () => 2;\nfunction run() { return load(); }",
    },
    {
      name: "allows recursive call-graph cycles",
      code: "function odd(n: number): boolean { return n > 0 && even(n - 1); }\nfunction even(n: number): boolean { return n === 0 || odd(n - 1); }",
    },
    {
      name: "allows a cycle through an exported caller",
      code: "function load() { return run(); }\nexport function run() { return load(); }",
    },
    {
      name: "allows overload declarations",
      code: "function load(value: string): string;\nfunction load(value: number): number;\nfunction load(value: string | number) { return value; }\nfunction run() { return load(1); }",
    },
    {
      name: "does not move a helper across an initialized class field",
      code: "class Service { private load() { return 1; } state = register(this); private run() { return this.load(); } }",
    },
    {
      name: "does not move a helper across a static initialization block",
      code: "class Service { private load() { return 1; } static { register(Service); } private run() { return this.load(); } }",
    },
    {
      name: "does not move a helper below a decorated caller",
      code: "class Service { private load() { return 1; } @register private run() { return this.load(); } }",
    },
    {
      name: "allows public and protected methods",
      code: "class Service { public load() { return 1; } protected parse() { return 2; } run() { return this.load() + this.parse(); } }",
    },
    {
      name: "allows a private method referenced as a value",
      code: "class Service { private normalize(v: string) { return v.trim(); } run(xs: string[]) { return xs.map(this.normalize); } }",
    },
    {
      name: "allows a private method referenced by a class field",
      code: "class Service { private normalize(v: string) { return v.trim(); } handler = this.normalize; run(v: string) { return this.normalize(v); } }",
    },
    {
      name: "does not suggest reordering a cycle through a public method",
      code: "class Service { private load() { return this.run(); } public run() { return this.load(); } }",
    },
    {
      name: "does not suggest reordering a cycle through a protected method",
      code: "class Service { private load() { return this.run(); } protected run() { return this.load(); } }",
    },
    {
      name: "does not move a const helper across eager execution",
      code: "const load = () => 1; run(); function run() { return load(); }",
    },
    {
      name: "does not move a const helper across an initializer",
      code: "const load = () => 1; const result = run(); function run() { return load(); }",
    },
    {
      name: "does not move an individual helper from a multi-declarator statement",
      code: "const load = () => 1, other = run(); function run() { return load(); }",
    },
    {
      name: "pins an escaped local callable alias",
      code: "function load() { return 1; } function run() { const call = load; consume(call); return call(); }",
    },
    {
      name: "pins a callable alias used by a nested callback",
      code: "function load() { return 1; } function run() { const call = load; return () => call(); }",
    },
    {
      name: "pins a mutable callable alias",
      code: "function load() { return 1; } function run() { let call = load; return call(); }",
    },
    {
      name: "pins a class receiver that can be reassigned",
      code: "let Service = class { private static load() { return 1; } static run() { return Service.load(); } };",
    },
    {
      name: "pins an escaped method alias",
      code: "class Service { private load() { return 1; } run() { const call = this.load; consume(call); return call(); } }",
    },
    {
      name: "pins a dynamic computed receiver reference",
      code: "class Service { private load() { return 1; } run(key: string) { return this.load() + this[key](); } }",
    },
    {
      name: "pins a dynamic computed reference through a mutable receiver alias",
      code: "class Service { private load() { return 1; } run() { return this.load(); } other(key: string) { let that = this; return that[key](); } }",
    },
    {
      name: "pins destructuring through an uncertain receiver",
      code: "class Service { private load() { return 1; } run() { return this.load(); } other() { let that = this; const { 'load': call } = that; return call(); } }",
    },
    {
      name: "pins a dynamic computed reference through a default receiver alias",
      code: "class Service { private load() { return 1; } run() { return this.load(); } other(key: string, that = this) { return that[key](); } }",
    },
    {
      name: "includes quoted method names when identifying cycles",
      code: "class Service { private load() { return this.hop(); } run() { return this.load(); } 'hop'() { return this.run(); } }",
    },
    {
      name: "includes overloaded method implementations when identifying cycles",
      code: "class Service { private load() { return this.hop(); } run() { return this.load(); } hop(): number; hop() { return this.run(); } }",
    },
    {
      name: "pins callers whose computed method identity is unknown",
      code: "class Service { private load() { return 1; } run() { return this.load(); } ['other' + suffix]() { return this.load(); } }",
    },
    {
      name: "pins a quoted destructuring reference",
      code: "class Service { private load() { return 1; } run() { const { 'load': call } = this; return this.load() + call(); } }",
    },
    {
      name: "pins a computed destructuring reference",
      code: "class Service { private load() { return 1; } run(key: string) { const { [key]: call } = this; return this.load() + call(); } }",
    },
    {
      name: "pins destructuring in a parameter default",
      code: "class Service { private load() { return 1; } run({ 'load': call } = this) { return this.load() + call(); } }",
    },
    {
      name: "pins a destructuring assignment",
      code: "class Service { private load() { return 1; } run() { let call; ({ 'load': call } = this); return this.load() + call(); } }",
    },
    {
      name: "pins an escaping receiver alias",
      code: "class Service { private load() { return 1; } run() { const self = this; consume(self); return this.load(); } }",
    },
    {
      name: "pins a receiver alias used in a nested function",
      code: "class Service { private load() { return 1; } run() { const self = this; const callback = () => self.load(); return this.load(); } }",
    },
    {
      name: "keeps mixed static and instance call cycles intact",
      code: "class Service { private load() { return Service.run(); } static run(value: Service) { return value.load(); } }",
    },
    {
      name: "pins a callable referenced inside a nested class",
      code: "class Service { private load() { return 1; } run() { class Nested { run() { return this.load(); } } return this.load(); } }",
    },
    {
      name: "allows a private method destructured from this",
      code: "class Service { private load() { return 1; } private run() { const { load } = this; return this.load() + load.call(this); } }",
    },
    {
      name: "allows wrapped and rest destructuring from this",
      code: "class Service { private load() { return 1; } private run() { const { load, ...rest } = this as Service; return this.load() + load.call(rest); } }",
    },
    {
      name: "allows a private method referenced through a default this alias",
      code: "class Service { private load() { return 1; } private run(self = this) { return this.load() + self.load(); } }",
    },
    {
      name: "allows another instance to reference the same private method",
      code: "class Service { private load() { return 1; } private run(other: Service) { return this.load() + other.load(); } }",
    },
    {
      name: "allows another instance reference from a class field",
      code: "class Service { private load() { return 1; } private run() { return this.load(); } other!: Service; handler = () => this.other.load(); }",
    },
    {
      name: "allows a private static helper referenced by a method decorator",
      code: "class Service { private static load() { return 1; } @deco(Service.load) private run() { return Service.load(); } }",
    },
    {
      name: "pins a private helper referenced while evaluating a parameter decorator",
      code: "class Service { private static load() { return 1; } private run(@deco(Service.load()) value: string) { return value; } }",
    },
    {
      name: "allows a private method called through a computed property",
      code: "class Service { private load() { return 1; } run() { return this['load'](); } }",
    },
    {
      name: "allows test files",
      filename: "/repo/src/service.test.ts",
      code: "function helper() { return 1; }\nfunction testThing() { return helper(); }",
    },
    {
      name: "allows generated files (cwd /repo: Oxlint's default cwd would hide generated/)",
      filename: "/repo/src/generated/service.ts",
      cwd: "/repo",
      code: "function helper() { return 1; }\nfunction run() { return helper(); }",
    },
    {
      name: "allows an external bracket reference to a private method",
      code: "class Service { private load() { return 1; } private run() { return this.load(); } }\nnew Service()['load']();",
    },
    {
      name: "does not confuse a shadow of the class name with a static call",
      code: "class Service { private static load() { return 1; } private run(Service: { load(): number }) { return Service.load(); } }",
    },
    {
      name: "pins a const helper also referenced eagerly between helper and const caller",
      code: "const load = () => 1;\nconst x = load();\nconst run = () => load();",
    },
    {
      name: "does not move a const helper across an identifier initializer before a hoisted function",
      code: "const load = () => 1;\nconst other = existingVar;\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a member access initializer before a hoisted function",
      code: "const load = () => 1;\nconst other = obj.prop;\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a custom new expression before a hoisted function",
      code: "const load = () => 1;\nconst other = new CustomSet();\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a shadowed Set constructor before a hoisted function",
      code: "const Set = CustomSet;\nconst load = () => 1;\nconst other = new Set(['a']);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a shadowed Map constructor before a hoisted function",
      code: "const Map = CustomMap;\nconst load = () => 1;\nconst other = new Map([['a', 1]]);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a shadowed RegExp constructor before a hoisted function",
      code: "const RegExp = CustomRegExp;\nconst load = () => 1;\nconst other = new RegExp('a', 'u');\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a shadowed Object.freeze call before a hoisted function",
      code: "const Object = { freeze: <T>(x: T) => x };\nconst load = () => 1;\nconst other = Object.freeze({ a: 1 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Set with a dynamic iterable before a hoisted function",
      code: "const load = () => 1;\nconst other = new Set(dynamicArr);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Set with an impure element before a hoisted function",
      code: "const load = () => 1;\nconst other = new Set([fn()]);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Set with a non-array object literal before a hoisted function",
      code: "const load = () => 1;\nconst other = new Set({ a: 1 } as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Set with extra arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = new (Set as new (...args: unknown[]) => unknown)(['a'], fn());\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Set with a spread element before a hoisted function",
      code: "const load = () => 1;\nconst other = new Set([...items]);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with a non-pair entry before a hoisted function",
      code: "const load = () => 1;\nconst other = new Map([['a']] as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with a 3-element entry before a hoisted function",
      code: "const load = () => 1;\nconst other = new Map([['a', 1, fn()]] as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with a sparse hole entry before a hoisted function",
      code: "const load = () => 1;\nconst other = new Map([, ['a', 1]] as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with an impure value before a hoisted function",
      code: "const load = () => 1;\nconst other = new Map([['a', fn()]]);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with an impure key before a hoisted function",
      code: "const load = () => 1;\nconst other = new Map([[fn(), 1]]);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with extra arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = new (Map as new (...args: unknown[]) => unknown)([['a', 1]], fn());\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with a spread element before a hoisted function",
      code: "const load = () => 1;\nconst other = new Map([...entries]);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new Map with a dynamic iterable before a hoisted function",
      code: "const load = () => 1;\nconst other = new Map(dynamicEntries);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new RegExp with a dynamic pattern before a hoisted function",
      code: "const load = () => 1;\nconst other = new RegExp(pattern, 'u');\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new RegExp with dynamic flags before a hoisted function",
      code: "const load = () => 1;\nconst other = new RegExp('a', flags);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new RegExp with 3 or more arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = new (RegExp as new (...args: unknown[]) => unknown)('a', 'u', fn());\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new RegExp with 0 arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = new RegExp();\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new RegExp with spread arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = new RegExp(...args);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across new RegExp with a non-string pattern before a hoisted function",
      code: "const load = () => 1;\nconst other = new RegExp(123 as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.freeze on an identifier before a hoisted function",
      code: "const load = () => 1;\nconst other = Object.freeze(objVar);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.freeze with an impure property value before a hoisted function",
      code: "const load = () => 1;\nconst other = Object.freeze({ a: fn() });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.freeze with multiple arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = (Object.freeze as (...args: unknown[]) => unknown)({ a: 1 }, { b: 2 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.freeze with no arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = (Object.freeze as () => unknown)();\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.freeze with spread arguments before a hoisted function",
      code: "const load = () => 1;\nconst other = Object.freeze(...args);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.seal before a hoisted function",
      code: "const load = () => 1;\nconst other = Object.seal({ a: 1 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Custom.freeze before a hoisted function",
      code: "const load = () => 1;\nconst other = Custom.freeze({ a: 1 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across computed Object[void run() || 'freeze'] before a hoisted function",
      code: "const load = () => 1;\nconst other = Object[void run() || 'freeze']({ a: 1 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across computed Object[(run(), 'freeze')] before a hoisted function",
      code: "const load = () => 1;\nconst other = Object[(run(), 'freeze')]({ a: 1 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an optional Object.freeze?.() call before a hoisted function",
      code: "const load = () => 1;\nconst other = Object.freeze?.({ a: 1 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an optional Object?.freeze() call before a hoisted function",
      code: "const load = () => 1;\nconst other = Object?.freeze({ a: 1 });\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an in binary expression over pure literals before a hoisted function",
      code: "const load = () => 1;\nconst other = 'a' in {};\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an instanceof binary expression over pure literals before a hoisted function",
      code: "const load = () => 1;\nconst other = 1 instanceof ({} as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an array spread before a hoisted function",
      code: "const load = () => 1;\nconst other = [...items];\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an object spread before a hoisted function",
      code: "const load = () => 1;\nconst other = { ...base };\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an object getter before a hoisted function",
      code: "const load = () => 1;\nconst other = { get x() { return 1; } };\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a computed object key before a hoisted function",
      code: "const load = () => 1;\nconst other = { [key]: 1 };\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an interpolated template literal before a hoisted function",
      code: "const load = () => 1;\nconst other = `${a}`;\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a destructuring variable declaration before a hoisted function",
      code: "const load = () => 1;\nconst { a } = { a: 1 };\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across a using declaration before a hoisted function",
      code: "const load = () => 1;\nusing r = { a: 1 };\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across an await using declaration before a hoisted function",
      code: "async function outer() { const load = () => 1; await using r = null; function run() { return load(); } return run(); }",
    },
    {
      name: "does not move a const helper below a decorated class",
      code: "const helper = () => 1;\n@dec class Service { static run() { return helper(); } }",
    },
    {
      name: "does not move a const helper below a class with a static block",
      code: "const helper = () => 1;\nclass Service { static { Service.run(); } static run() { return helper(); } }",
    },
    {
      name: "does not move a const helper below a class with an impure static field",
      code: "const helper = () => 1;\nclass Service { static value = Service.run(); static run() { return helper(); } }",
    },
    {
      name: "does not move a const helper below a class with a decorated method",
      code: "const helper = () => 1;\nclass Service { @dec run() { return helper(); } }",
    },
    {
      name: "does not move a const helper below a class with a parameter decorator",
      code: "const helper = () => 1;\nclass Service { run(@dec x: number) { return helper() + x; } }",
    },
    {
      name: "pins a helper called inside a class static block",
      code: "function helper() { return 1; }\nclass Service { static { helper(); } }",
    },
    {
      name: "pins a helper called inside a class static field initializer",
      code: "function helper() { return 1; }\nclass Service { static value = helper(); }",
    },
    {
      name: "pins a helper called inside a class extends clause",
      code: "function helper() { return Base; }\nclass Service extends helper() {}",
    },
    {
      name: "pins a helper called inside a method parameter decorator",
      code: "function helper() { return 1; }\nclass Service { run(@dec(helper()) x: number) { return x; } }",
    },
    {
      name: "allows a helper called by both a class and a top-level function",
      code: "function helper() { return 1; }\nclass Service { run() { return helper(); } }\nfunction other() { return helper(); }",
    },
    {
      name: "allows a helper called by two different classes",
      code: "function helper() { return 1; }\nclass First { run() { return helper(); } }\nclass Second { run() { return helper(); } }",
    },
    {
      name: "pins a helper passed as a callback inside a class method",
      code: "function helper(x: number) { return x; }\nclass Service { run(xs: number[]) { return xs.map(helper); } }",
    },
    {
      name: "pins a helper called inside a nested callback of a class method",
      code: "function helper() { return 1; }\nclass Service { run(xs: number[]) { return xs.map(() => helper()); } }",
    },
    {
      name: "allows mutual recursion between a helper constructing a class and the class method calling the helper",
      code: "function helper() { return new Service().run(); }\nclass Service { run() { return helper(); } }",
    },
    {
      name: "allows mutual recursion between a helper calling a static method and the class calling the helper",
      code: "function helper() { return Service.run(); }\nclass Service { static run() { return helper(); } }",
    },
    {
      name: "allows mutual recursion between a helper reading a static getter and the class calling the helper",
      code: "function helper() { return Service.value; }\nclass Service { static get value() { return helper(); } }",
    },
    {
      name: "allows mutual recursion between a helper writing a static setter and the class calling the helper",
      code: "function helper(v: number) { Service.value = v; }\nclass Service { static set value(v: number) { helper(v); } }",
    },
    {
      name: "keeps a class declaration as a runtime barrier for a const helper called by a later hoisted function",
      code: "const helper = () => 1;\nclass Other { static { run(); } }\nfunction run() { return helper(); }",
    },
    {
      name: "allows a module helper already placed below its sole class caller",
      code: "export class Service { run() { return helper(); } }\nfunction helper() { return 1; }",
    },
    {
      name: "does not resolve a forward-referenced const as a pure literal before a hoisted function",
      code: "const load = () => 1;\nconst SET = new Set(ACTIONS);\nconst ACTIONS = ['a'] as const;\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve a self-referential const cycle as a pure literal before a hoisted function",
      code: "const load = () => 1;\nconst LOOP: unknown = { self: LOOP };\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve a let binding as a pure literal before a hoisted function",
      code: "let MAX = 1024;\nconst load = () => 1;\nconst LIMITS = { EXIF: MAX };\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve a var binding as a pure literal before a hoisted function",
      code: "var MAX = 1024;\nconst load = () => 1;\nconst LIMITS = { EXIF: MAX };\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve an imported binding as a pure literal before a hoisted function",
      code: "import { ACTIONS } from './actions';\nconst load = () => 1;\nconst SET = new Set(ACTIONS);\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve a non-pure prior const as a pure literal before a hoisted function",
      code: "const X = getValue();\nconst load = () => 1;\nconst Y = { a: X };\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.freeze of a prior pure const object",
      code: "const BASE = { a: 1 };\nconst load = () => 1;\nconst FROZEN = Object.freeze(BASE);\nfunction run() { return load(); }",
    },
    {
      name: "does not move a const helper across Object.freeze of a type-asserted prior pure const object",
      code: "const BASE = { a: 1 };\nconst load = () => 1;\nconst FROZEN = Object.freeze(BASE as { a: number });\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve a getter-valued const in an object spread before a hoisted function",
      code: "const WITH_GETTER = { get a() { return 1; } };\nconst load = () => 1;\nconst COMBINED = { ...WITH_GETTER };\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve a function-valued const as a pure literal property before a hoisted function",
      code: "const fn = () => 1;\nconst load = () => 1;\nconst MAP = { fn };\nfunction run() { return load(); }",
    },
    {
      name: "drops non-primitive pure bindings across an earlier runtime barrier",
      code: "const ACTIONS = ['a'];\nmutate(ACTIONS);\nconst load = () => 1;\nconst SET = new Set(ACTIONS);\nfunction run() { return load(); }",
    },
    {
      name: "does not allow new Set over a prior pure plain object before a hoisted function",
      code: "const OBJ = { a: 1 };\nconst load = () => 1;\nconst SET = new Set(OBJ as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not allow array spread of a prior pure plain object before a hoisted function",
      code: "const OBJ = { a: 1 };\nconst load = () => 1;\nconst ARR = [...(OBJ as never)];\nfunction run() { return load(); }",
    },
    {
      name: "does not allow object spread of a prior pure array before a hoisted function",
      code: "const ARR = ['a'];\nconst load = () => 1;\nconst OBJ = { ...ARR };\nfunction run() { return load(); }",
    },
    {
      name: "does not allow template interpolation of a prior pure non-primitive const",
      code: "const OBJ = { a: 1 };\nconst load = () => 1;\nconst LABEL = `${OBJ}`;\nfunction run() { return load(); }",
    },
    {
      name: "does not allow binary arithmetic over a prior pure non-primitive const",
      code: "const OBJ = { a: 1 };\nconst load = () => 1;\nconst VAL = (OBJ as unknown as number) + 1;\nfunction run() { return load(); }",
    },
    {
      name: "does not allow unary operations over a prior pure non-primitive const",
      code: "const OBJ = { a: 1 };\nconst load = () => 1;\nconst VAL = !OBJ;\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve an outer-scope const inside a nested function body",
      code: "const MAX = 1024;\nfunction outer() { const load = () => 1; const LIMITS = { EXIF: MAX }; function run() { return load(); } return run(); }",
    },
    {
      name: "does not resolve a parameter that shadows an outer pure const",
      code: "const MAX = 1024;\nfunction outer(MAX: number) { const load = () => 1; const LIMITS = { EXIF: MAX }; function run() { return load(); } return run(); }",
    },
    {
      name: "does not treat a class static field spreading a barrier-tainted prior object as deferred",
      code: "const BASE = { a: 1 };\nmutate(BASE);\nconst helper = () => 1;\nclass Service { static CFG = { ...BASE }; run() { return helper(); } }",
    },
    {
      name: "does not allow new RegExp with a prior pure numeric pattern",
      code: "const NUM = 123;\nconst load = () => 1;\nconst RE = new RegExp(NUM as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not allow new RegExp with prior pure numeric flags",
      code: "const PAT = 'a';\nconst FLAGS = 123;\nconst load = () => 1;\nconst RE = new RegExp(PAT, FLAGS as never);\nfunction run() { return load(); }",
    },
    {
      name: "does not record an earlier declarator from a multi-declarator statement that fails purity",
      code: "const A = 1, B = init();\nconst load = () => 1;\nconst C = { a: A };\nfunction run() { return load(); }",
    },
    {
      name: "does not resolve a const binding that has a write reference",
      code: "const MAX = 1024;\nfunction mutate() { MAX = 2048; }\nconst load = () => 1;\nconst LIMITS = { EXIF: MAX };\nfunction run() { return load(); }",
    },
  ],
  invalid: [
    {
      name: "preserves CRLF while ordering a declaration-only module",
      code: "function load() { return 1; }\r\nexport function run() { return load(); }",
      output:
        "export function run() { return load(); }\r\nfunction load() { return 1; }",
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper that shares its first line with an import",
      code: [
        "import './init.js'; function load() { return 1; }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a hoisted helper across an eager statement",
      code: "function load() { return 1; }\nexport function run() { return load(); }\nconst initialized = run();",
      output: "export function run() { return load(); }\nfunction load() { return 1; }\nconst initialized = run();",
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a generic helper",
      code: "function load<T>() { return 1; }\nexport function run() { return load(); }",
      output: "export function run() { return load(); }\nfunction load<T>() { return 1; }",
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a helper with a comment inside it",
      code: "function load() /* keep location */ { return 1; }\nexport function run() { return load(); }",
      output: "export function run() { return load(); }\nfunction load() /* keep location */ { return 1; }",
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a helper in a module with two exports",
      code: "function load() { return 1; }\nexport function run() { return load(); }\nexport function another() { return 2; }",
      output: "export function run() { return load(); }\nfunction load() { return 1; }\nexport function another() { return 2; }",
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "leaves an unrelated function below the moved helper",
      code: "function load() { return 1; }\nexport function run() { return load(); }\nfunction unused() { return 2; }",
      output: "export function run() { return load(); }\nfunction load() { return 1; }\nfunction unused() { return 2; }",
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a helper when the caller uses eval",
      code: 'function load() { return 1; }\nexport function run() { eval("load"); return load(); }',
      output: 'export function run() { eval("load"); return load(); }\nfunction load() { return 1; }',
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "applies the source-owned exact correction",
      filename: "src/autofix-example.ts",
      code: "function load() { return 1; }\nexport function run() { return load(); }",
      output:
        "export function run() { return load(); }\nfunction load() { return 1; }",
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "preserves standalone cross-accessibility ordering when explicitly disabled",
      code: "class Service { private load() { return 1; } public run() { return this.load(); } }",
      options: [{ privateBandOnly: false }],
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "still orders private callers within the private band",
      code: "class Service { private load() { return 1; } private run() { return this.load(); } }",
      options: [{ privateBandOnly: true }],
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "includes hash-private callers in the private band",
      code: "class Service { #load() { return 1; } #run() { return this.#load(); } }",
      options: [{ privateBandOnly: true }],
      errors: [helperAbove({ helper: "#load", caller: "#run" })],
    },
    {
      name: "includes private constructors in the private band",
      code: "class Service { private load() { return 1; } private constructor() { this.load(); } }",
      options: [{ privateBandOnly: true }],
      errors: [helperAbove({ helper: "load", caller: "constructor" })],
    },
    {
      name: "retains module function ordering in private-band mode",
      code: "function load() { return 1; }\nfunction run() { return load(); }",
      options: [{ privateBandOnly: true }],
      output: CALLER_FIRST_EXAMPLE,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports nested sibling functions",
      code: "function outer() { function load() { return 1; } function run() { return load(); } return run(); }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports nested const helpers in a safe declaration region",
      code: "const outer = () => { const load = () => 1; const run = () => load(); return run(); };",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a nested helper in a class method",
      code: "class Service { run() { function load() { return 1; } function handle() { return load(); } return handle(); } }",
      errors: [helperAbove({ helper: "load", caller: "handle" })],
    },
    {
      name: "follows a nonescaping nested callable alias",
      code: "function outer() { function load() { return 1; } function run() { const call = load; return call(); } return run(); }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports nested async helpers",
      code: "async function outer() { async function load() { return 1; } async function run() { return await load(); } return run(); }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "ignores an unrelated computed object property",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } const other = { load: 1 }; other['load'];",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "follows stable aliases of unrelated objects",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } const other = { load: 1 }; const alias = other; alias['load'];",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "resolves shadowed class names to unrelated object literals",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } function inspect() { const Service = { load: 1 }; return Service['load']; }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "ignores an unrelated object inside a method",
      code: "class Service { private load() { return 1; } run() { const other = { load: 1 }; return this.load() + other['load']; } }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "ignores an unrelated object in a later class field",
      code: "const other = { load: 1 }; class Service { private load() { return 1; } run() { return this.load(); } field = other['load']; }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "separates external static and instance property identities",
      code: "class Service { private load() { return 1; } static load() { return 2; } run() { return this.load(); } } Service['load']();",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "resolves shadowed unrelated receivers by binding",
      code: "class Service { private load() { return 1; } run() { return this.load(); } } function inspect(Service: number) { const other = {load: Service}; return other['load']; }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports the documented helper-first order",
      filename: "src/run.ts",
      code: HELPER_FIRST_EXAMPLE,
      output: CALLER_FIRST_EXAMPLE,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "counts a stable local receiver alias",
      code: "class Service { private load() { return 1; } run() { const self = this; return this.load() + self.load(); } }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "keeps static and instance method identities separate",
      code: "class Service { private load() { return 1; } static load() { return 2; } run() { return this.load(); } }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "resolves the immutable internal class name when its outer binding is reassigned",
      code: "class Service { private static load() { return 1; } static run() { return Service.load(); } } Service = replacement;",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "keeps static and instance callers separate",
      code: "class Service { private static load() { return 1; } static run() { return this.load(); } run() { return 2; } }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "counts a local nonescaping callable alias chain",
      code: "function load() { return 1; } function run() { const first = load; const second = first; return second(); }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "counts a local nonescaping method alias",
      code: "class Service { private load() { return 1; } run() { const call = this.load; return call(); } }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "recognizes erased wrappers around callable definitions and calls",
      code: "const load = (() => 1) satisfies () => number; function run() { return (load as () => number)!(); }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "recognizes erased wrappers around a method receiver and callable",
      code: "class Service { private load() { return 1; } run() { return ((this as Service).load satisfies () => number)!(); } }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "retains hoisted function movement across eager execution",
      code: "function load() { return 1; } run(); function run() { return load(); }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "keeps an overlapping deep dependency chain report-only instead of partially rewriting it",
      code: DEEP_CHAIN,
      output: null,
      errors: DEEP_CHAIN_SIZE - 1,
    },
    {
      name: "reports private helper ordering without rewriting reflected method order",
      code: "class Service { private load() { return 1; } public run() { return this.load(); } }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "counts an overloaded implementation as the helper's sole caller",
      code: "function load() { return 1; }\nfunction get(x: string): string;\nfunction get(x: number): number;\nfunction get(x: unknown) { return String(load()) + String(x); }",
      output: "function get(x: string): string;\nfunction get(x: number): number;\nfunction get(x: unknown) { return String(load()) + String(x); }\nfunction load() { return 1; }",
      errors: [helperAbove({ helper: "load", caller: "get" })],
    },
    {
      name: "includes a named default-export function as a caller",
      code: "function load() { return 1; }\nexport default function run() { return load(); }",
      output: "export default function run() { return load(); }\nfunction load() { return 1; }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "self recursion does not hide a module helper's sole external caller",
      code: "function walk(n: number): number { return n <= 0 ? 0 : walk(n - 1); }\nfunction run() { return walk(2); }",
      output: "function run() { return walk(2); }\nfunction walk(n: number): number { return n <= 0 ? 0 : walk(n - 1); }",
      errors: [helperAbove({ helper: "walk", caller: "run" })],
    },
    {
      name: "self recursion does not hide a private method's sole external caller",
      code: "class Service { private walk(n: number): number { return n <= 0 ? 0 : this.walk(n - 1); } private run() { return this.walk(2); } }",
      output: null,
      errors: [helperAbove({ helper: "walk", caller: "run" })],
    },
    {
      name: "reports a module helper above its sole caller",
      code: "function load() { return 1; }\nfunction run() { return load(); }",
      output: CALLER_FIRST_EXAMPLE,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const arrow helper above its sole arrow caller",
      code: "const load = () => 1;\nexport const run = () => load();",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "resolves a class expression through its outer const binding",
      code: "const Service = class { private static load() { return 1; } private static run() { return Service.load(); } };",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a helper above an exported function caller",
      code: "function load() { return 1; }\nexport function run() { return load(); }",
      output:
        "export function run() { return load(); }\nfunction load() { return 1; }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "does not mistake a source re-export for exporting the local helper",
      code: "function load() { return 1; }\nexport { load } from './remote.js';\nfunction run() { return load(); }",
      output: "export { load } from './remote.js';\nfunction run() { return load(); }\nfunction load() { return 1; }",
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports an explicitly private method above its sole private caller",
      code: "class Service {\n  private load() { return 1; }\n  private run() { return this.load(); }\n}",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a hash-private method above its sole private caller",
      code: "class Service { #load() { return 1; } private run() { return this.#load(); } }",
      output: null,
      errors: [helperAbove({ helper: "#load", caller: "run" })],
    },
    {
      name: "reports a hash-private helper above a hash-private caller",
      code: "class Service { #load() { return 1; } #run() { return this.#load(); } }",
      output: null,
      errors: [helperAbove({ helper: "#load", caller: "#run" })],
    },
    {
      name: "reports a private static helper called through the class binding",
      code: "class Service { private static load() { return 1; } private static run() { return Service.load(); } }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a helper called by a parameter default",
      code: "class Service { private load() { return 1; } private run(value = this.load()) { return value; } }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "keeps the reading order of sibling helpers and their own helpers in one pass",
      code: [
        "import \"./init.js\";",
        "",
        "function deep() { return 1; }",
        "",
        "function first() { return deep(); }",
        "",
        "const LIMIT = 2;",
        "function second() { return LIMIT; }",
        "",
        "export function run() { return first() + second(); }",
        "",
        "export const after = 3;",
      ].join("\n"),
      output: [
        "import \"./init.js\";",
        "",
        "const LIMIT = 2;",
        "",
        "export function run() { return first() + second(); }",
        "",
        "function first() { return deep(); }",
        "",
        "function deep() { return 1; }",
        "",
        "function second() { return LIMIT; }",
        "",
        "export const after = 3;",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }, { messageId: "helperAboveOnlyCaller" }, { messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "takes along a helper that is already below its caller",
      code: [
        "function load() { return parse(); }",
        "",
        "function parse() { return 1; }",
        "",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "export function run() { return load(); }",
        "",
        "function load() { return parse(); }",
        "",
        "function parse() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a caller past its non-movable const helper",
      code: [
        "function load() { return parse(); }",
        "const parse = () => 1;",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a caller past its non-movable commented function helper",
      code: [
        "function load() { return parse(); }",
        "/** Parses input. */",
        "function parse() { return 1; }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "withholds a transitive caller chain when a deeper non-movable helper would be stranded",
      code: [
        "function prepare() { return load(); }",
        "function load() { return parse(); }",
        "const parse = () => 1;",
        "export function run() { return prepare(); }",
      ].join("\n"),
      output: null,
      errors: [helperAbove({ helper: "prepare", caller: "run" })],
    },
    {
      name: "still moves a caller when its non-movable helper is already above it",
      code: [
        "const parse = () => 1;",
        "function load() { return parse(); }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "const parse = () => 1;",
        "export function run() { return load(); }",
        "function load() { return parse(); }",
      ].join("\n"),
      errors: [
        helperAbove({ helper: "parse", caller: "load" }),
        helperAbove({ helper: "load", caller: "run" }),
      ],
    },
    {
      name: "still moves a caller when its non-movable helper stays below the destination",
      code: [
        "function load() { return parse(); }",
        "export function run() { return load(); }",
        "const parse = () => 1;",
      ].join("\n"),
      output: [
        "export function run() { return load(); }",
        "function load() { return parse(); }",
        "const parse = () => 1;",
      ].join("\n"),
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "keeps a staying caller's already-below movable helper in place when the caller cannot move",
      code: [
        "function load() { return format() + parse(); }",
        "const LIMIT = 1;",
        "function format() { return LIMIT; }",
        "const parse = () => 1;",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "still fixes a movable helper above a caller withheld by a non-movable helper",
      code: [
        "function format() { return 1; }",
        "function load() { return format() + parse(); }",
        "const parse = () => 1;",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "function load() { return format() + parse(); }",
        "function format() { return 1; }",
        "const parse = () => 1;",
        "export function run() { return load(); }",
      ].join("\n"),
      errors: [
        helperAbove({ helper: "format", caller: "load" }),
        helperAbove({ helper: "load", caller: "run" }),
      ],
    },
    {
      name: "still moves an independent sibling helper when another sibling is withheld by a non-movable helper",
      code: [
        "function load() { return parse(); }",
        "const parse = () => 1;",
        "function extra() { return 2; }",
        "export function run() { return load() + extra(); }",
      ].join("\n"),
      output: [
        "function load() { return parse(); }",
        "const parse = () => 1;",
        "export function run() { return load() + extra(); }",
        "function extra() { return 2; }",
      ].join("\n"),
      errors: [
        helperAbove({ helper: "load", caller: "run" }),
        helperAbove({ helper: "extra", caller: "run" }),
      ],
    },
    {
      name: "leaves mutually recursive helpers alone and moves the single helper",
      code: [
        "function odd(n: number): boolean { return n > 0 && even(n - 1); }",
        "function even(n: number): boolean { return n === 0 || odd(n - 1); }",
        "function load() { return 1; }",
        "export function run() { return odd(load()); }",
      ].join("\n"),
      output: [
        "function odd(n: number): boolean { return n > 0 && even(n - 1); }",
        "function even(n: number): boolean { return n === 0 || odd(n - 1); }",
        "export function run() { return odd(load()); }",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper with a comment above it",
      code: [
        "import \"./init.js\";",
        "",
        "/** Loads. */",
        "function load() { return 1; }",
        "",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps the comments of the caller",
      code: [
        "import \"./init.js\";",
        "",
        "function load() { return 1; }",
        "",
        "// Section",
        "",
        "/** Runs. */",
        "export function run() { return load(); } // entry",
        "",
        "export const after = 1;",
      ].join("\n"),
      output: [
        "import \"./init.js\";",
        "",
        "// Section",
        "",
        "/** Runs. */",
        "export function run() { return load(); } // entry",
        "",
        "function load() { return 1; }",
        "",
        "export const after = 1;",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "leaves a comment behind the previous statement where it is",
      code: [
        "import \"./init.js\"; // first",
        "function load() { return 1; }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "import \"./init.js\"; // first",
        "export function run() { return load(); }",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper with a comment behind it",
      code: [
        "function load() { return 1; } // once",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper in a file with a lint range",
      code: [
        "function load() { return 1; }",
        "",
        "/* eslint-disable no-console */",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper in a file with a lint range end",
      code: [
        "function load() { return 1; }",
        "",
        "/* oxlint-enable */",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper in a file with a bare lint directive",
      code: [
        "function load() { return 1; }",
        "",
        "// eslint-disable-next-line",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper in a file with a region",
      code: [
        "function load() { return 1; }",
        "",
        "// #region main",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper in a file with a coverage range",
      code: [
        "function load() { return 1; }",
        "",
        "/* v8 ignore start */",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper in a file with a file-level TypeScript directive",
      code: [
        "function load() { return 1; }",
        "",
        "// @ts-nocheck",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a helper in a file with a reference directive",
      code: [
        "function load() { return 1; }",
        "",
        "/// <reference types=\"node\" />",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a neighbour whose own finding is switched off",
      code: [
        "import \"./init.js\";",
        "function load() { // oxlint-disable-line @sarj/stepdown",
        "  return 1;",
        "}",
        "function parse() { return 1; }",
        "export function run() { return load() + parse(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }, { messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not turn a string into a directive",
      code: [
        "function load() { return 1; }",
        "\"use server\";",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps directives first",
      code: [
        "\"use client\";",
        "\"use strict\";",
        "function load() { return 1; }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "\"use client\";",
        "\"use strict\";",
        "export function run() { return load(); }",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not join two statements without a semicolon",
      code: [
        "import \"./init.js\";",
        "const value = other",
        "function load() { return 1; }",
        "(globalThis as any).ready = true;",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a helper above a statement that starts with a bracket when the lines stay apart",
      code: [
        "const value = other;",
        "function load() { return 1; }",
        "(globalThis as any).ready = true;",
        "export function run() { return load(); }",
        "[1].map(String)",
      ].join("\n"),
      output: [
        "const value = other;",
        "(globalThis as any).ready = true;",
        "export function run() { return load(); }",
        "function load() { return 1; }",
        "[1].map(String)",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not move a function that is merged with a namespace",
      code: [
        "function load() { return 1; }",
        "namespace load { export const limit = 1; }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not join lines when a statement shares the helper's last line",
      code: [
        "function load() { return 1; } const limit = 1;",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps the indentation of a nested helper",
      code: [
        "export function outer() {",
        "  const limit = 1;",
        "",
        "  async function load() { return limit; }",
        "",
        "  const run = () => load();",
        "  return run();",
        "}",
      ].join("\n"),
      output: [
        "export function outer() {",
        "  const limit = 1;",
        "",
        "  const run = () => load();",
        "",
        "  async function load() { return limit; }",
        "  return run();",
        "}",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a helper below a directive for the whole file",
      code: [
        "/* eslint-disable no-console */",
        "import \"./init.js\";",
        "function load() { return 1; }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "/* eslint-disable no-console */",
        "import \"./init.js\";",
        "export function run() { return load(); }",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps a decorator in front of its exported class",
      code: [
        "function load() { return 1; }",
        "@register export class Box {}",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a helper past lines that were next to each other before",
      code: [
        "function load() { return 1; }",
        "class Box {}",
        "(globalThis as any).box = Box;",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "class Box {}",
        "(globalThis as any).box = Box;",
        "export function run() { return load(); }",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "leaves a helper that is already below its caller in place",
      code: [
        "function load() { return 1; }",
        "export function run() { return load() + parse(); }",
        "const LIMIT = 2;",
        "function parse() { return LIMIT; }",
        "export const after = 3;",
      ].join("\n"),
      output: [
        "export function run() { return load() + parse(); }",
        "function load() { return 1; }",
        "const LIMIT = 2;",
        "function parse() { return LIMIT; }",
        "export const after = 3;",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps a moved helper's blank line when the staying statement below it had none",
      code: [
        'import "./init.js";',
        "",
        "function load() { return 1; }",
        "const OTHER = 2;",
        "",
        "export function run() { return load() + OTHER; }",
      ].join("\n"),
      output: [
        'import "./init.js";',
        "",
        "const OTHER = 2;",
        "",
        "export function run() { return load() + OTHER; }",
        "",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps a staying statement's blank line when the moved helper above it had none",
      code: [
        'import "./init.js";',
        "function load() { return 1; }",
        "",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        'import "./init.js";',
        "",
        "export function run() { return load(); }",
        "",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps the blank lines between helpers that move together",
      code: [
        "import \"./init.js\";",
        "",
        "function load() { return 1; }",
        "",
        "function parse() { return 1; }",
        "export function run() { return load() + parse(); }",
        "",
        "export const after = 1;",
      ].join("\n"),
      output: [
        "import \"./init.js\";",
        "",
        "export function run() { return load() + parse(); }",
        "",
        "function load() { return 1; }",
        "",
        "function parse() { return 1; }",
        "",
        "export const after = 1;",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }, { messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "keeps helpers of different callers on their own lines",
      code: [
        "function load() { return 1; } function parse() { return 1; }",
        "export const first = () => load()",
        "export const second = () => parse()",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }, { messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "does not turn a block into the body of a declaration",
      code: [
        "declare module \"assets\"",
        "function load() { return 1; }",
        "{ (globalThis as any).ready = true; }",
        "export function run() { return load(); }",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "moves a helper past a lint directive for one line",
      code: [
        "function load() { return 1; }",
        "// oxlint-disable-next-line no-console",
        "export function run() { return load(); }",
      ].join("\n"),
      output: [
        "// oxlint-disable-next-line no-console",
        "export function run() { return load(); }",
        "function load() { return 1; }",
      ].join("\n"),
      errors: [{ messageId: "helperAboveOnlyCaller" }],
    },
    {
      name: "reports a const helper above a non-hoisted arrow caller across an eager statement",
      code: "const load = () => 1;\ninit();\nexport const run = () => load();",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a non-hoisted function expression caller across an impure initializer",
      code: "const load = () => 1;\nconst ready = init();\nexport const run = function () { return load(); };",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a non-hoisted caller even when caller is invoked right after",
      code: "const load = () => 1;\ninit();\nconst run = () => load();\nconst value = run();",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a nested const helper above a non-hoisted arrow caller across an eager statement",
      code: "function outer() { const load = () => 1; init(); const run = () => load(); return run(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted function caller across pure-literal variable declarations",
      code: "const load = () => 1;\nlet pinChanges: readonly string[] = [];\nlet empty: string | undefined;\nconst RE = /^a$/u;\nconst MAP = { a: 1, b: -2, c: [true, null, 'x', `y`, !0, void 0] } as const;\nconst CFG = ({ ok: true } satisfies Record<string, boolean>);\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted function caller across pure binary expressions",
      code: "const load = () => 1;\nconst RIYADH_OFFSET_MS = 3 * 60 * 60 * 1000;\nconst NEG_OFFSET = -(3 * 60 * 60 * 1000);\nconst MASK = (1 << 4) | 2;\nconst LABEL = 'a' + 'b';\nconst FLAG = 1 < 2;\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted function caller across unshadowed Set, Map, and RegExp constructors",
      code: "const load = () => 1;\nconst EMPTY_SET = new Set();\nconst TAGS = new Set<string>(['a', 'b']);\nconst CONST_SET = new Set(['a', 'b'] as const);\nconst EMPTY_MAP = new Map();\nconst WEIGHTS = new Map([['a', 1], ['b', 2 * 3]]);\nconst PATTERN_ONE_ARG = new RegExp('a');\nconst PATTERN_TEMPLATE = new RegExp(`a`);\nconst PATTERN_REGEX = new RegExp(/a/, 'u');\nconst PATTERN = new RegExp('a', 'u');\nconst CONCAT_PATTERN = new RegExp('^' + 'a$', 'i');\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted function caller across unshadowed Object.freeze calls",
      code: "const load = () => 1;\nconst CARD_KIND_AR = Object.freeze({ credit: 'a', debit: 'b' });\nconst LIST = Object.freeze(['a', 'b']);\nconst NESTED = Object.freeze({ offset: 3 * 60, tags: new Set(['a']) });\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a deferred class with pure Set, Map, binary, and Object.freeze static fields",
      code: "const helper = () => 1;\nexport class Service {\n  static OFFSET = 3 * 60 * 60 * 1000;\n  static TAGS = new Set<string>(['a', 'b']);\n  static WEIGHTS = new Map([['a', 1]]);\n  static RE = new RegExp('a', 'u');\n  static CFG = Object.freeze({ a: 1 });\n  run() { return helper(); }\n}",
      output: null,
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports a const helper above a hoisted function caller across pure literals in private-band mode",
      code: "const load = () => 1;\nconst RE = /^a$/u;\nexport function run() { return load(); }",
      options: [{ privateBandOnly: true }],
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports and autofixes a function helper above an exported class caller",
      code: "function helper() { return 1; }\n\nexport class Service {\n  run() { return helper(); }\n}",
      output: "export class Service {\n  run() { return helper(); }\n}\n\nfunction helper() { return 1; }",
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports and autofixes a function helper above a default-exported class caller",
      code: "function helper() { return 1; }\nexport default class Service {\n  run() { return helper(); }\n}",
      output: "export default class Service {\n  run() { return helper(); }\n}\nfunction helper() { return 1; }",
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports and autofixes a function helper called by multiple methods of one class",
      code: "function helper() { return 1; }\nclass Service {\n  first() { return helper(); }\n  second() { return helper(); }\n}",
      output: "class Service {\n  first() { return helper(); }\n  second() { return helper(); }\n}\nfunction helper() { return 1; }",
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports and autofixes a function helper above a class caller in private-band mode",
      code: "function helper() { return 1; }\nexport class Service {\n  run() { return helper(); }\n}",
      options: [{ privateBandOnly: true }],
      output: "export class Service {\n  run() { return helper(); }\n}\nfunction helper() { return 1; }",
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "does not treat a type-only class reference in a helper as mutual recursion",
      code: "function helper(s: Service) { return s; }\nexport class Service {\n  run() { return helper(this); }\n}",
      output: "export class Service {\n  run() { return helper(this); }\n}\nfunction helper(s: Service) { return s; }",
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "does not treat a plain static field read in a helper as mutual recursion",
      code: "function helper() { return Service.TAG; }\nexport class Service {\n  static TAG = 'svc';\n  run() { return helper(); }\n}",
      output: "export class Service {\n  static TAG = 'svc';\n  run() { return helper(); }\n}\nfunction helper() { return Service.TAG; }",
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports and autofixes a hoisted function helper above a decorated class with a static block",
      code: "function helper() { return 1; }\n@dec class Service {\n  static { Service.run(); }\n  static run() { return helper(); }\n}",
      output: "@dec class Service {\n  static { Service.run(); }\n  static run() { return helper(); }\n}\nfunction helper() { return 1; }",
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports a const helper above a deferred class caller",
      code: "const helper = () => 1;\nexport class Service {\n  run() { return helper(); }\n}",
      output: null,
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports a const helper above a deferred subclass caller across an eager statement",
      code: "const helper = () => 1;\ninit();\nexport class Service extends Base {\n  static tag = 'svc';\n  run() { return helper(); }\n}",
      output: null,
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports a const helper above a hoisted caller across Set constructed from prior pure const array or Set",
      code: "const ACTIONS = ['a', 'b'] as const;\nconst load = () => 1;\nconst SET = new Set(ACTIONS);\nconst SET2 = new Set(SET);\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted caller across object spreads and fresh Object.freeze over prior pure const objects",
      code: "const BASE = { a: 1 } as const;\nconst EXTRA = Object.freeze({ b: 2 });\nconst load = () => 1;\nconst COMBINED = { ...BASE, ...EXTRA, c: 3 };\nconst FROZEN_COPY = Object.freeze({ ...BASE });\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted caller across object values and shorthand referencing prior pure consts",
      code: "const MAX_CHUNK_BYTES = 1024;\nconst load = () => 1;\nconst LIMITS = { EXIF: MAX_CHUNK_BYTES, MAX_CHUNK_BYTES };\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted caller across array spreads of prior pure arrays and Sets",
      code: "const BASE_ITEMS = ['a'] as const;\nconst PRIOR_SET = new Set(BASE_ITEMS);\nconst load = () => 1;\nconst ALL = [...BASE_ITEMS, ...PRIOR_SET, 'extra'];\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a hoisted caller across templates, arithmetic, RegExp, and Map using prior pure primitive consts",
      code: "const PREFIX = 'api';\nconst MAX = 10;\nconst load = () => 1;\nconst PATH = `/${PREFIX}/${MAX}`;\nconst DOUBLE = MAX * 2;\nconst NEG = -MAX;\nconst FULL = PREFIX + '/v1';\nconst RE = new RegExp(FULL, 'u');\nconst MAP = new Map([[PREFIX, MAX]]);\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "keeps prior pure primitive consts usable after an earlier barrier",
      code: "const MAX = 1024;\ninit();\nconst load = () => 1;\nconst LIMITS = { EXIF: MAX };\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper across a pure multi-declarator const referencing an earlier declarator",
      code: "const load = () => 1;\nconst A = 1, B = A + 2;\nexport function run() { return load(); }",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
    {
      name: "reports a const helper above a deferred class whose static field uses prior pure consts",
      code: "const BASE = { a: 1 } as const;\nconst MAX = 10;\nconst helper = () => 1;\nexport class Service {\n  static CFG = { ...BASE, max: MAX };\n  run() { return helper(); }\n}",
      output: null,
      errors: [helperAbove({ helper: "helper", caller: "Service" })],
    },
    {
      name: "reports a nested const helper across Set over a prior same-scope pure const array",
      code: "function outer() {\n  const BASE = ['a'] as const;\n  const load = () => 1;\n  const SET = new Set(BASE);\n  function run() { return load(); }\n  return run();\n}",
      output: null,
      errors: [helperAbove({ helper: "load", caller: "run" })],
    },
  ],
});

ruleTester({ lang: "tsx" }).run("stepdown JSX components", rule, {
  valid: [
    {
      name: "allows a JSX helper component below its sole caller",
      code: "export function Page() { return <Helper />; }\nfunction Helper() { return <div />; }",
    },
    {
      name: "allows a JSX helper component rendered by two callers",
      code: "function Helper() { return <div />; }\nexport function First() { return <Helper />; }\nexport function Second() { return <Helper />; }",
    },
    {
      name: "pins a JSX member-expression namespace component",
      code: "function Helper() { return <div />; }\nexport function Page() { return <Helper.Sub />; }",
    },
    {
      name: "pins a JSX member-expression component with children",
      code: "function Helper() { return <div />; }\nexport function Page() { return <Helper.Sub><span /></Helper.Sub>; }",
    },
    {
      name: "pins a component passed as a JSX prop value",
      code: "function Helper() { return <div />; }\nexport function Page() { return <Comp component={Helper} />; }",
    },
    {
      name: "pins a component wrapped with memo or forwardRef",
      code: "function Helper() { return <div />; }\nexport function Page() { const Wrapped = memo(Helper); return <Wrapped />; }",
    },
    {
      name: "pins a JSX helper component rendered inside a nested callback",
      code: "function Helper() { return <div />; }\nexport function Page() { return <List render={() => <Helper />} />; }",
    },
    {
      name: "does not move a const JSX helper across an eager module statement",
      code: "const Helper = () => <div />;\ninit();\nexport function Page() { return <Helper />; }",
    },
    {
      name: "ignores lowercase intrinsic JSX elements that share a helper name",
      code: "function div() { return 1; }\nexport function Page() { return <div />; }",
    },
    {
      name: "pins a JSX helper component with a top-level property assignment",
      code: "function Helper() { return <div />; }\nHelper.displayName = 'Helper';\nexport function Page() { return <Helper />; }",
    },
    {
      name: "allows a helper below its memo-wrapped caller",
      code: 'import { memo } from "react";\nconst Page = memo(function Page() { return <Helper />; });\nfunction Helper() { return <div />; }',
    },
    {
      name: "does not treat a shadowed local memo as React.memo",
      code: "const memo = (fn: () => unknown) => fn();\nfunction Helper() { return <div />; }\nconst Page = memo(function Page() { return <Helper />; });",
    },
    {
      name: "does not treat an unimported bare memo call as React.memo",
      code: "function Helper() { return <div />; }\nconst Page = memo(function Page() { return <Helper />; });",
    },
    {
      name: "does not treat memo imported from a non-react module as React.memo",
      code: 'import { memo } from "./memo";\nfunction Helper() { return <div />; }\nconst Page = memo(function Page() { return <Helper />; });',
    },
    {
      name: "does not treat a shadowed local React.memo as React.memo",
      code: "const React = { memo: (fn: () => unknown) => fn() };\nfunction Helper() { return <div />; }\nconst Page = React.memo(function Page() { return <Helper />; });",
    },
    {
      name: "does not report a memo-wrapped component itself as a movable helper",
      code: 'import { memo } from "react";\nconst Board = memo(function Board() { return <div />; });\nexport function Overview() { return <Board />; }',
    },
    {
      name: "keeps memo as a runtime barrier for a const helper called below it",
      code: 'import { memo } from "react";\nconst helper = () => 1;\nconst Other = memo(function Other() { return <div />; });\nexport function run() { return helper(); }',
    },
    {
      name: "allows mutual recursion between a helper and a memo-wrapped component",
      code: 'import { memo } from "react";\nfunction Helper() { return <Board />; }\nconst Board = memo(function Board() { return <Helper />; });',
    },
    {
      name: "allows mutual recursion between a helper rendering a JSX class component and the class calling the helper",
      code: "function helper() { return <Service />; }\nclass Service extends Component { render() { return helper(); } }",
    },
    {
      name: "allows a helper already placed below its useCallback caller",
      code: 'import { useCallback } from "react";\nexport function Page() {\n  const poll = useCallback(() => helper(), []);\n  function helper() { return 1; }\n  return <button onClick={poll} />;\n}',
    },
    {
      name: "pins a helper referenced in a useCallback dependency array",
      code: 'import { useCallback } from "react";\nexport function Page() {\n  const helper = () => 1;\n  const poll = useCallback(() => helper(), [helper]);\n  return <button onClick={poll} />;\n}',
    },
    {
      name: "pins a helper invoked eagerly inside a useCallback dependency array",
      code: 'import { useCallback } from "react";\nexport function Page() {\n  const helper = () => 1;\n  const poll = useCallback(() => helper(), [helper()]);\n  return <button onClick={poll} />;\n}',
    },
    {
      name: "does not treat useMemo as a deferred wrapper for const helpers",
      code: 'import { useMemo } from "react";\nexport function Page() {\n  const helper = () => 1;\n  const compute = useMemo(() => () => helper(), []);\n  return <button onClick={compute} />;\n}',
    },
    {
      name: "does not treat synchronous useMemo callback as a deferred wrapper",
      code: 'import { useMemo } from "react";\nexport function Page() {\n  const helper = () => 1;\n  const value = useMemo(() => helper(), []);\n  return <span>{value}</span>;\n}',
    },
    {
      name: "does not report a useCallback binding itself as a movable helper",
      code: 'import { useCallback } from "react";\nexport function Page() {\n  const poll = useCallback(() => 1, []);\n  function run() { return poll(); }\n  return <button onClick={run} />;\n}',
    },
    {
      name: "keeps useCallback as a runtime barrier for a const helper called by a later hoisted function",
      code: 'import { useCallback } from "react";\nexport function Page() {\n  const helper = () => 1;\n  const other = useCallback(() => 2, []);\n  function run() { return helper(); }\n  return <button onClick={() => run() + other()} />;\n}',
    },
    {
      name: "does not treat a shadowed local useCallback as React.useCallback",
      code: "export function Page() {\n  const useCallback = (fn: () => number) => fn;\n  function helper() { return 1; }\n  const poll = useCallback(() => helper());\n  return <button onClick={poll} />;\n}",
    },
    {
      name: "does not treat an unimported bare useCallback as React.useCallback",
      code: "export function Page() {\n  function helper() { return 1; }\n  const poll = useCallback(() => helper(), []);\n  return <button onClick={poll} />;\n}",
    },
    {
      name: "does not treat useCallback imported from a non-react module as React.useCallback",
      code: 'import { useCallback } from "./hooks";\nexport function Page() {\n  function helper() { return 1; }\n  const poll = useCallback(() => helper(), []);\n  return <button onClick={poll} />;\n}',
    },
    {
      name: "does not treat a shadowed local React.useCallback as React.useCallback",
      code: "const React = { useCallback: (fn: () => number) => fn };\nexport function Page() {\n  function helper() { return 1; }\n  const poll = React.useCallback(() => helper());\n  return <button onClick={poll} />;\n}",
    },
  ],
  invalid: [
    {
      name: "reports and autofixes a self-closing JSX helper component above its sole caller",
      code: "function Helper() { return <div />; }\n\nexport function Page() { return <Helper />; }",
      output: "export function Page() { return <Helper />; }\n\nfunction Helper() { return <div />; }",
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports and autofixes a JSX helper component with children (opening and closing tags)",
      code: "function Helper({ children }: { children?: unknown }) { return <div>{children}</div>; }\nexport function Page() { return <Helper><span /></Helper>; }",
      output: "export function Page() { return <Helper><span /></Helper>; }\nfunction Helper({ children }: { children?: unknown }) { return <div>{children}</div>; }",
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports a const arrow JSX helper component above its sole caller",
      code: "const Helper = () => <div />;\nexport function Page() { return <Helper />; }",
      output: null,
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports and autofixes a generic JSX helper component",
      code: "function Helper<T>(_props: { value: T }) { return <div />; }\nexport function Page() { return <Helper<string> value=\"a\" />; }",
      output: "export function Page() { return <Helper<string> value=\"a\" />; }\nfunction Helper<T>(_props: { value: T }) { return <div />; }",
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "follows a local const alias rendered as a JSX component with children",
      code: "function Helper({ children }: { children?: unknown }) { return <div>{children}</div>; }\nexport function Page() { const Alias = Helper; return <Alias><span /></Alias>; }",
      output: "export function Page() { const Alias = Helper; return <Alias><span /></Alias>; }\nfunction Helper({ children }: { children?: unknown }) { return <div>{children}</div>; }",
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports a self-recursive JSX helper above its sole external caller",
      code: "function Tree({ depth }: { depth: number }) { return depth > 0 ? <Tree depth={depth - 1} /> : <span />; }\nexport function Page() { return <Tree depth={2} />; }",
      output: "export function Page() { return <Tree depth={2} />; }\nfunction Tree({ depth }: { depth: number }) { return depth > 0 ? <Tree depth={depth - 1} /> : <span />; }",
      errors: [helperAbove({ helper: "Tree", caller: "Page" })],
    },
    {
      name: "reports a nested JSX helper component inside a component body",
      code: "export function Page() {\n  function Badge() { return <span />; }\n  function Row() { return <Badge />; }\n  return <Row />;\n}",
      output: "export function Page() {\n  function Row() { return <Badge />; }\n  function Badge() { return <span />; }\n  return <Row />;\n}",
      errors: [helperAbove({ helper: "Badge", caller: "Row" })],
    },
    {
      name: "reports and autofixes a function helper above a memo-wrapped component caller",
      code: 'import { memo } from "react";\n\nfunction Helper() { return <div />; }\n\nconst Page = memo(function Page() { return <Helper />; });',
      output: 'import { memo } from "react";\n\nconst Page = memo(function Page() { return <Helper />; });\n\nfunction Helper() { return <div />; }',
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports a const arrow helper directly above a memo-wrapped component caller",
      code: 'import { memo } from "react";\nconst isRow = (line: string) => line.length > 0;\nconst Blocks = memo(function BlocksView({ line }: { line: string }) { return <span>{isRow(line)}</span>; });',
      output: null,
      errors: [helperAbove({ helper: "isRow", caller: "Blocks" })],
    },
    {
      name: "reports a const helper above a non-hoisted memo caller across an eager statement",
      code: 'import { memo } from "react";\nconst isRow = (line: string) => line.length > 0;\ninit();\nconst Blocks = memo(function Blocks({ line }: { line: string }) { return <span>{isRow(line)}</span>; });',
      output: null,
      errors: [helperAbove({ helper: "isRow", caller: "Blocks" })],
    },
    {
      name: "reports a const helper above a non-hoisted forwardRef caller across an eager statement",
      code: 'import { forwardRef } from "react";\nconst isRow = (line: string) => line.length > 0;\ninit();\nexport const Input = forwardRef<HTMLDivElement, { line: string }>(function Input({ line }, _ref) { return <span>{isRow(line)}</span>; });',
      output: null,
      errors: [helperAbove({ helper: "isRow", caller: "Input" })],
    },
    {
      name: "reports a const helper above a default-exported memo caller across an eager statement",
      code: 'import { memo } from "react";\nconst isRow = (line: string) => line.length > 0;\ninit();\nexport default memo(function Blocks({ line }: { line: string }) { return <span>{isRow(line)}</span>; });',
      output: null,
      errors: [helperAbove({ helper: "isRow", caller: "Blocks" })],
    },
    {
      name: "reports and autofixes a function helper above an exported forwardRef component caller",
      code: 'import { forwardRef } from "react";\nfunction Helper() { return <div />; }\nexport const Composer = forwardRef<HTMLDivElement, { label: string }>(function Composer(_props, _ref) { return <Helper />; });',
      output: 'import { forwardRef } from "react";\nexport const Composer = forwardRef<HTMLDivElement, { label: string }>(function Composer(_props, _ref) { return <Helper />; });\nfunction Helper() { return <div />; }',
      errors: [helperAbove({ helper: "Helper", caller: "Composer" })],
    },
    {
      name: "reports and autofixes a function helper above a nested memo(forwardRef(...)) caller",
      code: 'import { forwardRef, memo } from "react";\nfunction Helper() { return <div />; }\nexport const Composer = memo(forwardRef<HTMLDivElement, { label: string }>(function Composer(_props, _ref) { return <Helper />; }));',
      output: 'import { forwardRef, memo } from "react";\nexport const Composer = memo(forwardRef<HTMLDivElement, { label: string }>(function Composer(_props, _ref) { return <Helper />; }));\nfunction Helper() { return <div />; }',
      errors: [helperAbove({ helper: "Helper", caller: "Composer" })],
    },
    {
      name: "reports and autofixes a function helper above a React.memo caller (default import)",
      code: 'import React from "react";\nfunction Helper() { return <div />; }\nconst Page = React.memo(() => <Helper />);',
      output: 'import React from "react";\nconst Page = React.memo(() => <Helper />);\nfunction Helper() { return <div />; }',
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports and autofixes a function helper above a React.forwardRef caller (namespace import)",
      code: 'import * as React from "react";\nfunction Helper() { return <div />; }\nconst Input = React.forwardRef((_props, _ref) => <Helper />);',
      output: 'import * as React from "react";\nconst Input = React.forwardRef((_props, _ref) => <Helper />);\nfunction Helper() { return <div />; }',
      errors: [helperAbove({ helper: "Helper", caller: "Input" })],
    },
    {
      name: "reports and autofixes a function helper above an unshadowed global React.memo caller",
      code: "function Helper() { return <div />; }\nconst Page = React.memo(function Page() { return <Helper />; });",
      output: "const Page = React.memo(function Page() { return <Helper />; });\nfunction Helper() { return <div />; }",
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports and autofixes a function helper above a default-exported memo component",
      code: 'import { memo } from "react";\nfunction Helper() { return <div />; }\nexport default memo(function Page() { return <Helper />; });',
      output: 'import { memo } from "react";\nexport default memo(function Page() { return <Helper />; });\nfunction Helper() { return <div />; }',
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports and autofixes a function helper above an aliased memo import",
      code: 'import { memo as m } from "react";\nfunction Helper() { return <div />; }\nconst Page = m(function Page() { return <Helper />; });',
      output: 'import { memo as m } from "react";\nconst Page = m(function Page() { return <Helper />; });\nfunction Helper() { return <div />; }',
      errors: [helperAbove({ helper: "Helper", caller: "Page" })],
    },
    {
      name: "reports and autofixes a function helper above a useCallback caller in a component",
      code: 'import { useCallback } from "react";\nexport function Page() {\n  function helper() { return 1; }\n  const poll = useCallback(() => helper(), []);\n  return <button onClick={poll} />;\n}',
      output: 'import { useCallback } from "react";\nexport function Page() {\n  const poll = useCallback(() => helper(), []);\n  function helper() { return 1; }\n  return <button onClick={poll} />;\n}',
      errors: [helperAbove({ helper: "helper", caller: "poll" })],
    },
    {
      name: "reports a const helper above a useCallback caller across an eager hook call",
      code: 'import { useCallback, useState } from "react";\nexport function Page() {\n  const helper = () => 1;\n  const [count] = useState(0);\n  const poll = useCallback(() => helper() + count, [count]);\n  return <button onClick={poll} />;\n}',
      output: null,
      errors: [helperAbove({ helper: "helper", caller: "poll" })],
    },
    {
      name: "reports and autofixes a function helper above a useCallback caller in a custom hook",
      code: 'import { useCallback } from "react";\nexport function usePoller() {\n  function helper() { return 1; }\n  const poll = useCallback(() => helper(), []);\n  return poll;\n}',
      output: 'import { useCallback } from "react";\nexport function usePoller() {\n  const poll = useCallback(() => helper(), []);\n  function helper() { return 1; }\n  return poll;\n}',
      errors: [helperAbove({ helper: "helper", caller: "poll" })],
    },
    {
      name: "reports and autofixes a function helper above a React.useCallback caller (default import)",
      code: 'import React from "react";\nexport function Page() {\n  function helper() { return 1; }\n  const poll = React.useCallback(() => helper(), []);\n  return <button onClick={poll} />;\n}',
      output: 'import React from "react";\nexport function Page() {\n  const poll = React.useCallback(() => helper(), []);\n  function helper() { return 1; }\n  return <button onClick={poll} />;\n}',
      errors: [helperAbove({ helper: "helper", caller: "poll" })],
    },
    {
      name: "reports and autofixes a function helper above an unshadowed global React.useCallback caller",
      code: "export function Page() {\n  function helper() { return 1; }\n  const poll = React.useCallback(() => helper(), []);\n  return <button onClick={poll} />;\n}",
      output: "export function Page() {\n  const poll = React.useCallback(() => helper(), []);\n  function helper() { return 1; }\n  return <button onClick={poll} />;\n}",
      errors: [helperAbove({ helper: "helper", caller: "poll" })],
    },
    {
      name: "reports and autofixes a function helper above an aliased useCallback import",
      code: 'import { useCallback as cb } from "react";\nexport function Page() {\n  function helper() { return 1; }\n  const poll = cb(() => helper(), []);\n  return <button onClick={poll} />;\n}',
      output: 'import { useCallback as cb } from "react";\nexport function Page() {\n  const poll = cb(() => helper(), []);\n  function helper() { return 1; }\n  return <button onClick={poll} />;\n}',
      errors: [helperAbove({ helper: "helper", caller: "poll" })],
    },
  ],
});

it("method reordering changes observable prototype key order", () => {
  expect(new ErasedPrivate().run()).toBe(new ReorderedPrivate().run());
  expect(Object.getOwnPropertyNames(ErasedPrivate.prototype)).toEqual([
    "constructor",
    "load",
    "run",
  ]);
  expect(Object.getOwnPropertyNames(ReorderedPrivate.prototype)).toEqual([
    "constructor",
    "run",
    "load",
  ]);
});
