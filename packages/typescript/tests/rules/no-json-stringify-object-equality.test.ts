import rule from "../../src/rules/no-json-stringify-object-equality.js";
import { FIXTURES, RuleTester, ruleTester, typed, untyped, withDefaults } from "./_tester.js";

const DOMAIN_COMPARATOR_EXAMPLE =
  "type RecordState = { id: string; state: string };\nfunction sameRecord(actual: RecordState, expected: RecordState): boolean { return actual.id === expected.id && actual.state === expected.state; }\nconst same = sameRecord({ id: '1', state: 'ready' }, { state: 'ready', id: '1' });";
const SERIALIZED_EQUALITY =
  "const same = JSON.stringify({ id: '1', state: 'ready' }) === JSON.stringify({ state: 'ready', id: '1' });";
const DOMAIN_COMPARATOR =
  "function sameShape(a: { id: string; state: string; toJSON: string }, b: { id: string; state: string; toJSON: string }): boolean { return a.id === b.id && a.state === b.state && a.toJSON === b.toJSON; }\nexport function choices(): boolean[] { return [sameShape({ id: '1', state: 'ready', toJSON: 'data' }, { id: '1', state: 'ready', toJSON: 'data' }), JSON.stringify({ id: '1', state: 'ready', toJSON: 'data' }) === JSON.stringify({ id: '2', state: 'ready', toJSON: 'data' })]; }";
const DOMAIN_COMPARATOR_FIXED =
  "function sameShape(a: { id: string; state: string; toJSON: string }, b: { id: string; state: string; toJSON: string }): boolean { return a.id === b.id && a.state === b.state && a.toJSON === b.toJSON; }\nexport function choices(): boolean[] { return [sameShape({ id: '1', state: 'ready', toJSON: 'data' }, { id: '1', state: 'ready', toJSON: 'data' }), sameShape({ id: '1', state: 'ready', toJSON: 'data' }, { id: '2', state: 'ready', toJSON: 'data' })]; }";

const RULE_TESTER = ruleTester({ cwd: FIXTURES });
const UNTYPED_TESTER = new RuleTester({ eslintCompat: true, languageOptions: { parserOptions: { lang: "ts" } } });
const PRODUCTION = "json-object-equality.ts";

UNTYPED_TESTER.run(
  "no-json-stringify-object-equality without type services",
  rule,
  untyped({
    valid: [
      {
        name: "excludes syntactically primitive array values",
        code: 'const same = JSON.stringify([1 as number, -2, `value ${1}`]) === JSON.stringify([1, -2, "value 1"]);',
      },
      {
        name: "preserves abstention for untyped array spreads",
        code: "const numericValues = [1, 2]; const otherValues = [1, 2]; const same = JSON.stringify([...numericValues]) === JSON.stringify([...otherValues]);",
      },
      {
        name: "preserves abstention for nested untyped array spreads",
        code: "const same = JSON.stringify([[...numericValues]]) === JSON.stringify([[...otherValues]]);",
      },
    ],
    invalid: [
      {
        name: "reuses an existing comparator for the exact closed string record domain",
        filename: "src/domain.ts",
        code: DOMAIN_COMPARATOR,
        output:
          DOMAIN_COMPARATOR_FIXED,
        errors: [{ messageId: "serializedObjectEquality" }],
      },
      {
        name: "retains inherited toJSON ambiguity without an authored own data field",
        filename: "src/domain.ts",
        code: DOMAIN_COMPARATOR
          .replaceAll("; toJSON: string", "")
          .replaceAll(" && a.toJSON === b.toJSON", "")
          .replaceAll(", toJSON: 'data'", ""),
        output: null,
        errors: [{ messageId: "serializedObjectEquality" }],
      },
      {
        name: "preserves detection for opaque array elements",
        code: "const same = JSON.stringify([left]) === JSON.stringify([right]);",
        errors: [{ messageId: "serializedObjectEquality" }],
      },
      {
        name: "retains direct object evidence beside an untyped spread",
        code: "const same = JSON.stringify([{a: 1}, ...values]) === JSON.stringify([{a: 2}, ...values]);",
        errors: [{ messageId: "serializedObjectEquality" }],
      },
    ],
  }),
);

