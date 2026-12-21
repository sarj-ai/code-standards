import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { RuleTester } from "oxlint/plugins-dev";
import { afterAll, describe, it } from "vitest";

import rule from "../../src/rules/no-logical-or-fallback.js";

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.itOnly = it.only;

const TESTER = new RuleTester({
  eslintCompat: true,
  cwd: join(import.meta.dirname, "..", "fixtures"),
  languageOptions: { parserOptions: { lang: "ts" } },
});
const ERROR = { messageId: "logicalOrFallback" } as const;

function typed<Case extends object>(cases: readonly Case[]): Case[] {
  return cases.map((testCase) => ({ settings: { sarj: { typeAware: true } }, ...testCase }));
}

TESTER.run("no-logical-or-fallback", rule, {
  valid: typed([
    { name: "explicit empty-string fallback", code: 'export function title(value: string) { const trimmed = value.trim(); return trimmed === "" ? "Untitled" : trimmed; }' },
    { name: "boolean aggregation", code: 'export function allowed(isAdmin: boolean, isOwner: boolean) { return isAdmin || isOwner; }' },
    { name: "nullish fallback", code: 'declare const title: string | undefined; const result = title ?? "Untitled";' },
    { name: "nullable string remains owned upstream", code: 'declare const title: string | undefined; const result = title || "Untitled";' },
    { name: "nullable number remains owned upstream", code: 'declare const value: number | null; const result = value || 10;' },
    { name: "nullable assignment remains owned upstream", code: 'declare let value: string | undefined; value ||= "default";' },
    { name: "nullish assignment", code: 'declare let value: string | undefined; value ??= "default";' },
    { name: "boolean aggregation assignment", code: 'declare let allowed: boolean; declare const owner: boolean; allowed ||= owner;' },
    { name: "unknown assignment stays excluded", code: 'declare let value: unknown; value ||= "default";' },
    { name: "always falsy assignment stays with native owner", code: 'declare let value: 0; value ||= 0;' },
    { name: "if condition", code: 'declare const a: string, b: string; if (a || b) consume();' },
    { name: "while condition", code: 'declare const a: string, b: string; while (a || b) consume();' },
    { name: "for condition", code: 'declare const a: string, b: string; for (; a || b;) consume();' },
    { name: "ternary condition", code: 'declare const a: string, b: string; const result = a || b ? 1 : 2;' },
    { name: "logical negation", code: 'declare const a: string, b: string; const result = !(a || b);' },
    { name: "Boolean coercion", code: 'declare const a: string, b: string; const result = Boolean(a || b);' },
    { name: "Boolean callee as assertion", code: 'declare const value: string; const result = (Boolean as BooleanConstructor)(value || "default");' },
    { name: "Boolean callee satisfies", code: 'declare const value: string; const result = (Boolean satisfies BooleanConstructor)(value || "default");' },
    { name: "Boolean callee non-null assertion", code: 'declare const value: string; const result = Boolean!(value || "default");' },
    { name: "globalThis Boolean coercion", code: 'declare const value: string; const result = globalThis.Boolean(value || "default");' },
    { name: "window Boolean coercion", code: 'declare const value: string; const result = window.Boolean(value || "default");' },
    { name: "self Boolean coercion", code: 'declare const value: string; const result = self.Boolean(value || "default");' },
    { name: "quoted global Boolean coercion", code: 'declare const value: string; const result = globalThis["Boolean"](value || "default");' },
    { name: "angle assertion in a condition", code: 'declare const value: string; if (<string>(value || "default")) consume();' },
    { name: "branded booleans remain boolean aggregation", code: 'type Flag = boolean & { readonly tag: unique symbol }; declare const value: Flag, other: boolean; const result = value || other;' },
    { name: "branded truthy literal stays with native owner", code: 'type Name = "ready" & { readonly tag: unique symbol }; declare const value: Name; const result = value || "default";' },
    { name: "branded falsy literal stays with native owner", code: 'type Count = 0 & { readonly tag: unique symbol }; declare const value: Count; const result = value || 10;' },
    { name: "unresolved generic intersection remains excluded", code: 'function fallback<T>(value: T & string) { return value || "default"; }' },
    { name: "left-hand and guard", code: 'declare const a: string, b: string; const result = (a || b) && render();' },
    { name: "unknown value", code: 'declare const value: unknown; const result = value || "default";' },
    { name: "any value", code: 'declare const value: any; const result = value || "default";' },
    { name: "generic value", code: 'function fallback<T>(value: T) { return value || "default"; }' },
    { name: "object-only input stays with unnecessary-condition", code: 'declare const value: { id: string }; const result = value || { id: "default" };' },
    { name: "always truthy stays with unnecessary-condition", code: 'declare const value: "ready" | "done"; const result = value || "default";' },
    { name: "always truthy with a boolean literal stays with unnecessary-condition", code: 'declare const value: "ready" | true; const result = value || "default";' },
    { name: "always falsy with a boolean literal stays with unnecessary-condition", code: 'declare const value: "" | false; const result = value || "default";' },
    { name: "always falsy stays with unnecessary-condition", code: 'declare const value: "" | 0; const result = value || "default";' },
    { name: "comments and strings are not expressions", code: '// title || "default"\nconst source = "value || fallback";' },
    { name: "generated code is excluded", code: '// @generated\ndeclare const value: string; const result = value || "default";' },

    { name: "untyped: non-nullable string fallback is not reported without type information", code: 'function count(value: number) { return value || 10; }', settings: { sarj: { typeAware: false } } },
  ]),
  invalid: typed([
    { name: "trimmed title fallback", code: 'export function title(value: string) { return value.trim() || "Untitled"; }', output: null, errors: [ERROR] },
    { name: "zero fallback", code: 'function count(value: number) { return value || 10; }', output: null, errors: [ERROR] },
    { name: "empty-string assignment", code: 'declare let value: string; value ||= "default";', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "number assignment", code: 'function schedule(frame: number, allocate: () => number) { frame ||= allocate(); return frame; }', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "member assignment", code: 'function schedule(state: { frame: number }, allocate: () => number) { state.frame ||= allocate(); }', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "assignment in a condition still changes the value", code: 'function check(value: string) { if (value ||= "default") consume(value); }', output: null, errors: [{ messageId: "logicalOrAssignmentFallback" }] },
    { name: "bigint zero fallback", code: 'function count(value: bigint) { return value || 10n; }', output: null, errors: [ERROR] },
    { name: "mixed primitive union", code: 'function fallback(value: string | number) { return value || "default"; }', output: null, errors: [ERROR] },
    { name: "literal union can contain an empty value", code: 'function fallback(value: "" | "ready") { return value || "default"; }', output: null, errors: [ERROR] },
    { name: "fallback under right-hand and", code: 'function title(ready: boolean, value: string) { return ready && (value || "default"); }', output: null, errors: [ERROR] },
    { name: "shadowed Boolean may consume the value", code: 'function title(Boolean: (value: string) => string, value: string) { return Boolean(value || "default"); }', output: null, errors: [ERROR] },
    { name: "wrapped shadowed Boolean may consume the value", code: 'function title(Boolean: (value: string) => string, value: string) { return (Boolean as (value: string) => string)(value || "default"); }', output: null, errors: [ERROR] },
    { name: "shadowed window may consume the value", code: 'function title(window: { Boolean(value: string): string }, value: string) { return window.Boolean(value || "default"); }', output: null, errors: [ERROR] },
    { name: "unrelated member named Boolean may consume the value", code: 'function title(api: { Boolean(value: string): string }, value: string) { return api.Boolean(value || "default"); }', output: null, errors: [ERROR] },
    { name: "branded string fallback", code: 'type Name = string & { readonly tag: unique symbol }; declare const value: Name; const result = value || "default";', output: null, errors: [ERROR] },
    { name: "branded number fallback", code: 'type Count = number & { readonly tag: unique symbol }; declare const value: Count; const result = value || 10;', output: null, errors: [ERROR] },
    { name: "branded bigint fallback", code: 'type Count = bigint & { readonly tag: unique symbol }; declare const value: Count; const result = value || 10n;', output: null, errors: [ERROR] },
    { name: "mixed branded primitive fallback", code: 'type Name = string & { readonly tag: unique symbol }; declare const value: Name | number; const result = value || "default";', output: null, errors: [ERROR] },
    { name: "nonboolean call argument in a condition", code: 'function check(value: string) { if (consume(value || "default")) work(); }', output: null, errors: [ERROR] },
  ]),
});

