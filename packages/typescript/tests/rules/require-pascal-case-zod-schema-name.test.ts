// vitest: shared-module-graph
import rule from "../../src/rules/require-pascal-case-zod-schema-name.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();
const zod = (code: string): string => `import { z } from "zod"; ${code}`;
const ERROR = { messageId: "requirePascalSchema" as const };

RULE_TESTER.run("require-pascal-case-zod-schema-name", rule, {
  valid: [
    { name: "accepts members of an enum and the value of a literal", code: "import { z } from 'zod'; const firstRole = z.enum(['a']).enum.a.toUpperCase(); const modeName = z.literal('x').value.padEnd(3);" },
    { name: "accepts values computed from parsed input or enum options", code: "import { z } from 'zod'; const apiUrl = z.string().parse(raw).trim(); const roleNames = z.enum(['a']).options.map((role) => role);" },
    {
      name: "documented example screaming-schema-name-dynamic-member: unknown member access does not establish API identity",
      filename: "src/user.ts",
      code: "import { z } from 'zod';\nexport const USER_SCHEMA = z[auditDynamicMember]({ id: z[auditDynamicMember]() });",
    },
    {
      name: "accepts the documented PascalCase schema contract",
      code: "import { z } from 'zod';\nexport const UserSchema = z.object({ id: z.string() });",
    },
    { code: zod("const UserSchema = z.object({ name: z.string() });") },
    { code: zod("const URLSchema = z.url();") },
    { code: zod("const RoleSchema = z.enum(['admin', 'user']);") },
    { code: zod("const UserSchema = z.strictObject({ id: z.uuid() }).readonly();") },
    { code: zod("const DateSchema = z.coerce.date();") },
    { code: zod("const DateTimeSchema = z.iso.datetime();") },
    {
      name: "accepts a same-file derived schema contract",
      code: zod("const UserSchema = z.object({ id: z.string() }); const AdminSchema = UserSchema.extend({ admin: z.literal(true) });"),
    },
    {
      name: "accepts a same-file schema alias",
      code: zod("const UserSchema = z.object({ id: z.string() }); const PublicUserSchema = UserSchema;"),
    },
    {
      name: "ignores function-local schema helpers",
      code: zod("function parse() { const itemSchema = z.object({ id: z.string() }); return itemSchema.parse(input); }"),
    },
    {
      name: "ignores module-level spa parse results",
      code: zod("const UserSchema = z.object({ id: z.string() }); const parsedUser = UserSchema.spa(raw); const directParsed = z.string().spa(raw);"),
    },
    {
      name: "ignores test-local schemas",
      code: 'import { z } from "zod"; const itemSchema = z.object({ id: z.string() });',
      filename: "/repo/src/item.test.ts",
    },
    {
      name: "ignores benchmark schemas",
      code: 'import { z } from "zod"; const itemSchema = z.object({ id: z.string() });',
      filename: "/repo/benchmarks/item.ts",
    },
    {
      name: "ignores generated schemas",
      code: '// @generated\nimport { z } from "zod"; export const itemSchema = z.object({ id: z.string() });',
      filename: "/repo/src/item.ts",
    },
    {
      name: "ignores Zod calls returning values and result envelopes",
      code: zod(`const parsed = z.string().parse(value);
        const result = z.string().safeParse(value);
        const encoded = z.codec(z.string(), z.string(), handlers).encode(value);
        const json = z.toJSONSchema(UserSchema);
        const registry = z.registry();
        const configured = z.config({});`),
    },
    {
      name: "ignores arbitrary wrapper factory results",
      code: "const userSchema = createSchema();",
    },
    {
      name: "ignores imported and re-exported external schema names",
      code: 'import { userSchema } from "./contracts.js"; export { userSchema };',
    },
    {
      name: "does not confuse another package namespace for Zod",
      code: 'import z from "zero-lib"; const USER_SCHEMA = z.object({ id: z.string() });',
    },
    {
      name: "does not confuse a shadowing local binding for Zod",
      code: 'import { z } from "zod"; function build(z: Builder) { const USER_SCHEMA = z.object({}); return USER_SCHEMA; }',
    },
    { code: "const USER_SCHEMA = Object.freeze({ id: 'string' });" },
  ],
  invalid: [
    {
      name: "renames beside a type and a value of the same root",
      code: "import { z } from 'zod'; const userSchema = z.object({}); type User = z.infer<typeof userSchema>; const user = userSchema.parse({});",
      output: "import { z } from 'zod'; const UserSchema = z.object({}); type User = z.infer<typeof UserSchema>; const user = UserSchema.parse({});",
      errors: [{ messageId: "requirePascalSchema" }],
    },
    {
      name: "gives a name to one of two schemas that would share it",
      code: "import { z } from 'zod'; const id = z.string(); const idSchema = z.object({ id });",
      output: "import { z } from 'zod'; const IdSchema = z.string(); const idSchema = z.object({ id: IdSchema });",
      errors: [{ messageId: "requirePascalSchema" }, { messageId: "requirePascalSchema" }],
    },
    {
      name: "documented example screaming-schema-name-static-member: static member access preserves the outcome",
      filename: "src/user.ts",
      code: "import { z } from 'zod';\nexport const USER_SCHEMA = z[\"object\"]({ id: z[\"string\"]() });",
      errors: [ERROR],
    },
    {
      name: "reports the documented screaming-snake schema name",
      code: "import { z } from 'zod';\nexport const USER_SCHEMA = z.object({ id: z.string() });",
      errors: [ERROR],
    },
    { code: zod("const userSchema = z.object({});"), output: "import { z } from \"zod\"; const UserSchema = z.object({});", errors: [ERROR] },
    { code: zod("const ZUser = z.object({});"), output: "import { z } from \"zod\"; const ZUserSchema = z.object({});", errors: [ERROR] },
    { code: zod("const User = z.object({});"), output: "import { z } from \"zod\"; const UserSchema = z.object({});", errors: [ERROR] },
    { code: zod("const schema = z.object({});"), errors: [ERROR] },
    {
      name: "keeps references to a type that shares the constant's name",
      code: zod("const Planned = z.object({}); type Planned = z.infer<typeof Planned>; export function check(planned: Planned): boolean { return Planned.safeParse(planned).success; }"),
      output: 'import { z } from "zod"; const PlannedSchema = z.object({}); type Planned = z.infer<typeof PlannedSchema>; export function check(planned: Planned): boolean { return PlannedSchema.safeParse(planned).success; }',
      errors: [ERROR],
    },
    { code: zod("const schema1 = z.string();"), output: "import { z } from \"zod\"; const Schema1Schema = z.string();", errors: [ERROR] },
    { code: zod("const numberSchemaOptional = z.number().optional();"), output: "import { z } from \"zod\"; const NumberSchemaOptionalSchema = z.number().optional();", errors: [ERROR] },
    { code: zod("const USER_SCHEMA = z.strictObject({});"), output: "import { z } from \"zod\"; const UserSchema = z.strictObject({});", errors: [ERROR] },
    {
      name: "reports a derived schema with a noncanonical name",
      code: zod("const UserSchema = z.object({}); const adminSchema = UserSchema.extend({ admin: z.boolean() });"),
      output: 'import { z } from "zod"; const UserSchema = z.object({}); const AdminSchema = UserSchema.extend({ admin: z.boolean() });',
      errors: [ERROR],
    },
    {
      name: "reports a noncanonical same-file schema alias",
      code: zod("const UserSchema = z.object({}); const USER_ALIAS = UserSchema;"),
      output: 'import { z } from "zod"; const UserSchema = z.object({}); const UserAliasSchema = UserSchema;',
      errors: [ERROR],
    },
    {
      name: "supports aliased Zod imports",
      code: 'import { z as schema } from "zod/v4"; export const MUTATION_ROUTE_BASE_SCHEMA = schema.strictObject({ lifecycle: schema.enum(["active", "deprecated"]) });',
      errors: [ERROR],
    },
    {
      name: "supports namespace Zod imports",
      code: 'import * as zod from "zod"; const itemSchema = zod.object({ id: zod.string() });', output: "import * as zod from \"zod\"; const ItemSchema = zod.object({ id: zod.string() });",
      errors: [ERROR],
    },
    {
      name: "supports default Zod imports",
      code: 'import zod from "zod/mini"; const itemSchema = zod.object({ id: zod.string() });', output: "import zod from \"zod/mini\"; const ItemSchema = zod.object({ id: zod.string() });",
      errors: [ERROR],
    },
    {
      name: "does not treat a benchmarking filename as a benchmark directory",
      code: zod("const itemSchema = z.object({});"), output: "import { z } from \"zod\"; const ItemSchema = z.object({});",
      filename: "/repo/src/benchmarking-report.ts",
      errors: [ERROR],
    },
    {
      name: "reports Zod v4 top-level z.int() with noncanonical name",
      code: zod("const retryCount = z.int().positive();"),
      output: 'import { z } from "zod"; const RetryCountSchema = z.int().positive();',
      errors: [ERROR],
    },
    {
      name: "reports Zod v4 top-level z.ulid() with noncanonical name",
      code: zod("const entityId = z.ulid();"),
      output: 'import { z } from "zod"; const EntityIdSchema = z.ulid();',
      errors: [ERROR],
    },
    {
      name: "reports Zod v4 top-level z.uuidv7() and z.e164() with noncanonical names",
      code: zod("const eventId = z.uuidv7(); const phone = z.e164();"),
      output: 'import { z } from "zod"; const EventIdSchema = z.uuidv7(); const PhoneSchema = z.e164();',
      errors: [ERROR, ERROR],
    },
  ],
});
