import rule from "../../src/rules/prefer-module-level-refined-schema.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();
const ZOD_IMPORT = `import { z } from "zod";`;
const ERROR = { messageId: "hoistRefinedSchema" as const };

RULE_TESTER.run("prefer-module-level-refined-schema", rule, {
  valid: [
    { name: "preserves eager time-dependent scalar defaults", code: `${ZOD_IMPORT}function build() { return z.number().default(Date.now()); }` },
    { name: "preserves namespace refinement arguments", code: `${ZOD_IMPORT}import * as policy from './policy'; function build() { return z.number().max(policy.currentLimit()); }` },
    { name: "preserves construction-time scalar allocation", code: `${ZOD_IMPORT}function build() { return z.date().default(new Date()); }` },
    {
      name: "public no-match example",
      filename: "src/options.ts",
      code: "import { z } from 'zod'; const NameSchema = z.string().trim().min(1).max(128); export function parse(value: unknown) { return NameSchema.parse(value); }",
    },
    `${ZOD_IMPORT} const BatchSizeSchema = z.number().int().min(1).max(1000); export function parse(v: unknown) { return BatchSizeSchema.parse(v); }`,
    `${ZOD_IMPORT} export function parse(v: unknown, maximum: number) { return z.number().int().min(1).max(maximum).parse(v); }`,
    `${ZOD_IMPORT} export function parse<T>() { return z.custom<T>(); }`,
    `${ZOD_IMPORT} export function parse() { const value = "a"; return z.literal(value); }`,
    `${ZOD_IMPORT} let maximum = 10; export function configure(value: number) { maximum = value; } export function parse(v: unknown) { return z.number().max(maximum).parse(v); }`,
    `${ZOD_IMPORT} import { allowedNow } from "./policy.js"; export function parse(v: unknown) { return z.enum(allowedNow()).parse(v); }`,
    `${ZOD_IMPORT} export function parse(v: unknown) { return z.object({ value: z.string() }).parse(v); }`,
    `${ZOD_IMPORT} export function parse(v: unknown) { return z.enum(["a", "b"]).parse(v); }`,
    `${ZOD_IMPORT} export function parse(v: unknown) { return z.lazy(() => z.string()).parse(v); }`,
    `${ZOD_IMPORT} export function parse(v: unknown) { return z.unknown().parse(v); }`,
    `${ZOD_IMPORT} export function parse(v: unknown) { return z.any().parse(v); }`,
    {
      name: "ignores a schema that reads this",
      code: `${ZOD_IMPORT} export class Parser { enabled = true; parse(v: unknown) { return z.string().refine(() => this.enabled).parse(v); } }`,
    },
    {
      name: "ignores a schema that reads arguments",
      code: `${ZOD_IMPORT} export function parse(v: unknown) { return z.string().refine(() => arguments.length > 0).parse(v); }`,
    },
    {
      name: "ignores a schema that reads super",
      code: `${ZOD_IMPORT} class Base { protected static enabled = true; } export class Parser extends Base { static parse(v: unknown) { return z.string().refine(() => super.enabled).parse(v); } }`,
    },
    {
      name: "ignores a shadowed Zod import",
      code: `${ZOD_IMPORT} export function parse(z: Builder) { return z.string(); }`,
    },
    {
      name: "ignores test-local schemas",
      filename: "src/options.test.ts",
      code: `${ZOD_IMPORT} function parse(v: unknown) { return z.string().parse(v); }`,
    },
    {
      name: "ignores benchmark-local schemas",
      filename: "/repo/benchmarks/options.ts",
      code: `${ZOD_IMPORT} function parse(v: unknown) { return z.string().parse(v); }`,
    },
    {
      name: "ignores generated schemas",
      filename: "src/options.ts",
      code: `// @generated\n${ZOD_IMPORT} function parse(v: unknown) { return z.string().parse(v); }`,
    },
    {
      name: "ignores another package named z",
      code: `import { z } from "zero-lib"; function parse() { return z.string(); }`,
    },
  ],
  invalid: [
    { name: "retains deferred scalar defaults", code: `${ZOD_IMPORT}function build() { return z.number().default(() => Date.now()); }`, errors: [ERROR] },
    {
      name: "public match example",
      filename: "src/options.ts",
      code: "import { z } from 'zod'; export function parse(value: unknown) { return z.string().trim().min(1).max(128).parse(value); }",
      errors: [ERROR],
    },
    {
      name: "reports the motivating closed string schema",
      code: `${ZOD_IMPORT} export function parse(key: unknown) { const KeySchema = z.string().trim().min(1).max(128); return KeySchema.parse(key); }`,
      errors: [ERROR],
      output: null,
    },
    {
      name: "reports a bare scalar schema",
      code: `${ZOD_IMPORT} export function schema() { return z.string(); }`,
      errors: [ERROR],
    },
    {
      name: "reports an inline one-off parse schema",
      code: `${ZOD_IMPORT} export function parse(v: unknown) { return z.string().parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "reports a closed module-constant refinement",
      code: `${ZOD_IMPORT} const MAX = 1000; export function parse(v: unknown) { return z.number().int().min(1).max(MAX).parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "reports an array schema without reporting its item schema",
      code: `${ZOD_IMPORT} export function parse(v: unknown) { return z.array(z.string()).parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "reports a wrapper factory without reporting its inner schema",
      code: `${ZOD_IMPORT} export function parse(v: unknown) { return z.optional(z.string()).parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "reports a namespaced coerce schema",
      code: `${ZOD_IMPORT} export function parse(v: unknown) { return z.coerce.date().parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "reports a namespaced ISO schema",
      code: `${ZOD_IMPORT} export function parse(v: unknown) { return z.iso.datetime().parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "reports Zod v4 int, float32, ulid, and readonly wrapper factories",
      code: `${ZOD_IMPORT} export function parseCount(v: unknown) { return z.int().min(1).parse(v); } export function parseFloat(v: unknown) { return z.float32().parse(v); } export function parseUlid(v: unknown) { return z.ulid().parse(v); } export function parseReadonly(v: unknown) { return z.readonly(z.string()).parse(v); }`,
      errors: [ERROR, ERROR, ERROR, ERROR],
    },
    {
      name: "reports Zod v4 mac, looseRecord, and stringFormat factories",
      code: `${ZOD_IMPORT} export function parseMac(v: unknown) { return z.mac().parse(v); } export function parseLoose(v: unknown) { return z.looseRecord(z.string(), z.number()).parse(v); } export function parseFmt(v: unknown) { return z.stringFormat("slug", /^[a-z]+$/).parse(v); }`,
      errors: [ERROR, ERROR, ERROR],
    },
    {
      name: "reports aliased Zod imports",
      code: `import { z as schema } from "zod/v4"; export function parse(v: unknown) { return schema.boolean().parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "reports namespace Zod imports",
      code: `import * as schema from "zod"; export function parse(v: unknown) { return schema.literal(true).parse(v); }`,
      errors: [ERROR],
    },
    {
      name: "uses the outermost function as the hoist boundary",
      code: `${ZOD_IMPORT} export function outer() { return () => z.string(); }`,
      errors: [ERROR],
    },
  ],
});

RULE_TESTER.run("preserves outcomes for static member access and unknown member keys", rule, {
  valid: [
    {"name": "local-refinement-dynamic-member", "filename": "src/options.ts", "code": "import { z } from 'zod'; export function parse(value: unknown) { return z[auditDynamicMember]()[auditDynamicMember]()[auditDynamicMember](1)[auditDynamicMember](128)[auditDynamicMember](value); }"},
  ],
  invalid: [
    {"name": "local-refinement-static-member", "filename": "src/options.ts", "code": "import { z } from 'zod'; export function parse(value: unknown) { return z[\"string\"]()[\"trim\"]()[\"min\"](1)[\"max\"](128)[\"parse\"](value); }", "errors": [{"messageId": "hoistRefinedSchema"}] },
  ],
});

RULE_TESTER.run("prefer-module-level-refined-schema derived schemas", rule, {
  valid: [
    { name: "ignores a module-level derived schema", code: `import { UserSchema } from "./user.js"; const UsersSchema = UserSchema.array(); export function parse(v: unknown) { return UsersSchema.parse(v); }` },
    { name: "ignores a derived schema that reads a parameter", code: `import { UserSchema } from "./user.js"; export function build(limit: number) { return UserSchema.array().max(limit); }` },
    { name: "ignores a schema parameter", code: `import type { ZodType } from "zod"; export function parse(UserSchema: ZodType, v: unknown) { return UserSchema.optional().parse(v); }` },
    { name: "ignores a function-local base schema", code: `import { build } from "./user.js"; export function parse(v: unknown) { const UserSchema = build(); return UserSchema.optional().parse(v); }` },
    { name: "ignores schema accessors", code: `import { UserSchema } from "./user.js"; export function parse(v: unknown) { UserSchema.shape.id.parse(v); UserSchema.unwrap(); return UserSchema.options.map(String); }` },
    { name: "ignores the Effect Schema namespace", code: `import { Schema } from "effect"; export function build() { return Schema.optional(Schema.String); }` },
    { name: "ignores a namespace import named like a schema", code: `import * as EffectSchema from "effect/Schema"; export function build() { return EffectSchema.optional(EffectSchema.String); }` },
    { name: "ignores a promise with a camelCase name", code: `import { loadSchema } from "./load.js"; const userSchema = loadSchema(); export function get() { return userSchema.catch(() => null); }` },
    { name: "ignores a class static method", code: `class UserSchema { static pick(): number { return 1; } } export function get() { return UserSchema.pick(); }` },
    { name: "ignores an eager argument", code: `import { DaySchema } from "./day.js"; export function build() { return DaySchema.default(new Date()); }` },
    { name: "ignores a memoized derived schema", code: `import { useMemo } from "react"; import { UserSchema } from "./user.js"; export function useUsers() { return useMemo(() => UserSchema.array(), []); }` },
    { name: "leaves a derived field to the composite rule", code: `${ZOD_IMPORT} import { UserSchema } from "./user.js"; export function parse(v: unknown) { return z.object({ user: UserSchema.optional() }).parse(v); }` },
  ],
  invalid: [
    { name: "reports an imported schema derived per call", code: `import { UserSchema } from "./user.js"; export function parse(v: unknown) { return UserSchema.optional().parse(v); }`, errors: [ERROR] },
    { name: "reports a derived chain once", code: `import { UserSchema } from "./user.js"; export function parse(v: unknown) { return UserSchema.array().nullable().parse(v); }`, errors: [ERROR] },
    { name: "reports a schema derived from a module constant", code: `${ZOD_IMPORT} const UserSchema = z.object({ id: z.string(), name: z.string() }); export function keys() { return UserSchema.keyof().options; }`, errors: [ERROR] },
    { name: "reports an extension once, not its field schemas", code: `${ZOD_IMPORT} import { UserSchema } from "./user.js"; export function parse(v: unknown) { return UserSchema.extend({ removed: z.boolean() }).parse(v); }`, errors: [{ ...ERROR, column: 109 }] },
    { name: "reports a factory that wraps a derived schema once", code: `${ZOD_IMPORT} import { UserSchema } from "./user.js"; export function parse(v: unknown) { return z.array(UserSchema.partial()).parse(v); }`, errors: [ERROR] },
  ],
});
