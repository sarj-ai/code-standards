import { join } from "node:path";

import { RuleTester } from "oxlint/plugins-dev";
import { describe, it } from "vitest";

import rule from "../../src/rules/no-quadratic-lookup-in-loop.js";

RuleTester.describe = describe;
RuleTester.it = it;
RuleTester.itOnly = it.only;

const INCLUDES_EXAMPLE =
  "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] { return items.filter((item) => allowed.includes(item)); }";

const UNTYPED_TESTER = new RuleTester({
  eslintCompat: true,
  languageOptions: { parserOptions: { lang: "ts" } },
});

UNTYPED_TESTER.run("no-quadratic-lookup-in-loop without types", rule, {
  valid: [
    { code: INCLUDES_EXAMPLE, settings: { sarj: { typeAware: false } } },
  ],
  invalid: [],
});

const TYPED_TESTER = new RuleTester({
  eslintCompat: true,
  cwd: join(import.meta.dirname, "..", "fixtures"),
  languageOptions: { parserOptions: { lang: "ts" } },
});

const TYPE_AWARE = { sarj: { typeAware: true } };
function typed(cases: RuleTester.TestCases): RuleTester.TestCases {
  return {
    // eslint-disable-next-line @sarj/no-runtime-typeof -- Oxlint's RuleTester takes a valid case as a bare code string or an untagged case object.
    valid: cases.valid.map((test) => ({ ...(typeof test === "string" ? { code: test } : test), settings: TYPE_AWARE })),
    invalid: cases.invalid.map((test) => ({ ...test, settings: TYPE_AWARE })),
  };
}

TYPED_TESTER.run("no-quadratic-lookup-in-loop", rule, typed({
  valid: [
    {
      name: "Set membership lookup in filter",
      code: "export function filterAllowed(items: readonly string[], allowed: readonly string[]): string[] { const set = new Set(allowed); return items.filter((item) => set.has(item)); }",
    },
    {
      name: "string.includes inside loop is NOT an array",
      code: "export function countMatches(lines: string[], needle: string): number { let n = 0; for (const line of lines) { if (line.includes(needle)) n += 1; } return n; }",
    },
    {
      name: "outer string.includes inside loop is NOT an array",
      code: "export function hasAll(html: string, routes: string[]): boolean { for (const route of routes) { if (!html.includes(route)) return false; } return true; }",
    },
    {
      name: "receiver bound inside loop iteration",
      code: "export function findAdmins(users: { roles: string[] }[]): boolean { for (const user of users) { if (user.roles.includes('admin')) return true; } return false; }",
    },
    {
      name: "tiny constant array literal receiver",
      code: "const ALLOWED = ['a', 'b', 'c'] as const; export function check(items: string[]): string[] { return items.filter((item) => ALLOWED.includes(item)); }",
    },
    {
      name: "spread of tiny constant arrays",
      code: "const A = ['a', 'b'] as const; const B = ['c', 'd'] as const; const ALL: readonly string[] = [...A, ...B]; export function check(items: string[]): string[] { return items.filter((item) => ALL.includes(item)); }",
    },
    {
      name: "reassigned cursor inside while loop",
      code: "interface Scope { variables: { name: string }[]; upper: Scope | null } export function walk(scope: Scope | null, target: string): boolean { let current = scope; while (current !== null) { if (current.variables.find((v) => v.name === target)) return true; current = current.upper; } return false; }",
    },
    {
      name: "tiny constant outer iterable",
      code: "export function check(allowed: string[]): boolean { for (const key of ['a', 'b']) { if (allowed.includes(key)) return true; } return false; }",
    },
    {
      name: "predicate find without key equality",
      code: "export function dispatch(events: string[], handlers: { matches(e: string): boolean }[]): void { for (const event of events) { handlers.find((handler) => handler.matches(event)); } }",
    },
    {
      name: "test file excluded",
      filename: "tests/filter.test.ts",
      code: INCLUDES_EXAMPLE,
    },
    {
      name: "generated file excluded",
      filename: "src/filter.generated.ts",
      code: INCLUDES_EXAMPLE,
    },
  ],
  invalid: [
    {
      name: "readonly array includes inside filter callback",
      code: INCLUDES_EXAMPLE,
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "member array includes inside for-of loop",
      code: "export function collect(items: { orgId: string }[], config: { organizationIds: string[] }): string[] { const out: string[] = []; for (const item of items) { if (config.organizationIds.includes(item.orgId)) out.push(item.orgId); } return out; }",
      errors: [{ messageId: "quadraticIncludes" }],
    },
    {
      name: "array find key lookup inside for-of loop",
      code: "export function reasons(uploaded: { id: string }[], held: { id: string; reason: string }[]): (string | undefined)[] { const out: (string | undefined)[] = []; for (const prior of uploaded) { const match = held.find((row) => row.id === prior.id); out.push(match?.reason); } return out; }",
      errors: [{ messageId: "quadraticFind" }],
    },
    {
      name: "array find inside map callback",
      code: "export function join(ids: string[], records: { id: string; name: string }[]): (string | undefined)[] { return ids.map((id) => records.find((record) => record.id === id)?.name); }",
      errors: [{ messageId: "quadraticFind" }],
    },
  ],
}));
