import rule from "../../src/rules/no-type-stated-twice.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

const TYPE_ARGUMENT = [{ messageId: "typeArgument" }];
const CONST_ASSERTION = [{ messageId: "constAssertion" }];
const ALTERNATIVE = " If you want the literal types, remove the annotation instead and write `as const satisfies` with that type.";
const NO_ALTERNATIVE = { messageId: "constAssertion", data: { alternative: "" } };

RULE_TESTER.run("no-type-stated-twice", rule, {
  valid: [
    { name: "the annotation alone", code: 'const CLOSED: ReadonlySet<Status> = new Set(["paid"]);' },
    { name: "the type argument alone", code: 'const closed = new Set<Status>(["paid"]);' },
    { name: "a type argument that checks the members against a narrower type", code: 'const KEYS: ReadonlySet<string> = new Set<Status>(["paid"]);' },
    { name: "objects, which the type argument checks for unknown properties", code: 'const ROWS: ReadonlySet<Row> = new Set<Row>([{ id: "a" }]);' },
    { name: "tuples, which inference may widen", code: 'const PAIRS: ReadonlySet<Pair> = new Set<Pair>([["a", 1]]);' },
    { name: "values from another expression", code: "const KEYS: ReadonlySet<Status> = new Set<Status>(list.filter(isClosed));" },
    { name: "a hole", code: "const KEYS: ReadonlySet<Status> = new Set<Status>([, 'paid']);" },
    { name: "a Map with different value types", code: 'const SIZES: ReadonlyMap<string, number | string> = new Map<string, number | string>([["a", 1], ["b", "x"]]);' },
    { name: "the class itself, which consistent-generic-constructors handles", code: 'const closed: Set<Status> = new Set<Status>(["paid"]);' },
    { name: "another class named Set", code: 'import { Set } from "./set.js"; const CLOSED: ReadonlySet<Status> = new Set<Status>(["paid"]);' },
    { name: "another constructor", code: 'const CLOSED: ReadonlySet<Status> = new OrderedSet<Status>(["paid"]); const A: ReadonlySet<Status> = new Set(); use(new Set<Status>());' },
    { name: "a constructor behind a member", code: 'const CLOSED: ReadonlySet<Status> = new globalThis.Set<Status>(["paid"]);' },
    { name: "an alias of the annotation", code: 'const CLOSED: Closed = new Set<Status>(["paid"]);' },
    { name: "an annotation that is a union", code: 'const CLOSED: ReadonlySet<Status> | null = new Set<Status>(["paid"]);' },
    { name: "as const without an annotation", code: 'const TABS = ["orders"] as const; class Page { tabs = ["orders"] as const; } function open(tabs = ["orders"] as const) {}' },
    { name: "as const with satisfies", code: 'const TABS = ["orders"] as const satisfies readonly Tab[];' },
    { name: "as const with satisfies and an annotation", code: 'const TABS: readonly Tab[] = ["orders"] as const satisfies readonly Tab[];' },
    { name: "a single value, which no-unnecessary-type-assertion handles", code: 'const TAB: Tab = "orders" as const;' },
    { name: "another assertion", code: 'const TABS: readonly Tab[] = ["orders"] as Tab[]; const LABEL = "as const";' },
    { name: "a member without an annotated declaration", code: 'const ROW = { tab: "orders" as const }; function row(): Row { return { tab: "orders" as const }; }' },
    { name: "a member behind a call or a choice", code: 'const ROW: Row = create({ tab: "orders" as const }); const NEXT: Row = { tab: isOpen ? "orders" as const : "team" };' },
    { name: "a computed key", code: 'const ROW: Row = { ["orders" as const]: 1 }; class Page { ["tab" as const]: string = "a"; }' },
    { name: "a member that is an array", code: 'const ROW: Row = { tabs: ["orders"] as const };' },
    { name: "destructured names, which read the tuple", code: 'const [city, zip]: readonly string[] = ["a", "b"] as const; function open([tab]: readonly Tab[] = ["team"] as const, { id }: Row = { id: "a" } as const) {}' },
    { name: "declarations without a value", code: 'let tabs: readonly Tab[]; class Page { tabs: readonly Tab[]; } const A = ["a"] as const;' },
    { name: "a destructuring default", code: 'const { tabs = ["orders"] as const } = props; [page.tabs = ["a"] as const] = [];' },
    { name: "a test", filename: "src/tabs.test.ts", code: 'const TABS: readonly Tab[] = ["orders"] as const;' },
    { name: "generated code", code: '// @generated\nconst TABS: readonly Tab[] = ["orders"] as const;' },
  ],
  invalid: [
    {
      name: "a Set of literals",
      code: 'export const CLOSED: ReadonlySet<Status> = new Set<Status>(["paid", "cancelled"]);',
      output: 'export const CLOSED: ReadonlySet<Status> = new Set(["paid", "cancelled"]);',
      errors: [{ messageId: "typeArgument", data: { type: "<Status>" } }],
    },
    { name: "an empty Set", code: "const seen: ReadonlySet<string> = new Set<string>();", output: "const seen: ReadonlySet<string> = new Set();", errors: TYPE_ARGUMENT },
    {
      name: "a Set in a class field",
      code: 'class Page { readonly #tabs: ReadonlySet<Tab> = new Set<Tab>(["orders"]); }',
      output: 'class Page { readonly #tabs: ReadonlySet<Tab> = new Set(["orders"]); }',
      errors: TYPE_ARGUMENT,
    },
    {
      name: "a Set as a default value",
      code: 'function open(tabs: ReadonlySet<Tab> = new Set<Tab>(["orders"])) {}',
      output: 'function open(tabs: ReadonlySet<Tab> = new Set(["orders"])) {}',
      errors: TYPE_ARGUMENT,
    },
    {
      name: "an array of literals",
      code: 'const TABS: readonly Tab[] = ["orders", "team"] as const;',
      output: 'const TABS: readonly Tab[] = ["orders", "team"];',
      errors: CONST_ASSERTION,
    },
    {
      name: "several declarations",
      code: "const IDS: readonly string[] = [] as const,\n  MORE: readonly number[] = [1]  as  const;",
      output: "const IDS: readonly string[] = [],\n  MORE: readonly number[] = [1];",
      errors: [...CONST_ASSERTION, ...CONST_ASSERTION],
    },
    {
      name: "class fields and default values",
      code: 'class Page { tabs: readonly Tab[] = ["orders"] as const; open(tabs: readonly Tab[] = ["team"] as const) {} }',
      output: 'class Page { tabs: readonly Tab[] = ["orders"]; open(tabs: readonly Tab[] = ["team"]) {} }',
      errors: [...CONST_ASSERTION, ...CONST_ASSERTION],
    },
    {
      name: "an object",
      code: 'const ROW: Row = { id: "a", tags: ["new"] } as const;',
      output: 'const ROW: Row = { id: "a", tags: ["new"] };',
      errors: [{ messageId: "constAssertion", data: { alternative: ALTERNATIVE } }],
    },
    {
      name: "an array of objects",
      code: 'const ROWS: readonly Row[] = [{ id: "a", icon: House }] as const;',
      output: 'const ROWS: readonly Row[] = [{ id: "a", icon: House }];',
      errors: CONST_ASSERTION,
    },
    {
      name: "a field, a default value and a let, where satisfies would narrow what others may write",
      code: 'class Page { row: Row = { id: "a" } as const } function open(row: Row = { id: "a" } as const) {} let row: Row = { id: "a" } as const;',
      output: 'class Page { row: Row = { id: "a" } } function open(row: Row = { id: "a" }) {} let row: Row = { id: "a" };',
      errors: [NO_ALTERNATIVE, NO_ALTERNATIVE, NO_ALTERNATIVE],
    },
    {
      name: "literal members",
      code: 'const TURN: Turn = { role: "user" as const, parts: [{ kind: "text" as const }, "end" as const] };',
      output: 'const TURN: Turn = { role: "user", parts: [{ kind: "text" }, "end"] };',
      errors: [NO_ALTERNATIVE, NO_ALTERNATIVE, NO_ALTERNATIVE],
    },
    {
      name: "a literal member in a mutable array",
      code: 'const turns: Turn[] = [...history, { role: "user" as const }];',
      output: 'const turns: Turn[] = [...history, { role: "user" }];',
      errors: [NO_ALTERNATIVE],
    },
    {
      name: "a spread, which may need the assertion",
      code: 'const TABS: readonly Tab[] = [...FIRST, "team"] as const; const ROW: Row = { ...BASE, id: "a" } as const;',
      output: null,
      errors: [...CONST_ASSERTION, ...CONST_ASSERTION],
    },
    { name: "an annotation that may require a length", code: 'const PAIR: Pair = ["a", "b"] as const;', output: null, errors: CONST_ASSERTION },
    {
      name: "mutable arrays, which as const does not protect",
      code: 'const IDS: string[] = [] as const; class Page { pair: [string, number] = ["a", 1] as const; }',
      output: null,
      errors: [{ messageId: "mutableArray", data: { alternative: ALTERNATIVE } }, { messageId: "mutableArray", data: { alternative: "" } }],
    },
    { name: "a template literal under a string pattern", code: 'const KEY: Key = { name: `${upper}` } as const;', output: null, errors: CONST_ASSERTION },
    { name: "a next line that would continue the value", code: 'const TABS: readonly Tab[] = ["orders"] as const\n;[1].map(use)\nconst MORE: readonly Tab[] = ["team"] as const\n[1].map(use)', output: 'const TABS: readonly Tab[] = ["orders"]\n;[1].map(use)\nconst MORE: readonly Tab[] = ["team"] as const\n[1].map(use)', errors: [...CONST_ASSERTION, ...CONST_ASSERTION] },
    { name: "a comment inside the assertion", code: 'const TABS: readonly Tab[] = ["orders"] /* first */ as const;', output: null, errors: CONST_ASSERTION },
  ],
});