const solution = mkdtempSync(join(tmpdir(), "logical-or-solution-"));
afterAll(() => rmSync(solution, { recursive: true, force: true }));
writeFileSync(join(solution, "tsconfig.json"), JSON.stringify({
  files: [],
  references: [{ path: "./tsconfig.loose.json" }, { path: "./tsconfig.strict.json" }],
}));
const FALLBACK = 'export function label(header: string) { return header.replace(/^===\\s*/, "") || "Text"; }';
for (const [name, strictNullChecks] of [["loose", false], ["strict", true]] as const) {
  writeFileSync(join(solution, `tsconfig.${name}.json`), JSON.stringify({
    compilerOptions: { composite: true, strictNullChecks, types: [] },
    files: [`${name}.ts`],
  }));
  writeFileSync(join(solution, `${name}.ts`), FALLBACK);
}

TESTER.run("no-logical-or-fallback in referenced projects", rule, {
  valid: typed([
    { name: "loose referenced project", filename: join(solution, "loose.ts"), code: FALLBACK },
    { name: "file outside referenced projects", filename: join(solution, "outside.ts"), code: FALLBACK },
    {
      name: "nullable value in strict referenced project",
      filename: join(solution, "strict.ts"),
      code: 'declare const title: string | undefined; const result = title || "Untitled";',
    },
  ]),
  invalid: typed([
    { name: "strict referenced project", filename: join(solution, "strict.ts"), code: FALLBACK, errors: [ERROR] },
  ]),
});
