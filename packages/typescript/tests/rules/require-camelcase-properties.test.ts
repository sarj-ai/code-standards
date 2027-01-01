// vitest: shared-module-graph
import rule from "../../src/rules/require-camelcase-properties.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();
const ERROR = { messageId: "requireCamelcaseProperty" as const };
const BUNDLE_HEADER = "/*! Generated for Oxlint by Sarj. Modified: rule selection, compatibility adapters, bundling and minification. Licenses and attribution: THIRD_PARTY_NOTICES.txt. */";

RULE_TESTER.run("require-camelcase-properties", rule, {
  valid: [
    { name: "preserves implicit declaration-file property contracts", filename: "src/contracts.d.ts", code: "import type { Imported } from './other'; interface Local { user_id: string }" },
    {
      name: "accepts the documented application property",
      filename: "src/calls-date-range.ts",
      code: "export function range(): { dateFrom: string; dateTo: string } { return { dateFrom: '', dateTo: '' }; }",
    },
    {
      name: "asks for quotes in the type only",
      code: `type Wire = { "date_from": string };
        const wire: Wire = { date_from: value };
        wire.date_from;
        wire?.date_from;
        wire["date_from"];
        const { date_from: dateFrom } = wire;
        function read({ date_from: dateFrom = '' }: Wire) { return dateFrom; }
        ({ date_from: dateFrom } = wire);
        wire.date_from = value;
        wire.date_from += value;`,
    },
    {
      name: "keeps computed, numeric, and symbol keys explicit",
      code: "declare const wireKey: unique symbol; const value = { [wireKey]: 1, [wire_key]: 2, 0: 3 };",
    },
    {
      name: "accepts camelCase declarations, methods, accessors, and reads",
      code: "interface Range { dateFrom: string; readValue(): string } class Value { dateFrom = ''; get readValue() { return this.dateFrom; } runTask() {} }",
    },
    {
      name: "ignores generated files",
      filename: "/repo/src/generated/client.ts",
      code: "export type Wire = { date_from: string }; export const wire = { date_from: '' };",
    },
    {
      name: "preserves upstream bundle properties with the generator banner",
      filename: "src/upstream/testing-library.js",
      code: `${BUNDLE_HEADER}\nexport const data = { from_date: '', to_date: '' };`,
    },
    {
      name: "preserves generated types through an indexed alias, an annotation, and destructuring",
      code: `import type * as Api from './generated/contracts.js';
        type Row = Api.Paths['response'];
        const row: Row = input;
        const { user_id } = row;
        function read({ user_id }: Row) { return user_id; }`,
    },
    {
      name: "preserves shorthand destructuring of a value with a package type",
      code: `import type { Options } from '@vendor/sdk';
        function send(options: Options) { const { user_id } = options; let status_code; ({ status_code } = options); }
        const { checked_at } = input satisfies Options;
        const typed = input as Options;
        const alias = typed!;
        const { user_name } = alias;`,
    },
    {
      name: "preserves React DayPicker class names and an aliased SDK import",
      filename: "calendar.tsx",
      languageOptions: { parserOptions: { lang: "tsx" } },
      code: `import { DayPicker as Picker, getDefaultClassNames as getNames } from 'react-day-picker';
        const defaults = getNames();
        const calendar = <Picker classNames={{ button_next: defaults.button_next }} />;
        const { button_previous } = getNames();`,
    },
    {
      name: "preserves native URL query keys and nested serialized request-body keys",
      code: `new URLSearchParams({ organization_id: id });
        fetch(url, { body: JSON.stringify({ filter: [{ email_addresses: email }], ...(id && { organization_id: id }) }) });`,
    },
    ...[
      ["an annotated variable", "const row: Row = { user_id: 1 };"],
      ["an annotated pattern", "const { id }: Row = { user_id: 1 };"],
      ["a class property", "class Store { row: Row = { user_id: 1 }; accessor next: Row = { user_id: 1 }; }"],
      ["a parameter default", "function read(row: Row = { user_id: 1 }) {} function pick({ id }: Row = { user_id: 1 }) {}"],
      ["an assertion", "send({ user_id: 1 } as Row); send({ user_id: 1 } as unknown as Row);"],
      ["a satisfies expression", "send({ user_id: 1 } as const satisfies Row);"],
      ["nested literals", "const row: Row = { items: [{ user_id: 1, owner: { user_name: '' } }] };"],
      ["conditional branches", "const row: Row = ready ? { user_id: 1 } : { user_id: 2 };"],
      ["logical branches", "const row: Row = { ...(ready && { user_id: 1 }), owner: saved ?? { user_id: 2 } };"],
      ["a return type", "function read(): Row { return { user_id: 1 }; } const next = (): Row => ({ user_id: 1 });"],
      ["a promised return type", "async function read(): Promise<Row> { return { user_id: 1 }; } const next = async (): Promise<Row[]> => [{ user_id: 1 }];"],
      ["a generator", "function* read(): Generator<Row, Total> { yield { user_id: 1 }; return { total_count: 1 }; }"],
      ["an iterable", "async function* read(): AsyncIterable<Row> { yield { user_id: 1 }; }"],
      ["a generator type from elsewhere", "function* read(): Rows { yield { user_id: 1 }; return { total_count: 1 }; }"],
      ["a record", "const labels: Readonly<Record<Status, string>> = { under_review: '' }; const counts: Record<string, number> = { under_review: 1 }; const rest: Record<Status, unknown> = { under_review: 1 };"],
      ["an array", "const rows: readonly Row[] = [{ user_id: 1 }]; const more: Array<Row> = [{ user_id: 1 }];"],
      ["a nullable type", "const row: Row | null = { user_id: 1 }; const last: Row | undefined = { user_id: 1 }; const next: Row & Total = { user_id: 1 };"],
      ["a typed index signature", "interface Labels { [key: string]: string } const labels: Labels = { under_review: '' }; const more: { [key: string]: string } = { under_review: '' };"],
      ["a type literal", "const row: { 'user_id': number } = { user_id: 1 };"],
      ["a qualified type", "const row: Api.Row = { user_id: 1 };"],
      ["a global type", "const row: RequestInit = { user_id: 1 };"],
      ["a local type", "interface Local { 'user_id': number } type Alias = Local; const row: Alias = { user_id: 1 };"],
      ["a local type named like a global", "interface Promise<T> { 'user_id': T } const row: Promise<unknown> = { user_id: 1 };"],
      ["a generic alias", "type Nullable<T> = T | null; const row: Nullable<Row> = { user_id: 1 }; type Maybe<T = Row> = T | null; const last: Maybe = { user_id: 1 };"],
      ["an assigned variable", "let row: Row | null = null; row = { user_id: 1 }; function reset(next: Row) { next = { user_id: 1 }; }"],
      ["React state", "const [row, setRow] = useState<Row | null>({ user_id: 1 }); setRow({ user_id: 1 }); setRow((last) => ({ ...last, user_id: 1 })); setRow(() => { return { user_id: 1 }; });"],
      ["a lazy state initializer", "const [row] = React.useState<Row>(() => ({ user_id: 1 }));"],
      ["a list", "const rows: Row[] = []; rows.push({ user_id: 1 }, { user_id: 2 }); function add(more: Array<Row>) { more.unshift({ user_id: 1 }); }"],
      ["a local function", "save('a', { user_id: 1 }); function save(id: string, row: Row | string) {}"],
      ["a local function value", "const save = async ({ id }: Row, next: Row = {}) => {}; const load = function (row: Row) {}; save({ user_id: 1 }, { user_id: 2 }); load({ user_id: 1 });"],
      ["a rest parameter", "function save(id: string, ...rows: Row[]) {} save('a', { user_id: 1 }, { user_id: 2 });"],
      ["the parameter after `this`", "function save(this: unknown, row: Row) {} save({ user_id: 1 });"],
    ].map(([label, code]) => ({ name: `leaves the names of a literal to ${label}`, code: `import React, { useState } from 'react'; import type { Api, Row, Rows, Status, Total } from '@/rows'; ${code}` })),
  ],
  invalid: [
    {
      name: "reports the pull-request return shape",
      filename: "src/calls-date-range.ts",
      code: "export function range(): { date_from: string; date_to: string } { return { dateFrom: '', dateTo: '' }; }",
      errors: [ERROR, ERROR],
    },
    {
      name: "reports untyped literals and shorthand destructuring, but no reads",
      code: "const value = { date_from: input }; const { date_from } = value; value.date_from; { const { date_from = 1 } = value; }",
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "reports literals that no written type covers",
      code: `send({ user_id: 1 });
        const schema = z.object({ user_id: z.string() });
        const read = () => ({ user_id: 1 });
        function pick(row = { user_id: 1 }) { return { user_id: 1 }; }
        class Store { row = { user_id: 1 }; }
        const id: Id = { user_id: 1 }[key];
        const both: Row = send({ user_id: 1 });
        const one: Row = { user_id: 1 } ? first : second;`,
      errors: Array.from({ length: 9 }, () => ERROR),
    },
    ...[
      ["any", "const row: any = { user_id: 1 };"],
      ["unknown", "const row: unknown = { user_id: 1 };"],
      ["object", "const row: object | null | undefined = { user_id: 1 };"],
      ["an empty type literal", "const row: {} = { user_id: 1 };"],
      ["a record of unknown", "const row: Record<string, unknown> = { user_id: 1 };"],
      ["a record of any", "const row = { user_id: 1 } satisfies Readonly<Record<string, any>>;"],
      ["a promised alias of an open record", "type Json = Record<string, unknown>; async function read(): Promise<Json> { return { user_id: 1 }; }"],
      ["an interface that takes any key", "interface Result { [key: string]: unknown; ok: boolean } const row: Result = { ok: true, user_id: 1 };"],
      ["a type literal that takes any key", "const row: { [key: string]: any; ok: boolean } = { ok: true, user_id: 1 };"],
      ["an intersection with an open record", "const row: Record<string, unknown> & Row = { user_id: 1 };"],
      ["a const assertion", "const row = { user_id: 1 } as const;"],
      ["an assertion to any", "const row = { user_id: 1 } as any;"],
      ["an array of unknown", "const rows: readonly unknown[] = [{ user_id: 1 }];"],
      ["a promise of unknown", "async function read(): Promise<unknown> { return { user_id: 1 }; }"],
      ["an alias of unknown", "type Json = unknown; type Body = Json; const row: Body = { user_id: 1 };"],
      ["a recursive alias", "type Loop = Loop; const row: Loop = { user_id: 1 };"],
      ["an iterator of unknown", "function* read(): Generator<unknown, Row> { yield { user_id: 1 }; }"],
      ["the return value of an iterable", "function* read(): Iterable<Row> { return { user_id: 1 }; }"],
      ["the function around a callback", "function read(): Row { return map(() => { return { user_id: 1 }; }); }"],
      ["the type argument of another call", "postJson<Row>('/x', { user_id: 1 });"],
      ["state of unknown", "const [row, setRow] = useState<unknown>(null); setRow({ user_id: 1 });"],
      ["untyped state", "const [row, setRow] = useState(null); setRow({ user_id: 1 });"],
      ["a hook from elsewhere", "function read(useState: Hook) { const [row, setRow] = useState<Row>(null); setRow({ user_id: 1 }); }"],
      ["the setter of other state", "const [setRow] = useState<Row>(null); setRow({ user_id: 1 });"],
      ["an unannotated variable", "let row = null; row = { user_id: 1 };"],
      ["a member of a typed value", "function read(rows: Row) { rows.push({ user_id: 1 }); }"],
      ["another list method", "const rows: Row[] = []; rows.concat({ user_id: 1 });"],
      ["a list of unknown", "const rows: unknown[] = []; rows.push({ user_id: 1 });"],
      ["a type parameter", "function save<T>(row: T) {} save({ user_id: 1 });"],
      ["a constrained type parameter", "function save<T extends Row>(...rows: T[]) {} save({ user_id: 1 });"],
      ["an alias that ignores its argument", "type Open<T> = Record<string, unknown>; const row: Open<Row> = { user_id: 1 };"],
      ["an open parameter", "function save(row: string | Record<string, unknown>) {} save({ user_id: 1 });"],
      ["an unannotated parameter", "function save(id: Row, row) {} save(id, { user_id: 1 });"],
      ["a parameter that a spread may shift", "function save(id: string, row: Row) {} save(...ids, { user_id: 1 });"],
      ["an argument without a parameter", "function save(row: Row) {} save(row, { user_id: 1 });"],
      ["an overload", "function save(row: Row): void; function save(row: unknown): void; function save(row: Row) {} save({ user_id: 1 });"],
      ["a reassigned function", "let save = (row: Row) => {}; save = other; save({ user_id: 1 });"],
      ["the parameter of a callback", "function read(save: Save) { save({ user_id: 1 }); }"],
    ].map(([label, code]) => ({ name: `reports a literal typed only by ${label}`, code: `import { useState } from 'react'; import type { Row } from '@/rows'; ${code}`, errors: [ERROR] })),
    ...["js", "jsx", "mjs", "cjs"].map((extension) => ({
      name: `reports writes in .${extension} files, where they declare the property`,
      filename: `src/state.${extension}`,
      code: "state.user_id = 1; state['user_name'] = ''; state[wire_key] = 1; state.user_id; send(state.user_id); other = state.user_id;",
      errors: [ERROR],
    })),
    {
      name: "preserves writes to DayPicker class names and checks a shadowed factory",
      filename: "src/calendar.js",
      code: `import { getDefaultClassNames as getNames } from 'react-day-picker';
        const defaults = getNames();
        defaults.button_next = 'next';
        getNames().button_previous = 'back';
        function local(getNames) { getNames().button_next = 'next'; }`,
      errors: [{ ...ERROR, line: 5 }],
    },
    {
      name: "reports interface and class members",
      code: "interface Wire { date_from: string; read_value(): string } class Value { date_from = ''; get read_value() { return ''; } run_task() {} }",
      errors: [ERROR, ERROR, ERROR, ERROR, ERROR],
    },
    {
      name: "reports private members whose automatic rename would give them the same name",
      code: "export {}; interface Local { v1_2: number; v_12: number }",
      output: null,
      errors: [ERROR, ERROR],
    },
    {
      name: "checks application properties when the generator banner appears after code",
      code: `const application = { date_from: '' };\n${BUNDLE_HEADER}`,
      errors: [ERROR],
    },
    {
      name: "keeps first-party aliases and generic SDK projections in scope",
      code: `import type { Options } from '@/lib/options';
        import type { Row } from '@sarj-ai/shared';
        import type { Local } from './generated/../local';
        import { create, type PackageWrapper } from 'sdk';
        function read(options: Options, row: Row) { const { user_id } = options; const { user_name } = row; }
        function local({ user_id }: Local) {}
        function wrapped({ user_id }: PackageWrapper<Local>) {}
        const { user_id } = create<Options>();`,
      errors: [ERROR, ERROR, ERROR, ERROR, ERROR],
    },
    {
      name: "looks up shadowed types, SDK imports, and native constructors by binding",
      code: `import type { Options } from 'sdk';
        import { getDefaultClassNames } from 'react-day-picker';
        function local<Options>(row: Options, getDefaultClassNames: Factory, URLSearchParams: Ctor) {
          const { button_next } = getDefaultClassNames();
          const { user_id } = row;
          new URLSearchParams({ user_id });
        }`,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "checks JSON snapshots, fetch options, and bodies sent through a shadowed fetch",
      code: `JSON.stringify({ user_id: id });
        new URLSearchParams(query, { user_id: id });
        fetch(url, { body: JSON.stringify(row, { user_id: id }) });
        fetch(url, { body: JSON.stringify({ label: id }), user_id: id });
        function local(fetch: Transport) { fetch(url, { body: JSON.stringify({ user_id: id }) }); }`,
      errors: [ERROR, ERROR, ERROR, ERROR, ERROR],
    },
    {
      name: "checks values explicitly recast to an application type",
      code: `import type { Options } from 'sdk';
        type Local = { user_id: string };
        const internal: Local = input as Options;
        const { user_id } = internal;
        const { user_name } = input as Options as Local;`,
      errors: [ERROR, ERROR, ERROR],
    },
  ],
});
