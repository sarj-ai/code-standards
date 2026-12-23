import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unsafe-omit.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed } from "./_tester.js";

const TESTER = ruleTester({ cwd: FIXTURES });

TESTER.run("no-unsafe-omit", rule, typed({
  valid: [
    {
      name: "accepts Omit with an existing key",
      code: "interface Params { cursor: string; limit: number; } export type First = Omit<Params, 'cursor'>;",
    },
    {
      name: "accepts Omit with a union of existing keys",
      code: "interface Params { cursor: string; limit: number; filter: string; } export type Base = Omit<Params, 'cursor' | 'limit'>;",
    },
    {
      name: "accepts Omit on a type with a string index signature",
      code: "export type Slim = Omit<Record<string, number>, 'anything'>;",
    },
    {
      name: "accepts Omit with a generic type parameter target",
      code: "export type WithoutId<T> = Omit<T, 'id'>;",
    },
    {
      name: "accepts Omit with a shadowed custom Omit helper",
      code: "type Omit<T, K extends keyof any> = T; interface A { id: string; } export type B = Omit<A, 'typo'>;",
    },
    {
      name: "accepts Exclude matching a string-literal union member",
      code: "type Status = 'open' | 'pending' | 'closed'; export type Active = Exclude<Status, 'closed'>;",
    },
    {
      name: "accepts Exclude matching a discriminated union variant",
      code: "type Result = { ok: true; value: number } | { ok: false; error: string }; export type Success = Exclude<Result, { ok: false }>;",
    },
    {
      name: "accepts defensive Exclude stripping null or undefined",
      code: "type Status = 'open' | 'closed'; export type Present = Exclude<Status, null | undefined>;",
    },
    {
      name: "accepts Exclude on open string type",
      code: "export type NonEmpty = Exclude<string, ''>;",
    },
    {
      name: "accepts Exclude over generic keyof index types",
      code: "export type WithoutPhase<D> = D extends unknown ? Exclude<keyof D, 'phase'> : never;",
    },
    {
      name: "accepts interface and class heritage that omits an existing key",
      code: "interface Params { cursor: string; limit: number; } export interface First extends Omit<Params, 'cursor'> {} export class Page implements Omit<Params, 'cursor'> { limit = 1; }",
    },
    {
      name: "accepts Exclude whose pattern depends on a type parameter",
      code: "type Tool = { slug: 'a'; x: number } | { slug: 'b'; y: string }; export type Rest<S extends Tool['slug']> = Exclude<Tool, { slug: S }>;",
    },
    {
      name: "accepts Exclude whose union depends on a mapped type parameter",
      code: "type Slug = 'a' | 'b'; export type Rest = { [S in Slug]: Exclude<{ slug: S } | { slug: 'c' }, { slug: 'a' }> };",
    },
    {
      name: "accepts Omit on a mapped type whose keys depend on a type parameter",
      code: "export type Rest<K extends string> = Omit<Record<K, number>, 'id'>;",
    },
    {
      name: "accepts Omit on an intersection with keys that depend on a type parameter",
      code: "export type Rest<K extends string> = Omit<{ name: string } & Record<K, number>, 'id'>;",
    },
    {
      name: "accepts Omit on an interface whose base type cannot be resolved",
      code: "import type { External } from 'missing-package'; interface Base extends External { size: number; } interface Props extends Base { color: string; } export type Rest = Omit<Props, 'className'>;",
    },
    {
      name: "abstains when type-aware services are disabled",
      code: "interface Params { cursor: string; } export type Bad = Omit<Params, 'curser'>;",
      settings: { sarj: { typeAware: false } },
    },
  ],
  invalid: [
    {
      name: "flags Omit with a misspelled key",
      code: "interface Params { cursor: string; limit: number; } export type First = Omit<Params, 'curser'>;",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags Omit when one key in a union does not exist",
      code: "interface Params { cursor: string; limit: number; } export type First = Omit<Params, 'cursor' | 'offset'>;",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags Omit with a nonexistent numeric literal key",
      code: "interface Pair { 0: string; 1: number; } export type Rest = Omit<Pair, 2>;",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags Omit on a union when key is not in keyof union",
      code: "type Shape = { kind: 'a'; x: number } | { kind: 'b'; y: string }; export type Broken = Omit<Shape, 'x'>;",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags Exclude with a typo string literal not in the union",
      code: "type Status = 'open' | 'pending' | 'closed'; export type Active = Exclude<Status, 'closd'>;",
      errors: [{ messageId: "deadExcludeMember" }],
    },
    {
      name: "flags Exclude with one dead literal in a union exclusion",
      code: "type Status = 'open' | 'pending' | 'closed'; export type Active = Exclude<Status, 'closed' | 'archived'>;",
      errors: [{ messageId: "deadExcludeMember" }],
    },
    {
      name: "flags Exclude with a non-matching discriminated union pattern",
      code: "type Event = { kind: 'created' } | { kind: 'deleted' }; export type Remaining = Exclude<Event, { kind: 'renamed' }>;",
      errors: [{ messageId: "deadExcludeMember" }],
    },
    {
      name: "flags Omit with a misspelled key on a generic interface",
      code: "interface Page<T> { items: T[]; cursor: string; } export type First<T> = Omit<Page<T>, 'curser'>;",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags a misspelled key beside a generic key on a concrete mapped type",
      code: "interface Params { cursor: string; limit: number; } export type Rest<K extends 'limit'> = Omit<Partial<Params>, 'curser' | K>;",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags an interface that extends Omit with a misspelled key",
      code: "interface Params { cursor: string; limit: number; } export interface First extends Omit<Params, 'curser'> { page: number; }",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags Omit with a misspelled key on an interface with a resolved base",
      code: "interface Base { cursor: string; } interface Params extends Base { limit: number; } export type First = Omit<Params, 'curser'>;",
      errors: [{ messageId: "unknownOmitKey" }],
    },
    {
      name: "flags a class that implements Omit with a misspelled key",
      code: "interface Params { cursor: string; limit: number; } export class First implements Omit<Params, 'curser'> { cursor = ''; limit = 1; }",
      errors: [{ messageId: "unknownOmitKey" }],
    },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unsafe-omit"])).resolves.toBeGreaterThan(0);
});
