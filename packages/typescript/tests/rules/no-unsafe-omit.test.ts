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
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unsafe-omit"])).resolves.toBeGreaterThan(0);
});