RULE_TESTER.run("no-json-stringify-object-equality", rule, typed(withDefaults({ filename: PRODUCTION }, {
  valid: [
    {
      name: "excludes typed primitive array spreads",
      code: "declare const left: number[]; declare const right: number[]; const same = JSON.stringify([...left]) === JSON.stringify([...right]);",
    },
    {
      name: "excludes typed primitive array expressions",
      code: "declare const value: number; const same = JSON.stringify([value]) === JSON.stringify([value]);",
    },
    {
      name: "excludes wrapped primitive array elements",
      code: "const same = JSON.stringify([1 as number, -2, `value ${1}`]) === JSON.stringify([1, -2, 'value 1']);",
    },
    {
      name: "excludes nested primitive arrays",
      code: "const same = JSON.stringify([[1, 2]]) === JSON.stringify([[1, 2]]);",
    },
    {
      name: "does not infer a serializer destructured from an unknown object",
      code: "const { stringify } = serializer; const same = stringify({a: 1}) === stringify({a: 1});",
    },
    {
      name: "does not infer a serializer destructured from shadowed JSON",
      code: "function compare(JSON: Serializer) { const { stringify } = JSON; return stringify({a: 1}) === stringify({a: 1}); }",
    },
    {
      name: "does not follow a shadowed alias parameter",
      code: "const { stringify } = JSON; function compare(stringify: Serializer) { return stringify({a: 1}) === stringify({a: 1}); }",
    },
    {
      name: "does not follow mutable destructured bindings",
      code: "let { stringify } = JSON; const same = stringify({a: 1}) === stringify({a: 1});",
    },
    {
      name: "does not follow a destructured alias with later writes",
      code: "const { stringify } = JSON; stringify = canonical; const same = stringify({a: 1}) === stringify({a: 1});",
    },
    {
      name: "does not follow defaulted destructuring",
      code: "const { stringify = canonical } = JSON; const same = stringify({a: 1}) === stringify({a: 1});",
    },
    {
      name: "does not infer transitive serializer aliases",
      code: "const { stringify } = JSON; const serialize = stringify; const same = serialize({a: 1}) === serialize({a: 1});",
    },
    {
      name: "preserves primitive array exclusion through a native alias",
      code: "declare const left: string[]; declare const right: readonly string[]; const { stringify: serialize } = JSON; const same = serialize(left) === serialize(right);",
    },
    {
      name: "preserves one-sided alias serialization",
      code: "const { stringify } = JSON; const same = stringify({a: 1}) === stored;",
    },

    {
      name: "accepts the documented domain comparator",
      code: DOMAIN_COMPARATOR_EXAMPLE,
    },
    {
      name: "allows serialization for persistence",
      code: "const stored = JSON.stringify(value);",
    },
    {
      name: "allows comparison with a persisted fingerprint",
      code: "declare const config: { id: string }; declare const previous: { fingerprint: string }; const fingerprint = JSON.stringify(config); const retry = previous.fingerprint === fingerprint;",
    },
    {
      name: "excludes captured primitive arrays",
      code: "declare const left: readonly string[]; declare const right: readonly string[]; const serialized = JSON.stringify(left); const same = serialized === JSON.stringify(right);",
    },
    {
      name: "excludes two captured primitive arrays",
      code: "declare const left: readonly string[]; declare const right: readonly string[]; const before = JSON.stringify(left); const after = JSON.stringify(right); const same = before === after;",
    },
    {
      name: "ignores a captured serialization compared with itself",
      code: "const snapshot = JSON.stringify({ id: '1' }); const same = snapshot === snapshot;",
    },
    {
      name: "does not follow a mutable serialized value",
      code: "let serialized = JSON.stringify({ id: '1' }); serialized = stored; const same = serialized === JSON.stringify({ id: '2' });",
    },
    {
      name: "does not follow an initializer using shadowed JSON",
      code: "const { stringify } = JSON; function compare(JSON: Serializer) { const serialized = JSON.stringify({ id: '1' }); return serialized === stringify({ id: '2' }); }",
    },
    {
      name: "allows one-sided text comparison",
      code: "const same = JSON.stringify(value) === stored;",
    },
    {
      name: "allows primitive string arrays",
      code: "declare const left: string[]; declare const right: readonly string[]; const same = JSON.stringify(left) === JSON.stringify(right);",
    },
    {
      name: "allows primitive tuples",
      code: "declare const left: readonly [string, number]; declare const right: [string, number]; const same = JSON.stringify(left) === JSON.stringify(right);",
    },
    {
      name: "allows a shadowed JSON object",
      code: "function compare(JSON: Serializer, left: object, right: object) { return JSON.stringify(left) === JSON.stringify(right); }",
    },
    {
      name: "allows a shadowed computed JSON object",
      code: "function compare(JSON: Serializer, left: object, right: object) { return JSON['stringify'](left) === JSON['stringify'](right); }",
    },
    {
      name: "allows a structural helper",
      code: "const same = sameJson(left, right);",
    },
    {
      name: "ignores tests",
      filename: "compare.test.ts",
      code: "expect(JSON.stringify(actual)).toBe(JSON.stringify(expected));",
    },
    {
      name: "ignores generated files",
      filename: "generated/compare.ts",
      code: "const same = JSON.stringify({a: 1}) === JSON.stringify({a: 1});",
    },
  ],
  invalid: [
    {
      name: "reports typed object array spreads",
      code: "declare const left: {a: number}[]; declare const right: {a: number}[]; const same = JSON.stringify([...left]) === JSON.stringify([...right]);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports regular-expression objects inside literal arrays",
      code: "const same = JSON.stringify([/left/]) === JSON.stringify([/right/]);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports objects inside nested literal arrays",
      code: "const same = JSON.stringify([[{ a: 1 }]]) === JSON.stringify([[{ a: 1 }]]);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports stable const destructured native stringify",
      code: "const { stringify } = JSON; const same = stringify({a: 1}) === stringify({a: 1});",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports a renamed native stringify binding",
      code: "const { stringify: serialize } = JSON; const same = serialize({a: 1}) !== serialize({a: 1});",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports a statically computed native destructuring key",
      code: "const { ['stringify']: serialize } = JSON; const same = serialize({a: 1}) === serialize({a: 1});",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports a native alias compared with a direct call",
      code: "const { stringify } = JSON; const same = stringify({a: 1}) === JSON.stringify({a: 1});",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports object variables through a native serializer alias",
      code: "declare const left: {id: string}; declare const right: {id: string}; const { stringify } = JSON; const same = stringify(left) === stringify(right);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports aliases scoped inside a production function",
      code: "function compare() { const { stringify } = JSON; return stringify({a: 1}) === stringify({a: 1}); }",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "preserves native alias provenance through erased wrappers",
      code: "const { stringify } = (JSON satisfies JSON); const same = (stringify as typeof JSON.stringify)({a: 1}) === stringify({a: 1});",
      errors: [{ messageId: "serializedObjectEquality" }],
    },

    {
      name: "reports a stable serialized configuration captured by a callback",
      code: "declare const entries: { config: { id: string } }[]; const first = JSON.stringify(entries[0]?.config); const mismatch = entries.some(({ config }) => JSON.stringify(config) !== first);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports a captured object serialization on the left",
      code: "const serialized = JSON.stringify({ id: '1' }); const same = serialized === JSON.stringify({ id: '2' });",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports two captured object serializations across a callback",
      code: "declare const session: { id: string }; const before = JSON.stringify(session); function sameSession(current: { id: string }) { const after = JSON.stringify(current); return before === after; }",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports the documented object comparison",
      code: SERIALIZED_EQUALITY,
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports reordered object properties",
      code: "const same = JSON.stringify({ event_type: 'a', event_payload: {} }) === JSON.stringify({ event_payload: {}, event_type: 'a' });",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports object variables",
      code: "declare const actual: { id: string }; declare const expected: { id: string }; const same = JSON.stringify(actual) !== JSON.stringify(expected);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports arrays containing objects",
      code: "declare const actual: Array<{ id: string }>; declare const expected: Array<{ id: string }>; const same = JSON.stringify(actual) === JSON.stringify(expected);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports unknown values",
      code: "declare const actual: unknown; declare const expected: unknown; const same = JSON.stringify(actual) == JSON.stringify(expected);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports undefined-collapsing object comparison",
      code: "const same = JSON.stringify({ value: undefined }) === JSON.stringify({});",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports values of a recursive JSON type (port-only: the original overflows the stack on it)",
      code: "type Json = null | boolean | number | string | Json[] | { [key: string]: Json }; declare const a: Json; declare const b: Json; const same = JSON.stringify(a) === JSON.stringify(b);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
    {
      name: "reports computed native stringify access",
      code: "declare const actual: { id: string }; declare const expected: { id: string }; const same = JSON['stringify'](actual) === JSON['stringify'](expected);",
      errors: [{ messageId: "serializedObjectEquality" }],
    },
  ],
})));

RULE_TESTER.run("no-json-stringify-object-equality", rule, typed({
  valid: [
    {
      name: "preserves primitive literal array exclusion through a native alias",
      code: "const { stringify } = JSON; const same = stringify(['a', 1]) === stringify(['a', 1]);",
    },
    {
      name: "allows literal primitive arrays without type services",
      code: "const same = JSON.stringify(['a', 1]) === JSON.stringify(['a', 1]);",
    },
  ],
  invalid: [],
}));
