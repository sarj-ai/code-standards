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
      name: "keeps quoted wire keys explicit",
      code: 'type Wire = { "date_from": string }; const wire: Wire = { "date_from": value }; wire["date_from"];',
    },
    {
      name: "keeps computed, numeric, and symbol keys explicit",
      code: "declare const wireKey: unique symbol; const value = { [wireKey]: 1, [field]: 2, 0: 3 };",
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
        const row: Row = { user_id: 'one' };
        const { user_id: userId } = row;
        row?.user_id;`,
    },
    {
      name: "preserves a package type in parameter and object expression contexts",
      code: `import type { Options } from '@vendor/sdk';
        function send(options: Options) { return options.user_id; }
        function read({ user_id: userId }: Options) { return userId; }
        const checked = { user_id: 'two' } as const satisfies Options;
        const alias = checked;
        alias.user_id;
        (input as Options).user_id;`,
    },
    {
      name: "preserves React DayPicker class names and an aliased SDK import",
      filename: "calendar.tsx",
      languageOptions: { parserOptions: { lang: "tsx" } },
      code: `import { DayPicker as Picker, getDefaultClassNames as getNames } from 'react-day-picker';
        const defaults = getNames();
        const calendar = <Picker classNames={{ button_next: defaults.button_next }} />;`,
    },
    {
      name: "preserves native URL query keys and nested serialized request-body keys",
      code: `new URLSearchParams({ organization_id: id });
        fetch(url, { body: JSON.stringify({ filter: [{ email_addresses: email }] }) });`,
    },
    {
      name: "preserves direct array elements and objects returned with an SDK annotation",
      code: `import type { Options } from 'sdk';
        function one(): Options { return { user_id: 'one' }; }
        const many = (): Options[] => [{ user_id: 'one' }];`,
    },
  ],
  invalid: [
    { name: "preserves polymorphic this key dependencies", code: "export {}; interface Local { user_id: string; selected: this['user_id'] }", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "preserves quoted camelCase collisions", code: "export {}; interface Local { 'userId': number; user_id: string }", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "preserves merged interface contracts", code: "export {}; interface Local { user_id: string } interface Local { userId: number }", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "preserves computed-key collisions", code: "export {}; const key = 'userId' as const; interface Local { [key]: number; user_id: string }", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "preserves template index constraints", code: "export {}; interface Local { [key: `userI${string}`]: number; user_id: string }", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "renames an unused private interface property", code: "export {}; interface Local { user_id: string }", output: "export {}; interface Local { userId: string }", errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "renames an unused private object type property", code: "export {}; type Local = { user_id: string }", output: "export {}; type Local = { userId: string }", errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "preserves a referenced wire contract", code: "interface Local { user_id: string } const value: Local = input;", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "preserves a conflicting camelCase property", code: "export {}; interface Local { user_id: string; userId: number }", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    { name: "preserves inherited property contracts", code: "export {}; interface Base { userId: number } interface Local extends Base { user_id: string }", output: null, errors: [{ messageId: "requireCamelcaseProperty" }] },
    {
      name: "reports the pull-request return shape",
      filename: "src/calls-date-range.ts",
      code: "export function range(): { date_from: string; date_to: string } { return { dateFrom: '', dateTo: '' }; }",
      errors: [ERROR, ERROR],
    },
    {
      name: "reports object literals, destructuring, and dot access",
      code: "const value = { date_from: input }; const { date_from } = value; value.date_from;",
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "reports interface and class members",
      code: "interface Wire { date_from: string; read_value(): string } class Value { date_from = ''; get read_value() { return ''; } run_task() {} }",
      errors: [ERROR, ERROR, ERROR, ERROR, ERROR],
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
        function read(options: Options, row: Row) { return options.user_id + row.user_id; }
        function local(value: Local) { return value.user_id; }
        function wrapped(value: PackageWrapper<Local>) { return value.user_id; }
        create<Options>().user_id;`,
      errors: [ERROR, ERROR, ERROR, ERROR, ERROR],
    },
    {
      name: "looks up shadowed types, SDK imports, and native constructors by binding",
      code: `import type { Options } from 'sdk';
        import { getDefaultClassNames } from 'react-day-picker';
        function local<Options>(row: Options, getDefaultClassNames: Factory, URLSearchParams: Ctor) {
          getDefaultClassNames().user_id;
          new URLSearchParams({ user_id: row.user_id });
        }`,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "checks JSON snapshots, fetch options, and bodies sent through a shadowed fetch",
      code: `JSON.stringify({ user_id: id });
        fetch(url, { body: JSON.stringify({ label: id }), user_id: id });
        function local(fetch: Transport) { fetch(url, { body: JSON.stringify({ user_id: id }) }); }`,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "checks values explicitly recast to an application type",
      code: `import type { Options } from 'sdk';
        type Local = { user_id: string };
        const internal: Local = input as Options;
        internal.user_id;
        (input as Options as Local).user_id;`,
      errors: [ERROR, ERROR, ERROR],
      output: null,
    },
  ],
});
