// vitest: shared-module-graph
import rule from "../../src/rules/prefer-millisecond-control-duration-schema.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();
const ERROR = { messageId: "preferMilliseconds" as const };
const zod = (code: string): string => `import { z } from "zod";\n${code}`;

RULE_TESTER.run("prefer-millisecond-control-duration-schema", rule, {
  valid: [
    { name: "does not own the contract it reads from an API", code: zod("export const PollSettingsFromApiSchema = z.object({ attempts: z.int(), pollIntervalSeconds: z.int().positive() });") },
    { name: "does not own a nested or wrapped part of that contract", code: zod("const JobFromApi = z.object({ poll: z.object({ pollIntervalSeconds: z.int() }).nullish() });") },
    { name: "does not infer quoted factory imports from a different library", code: 'import { "object" as shape, "number" as numeric } from "other"; const Schema = shape({ timeout_seconds: numeric() });' },
    { name: "does not infer a shadowed quoted factory binding", code: 'import { "strictObject" as shape, "number" as numeric } from "zod"; function build(shape: Builder) { return shape({ timeout_seconds: numeric() }); }' },
    { name: "preserves nonnumeric feature flags", code: zod("const Schema = z.object({ timeoutSeconds: z.boolean() });") },
    { name: "preserves unrelated string contracts", code: zod("const Schema = z.object({ timeoutSeconds: z.string().optional() });") },
    { name: "does not infer an unknown schema alias", code: zod("const Schema = z.object({ timeoutSeconds: customSchema });") },
    { name: "preserves coerced nonnumeric fields", code: zod("const Schema = z.object({ timeoutSeconds: z.coerce.string() });") },
    {
      name: "accepts the documented millisecond field",
      filename: "src/request.ts",
      code: "import { z } from 'zod';\nexport const RequestSchema = z.object({ timeoutMs: z.number().int().min(1000).max(300000).default(30000) });",
    },
    { code: zod("const Schema = z.object({ timeout_ms: z.number() });") },
    { code: zod("const Schema = z.object({ retryIntervalMs: z.number() });") },
    {
      name: "allows observed duration metrics in seconds",
      code: zod("const InsightSchema = z.object({ duration_seconds: z.number() });"),
    },
    {
      name: "allows business periods whose unit belongs to the domain",
      code: zod("const PolicySchema = z.object({ retention_period_seconds: z.number() });"),
    },
    {
      name: "preserves quoted protocol keys",
      code: zod('const LegacySchema = z.object({ "timeout_seconds": z.number() });'),
    },
    {
      name: "does not treat another library as Zod",
      code: 'import { z } from "zero"; const Schema = z.object({ timeout_seconds: z.number() });',
    },
    {
      name: "does not treat a shadowed binding as Zod",
      code: zod("function build(z: Builder) { return z.object({ timeout_seconds: z.number() }); }"),
    },
    {
      name: "ignores generated schemas",
      filename: "/repo/src/generated/request.ts",
      code: zod("const Schema = z.object({ timeout_seconds: z.number() });"),
    },
    {
      name: "ignores tests and fixtures",
      filename: "/repo/src/fixtures/request.ts",
      code: zod("const Schema = z.object({ timeout_seconds: z.number() });"),
    },
    {
      name: "ignores interface declarations because they are not runtime schemas",
      code: "interface Request { timeoutSeconds: number }",
    },
  ],
  invalid: [
    { name: "reports a contract that is sent to an API", code: zod("const PollSettingsToApiSchema = z.object({ pollIntervalSeconds: z.int() });"), errors: [ERROR] },
    { name: "reports a contract whose name only starts like an API", code: zod("const FromApiarySchema = z.object({ pollIntervalSeconds: z.int() });"), errors: [ERROR] },
    { name: "supports quoted direct object factory imports", code: 'import { "object" as shape, "number" as numeric } from "zod"; const Schema = shape({ timeout_seconds: numeric() });', errors: [ERROR] },
    { name: "supports quoted direct strict object factory imports", code: 'import { "strictObject" as shape, "number" as numeric } from "zod/v4"; const Schema = shape({ timeout_seconds: numeric() });', errors: [ERROR] },
    { name: "reports an integer check in seconds", code: zod("const Schema = z.object({ timeout_seconds: z.number().check(z.int()).positive() });"), errors: [ERROR] },
    {
      name: "reports the documented seconds field",
      filename: "src/request.ts",
      code: "import { z } from 'zod';\nexport const RequestSchema = z.object({ timeout_seconds: z.number().int().min(1).max(300).default(30) });",
      errors: [ERROR],
    },
    {
      name: "reports camelCase control fields",
      code: zod("const Schema = z.object({ retryIntervalSeconds: z.number() });"),
      errors: [ERROR],
    },
    {
      name: "reports multiple direct control fields without duplicates",
      code: zod("const Schema = z.strictObject({ delay_seconds: z.number(), leaseSeconds: z.number() });"),
      errors: [ERROR, ERROR],
    },
    {
      name: "supports aliased Zod namespace imports",
      code: 'import { z as schema } from "zod/v4"; const Schema = schema.object({ timeout_seconds: schema.number() });',
      errors: [ERROR],
    },
    {
      name: "supports namespace imports",
      code: 'import * as schema from "zod"; const Schema = schema.object({ heartbeat_interval_seconds: schema.number() });',
      errors: [ERROR],
    },
    {
      name: "supports direct object factory imports",
      code: 'import { object as shape, number } from "zod"; const Schema = shape({ backoff_seconds: number() });',
      errors: [ERROR],
    },
    {
      name: "reports Zod v4 top-level z.int() duration fields",
      code: zod("const Schema = z.object({ retryIntervalSeconds: z.int().positive() });"),
      errors: [ERROR],
    },
    {
      name: "reports Zod v4 bounded integer factories and gte/lte refinements",
      code: zod("const Schema = z.object({ timeout_seconds: z.uint32().gte(1).lte(300) });"),
      errors: [ERROR],
    },
    {
      name: "supports direct Zod v4 int factory imports",
      code: 'import { object as shape, int } from "zod"; const Schema = shape({ lease_seconds: int().nonnegative() });',
      errors: [ERROR],
    },
    {
      name: "reports coerced Zod number duration fields",
      code: zod("const Schema = z.object({ timeoutSeconds: z.coerce.number().int().positive() });"),
      errors: [ERROR],
    },
    {
      name: "supports direct Zod coerce imports",
      code: 'import { object as shape, coerce } from "zod"; const Schema = shape({ ttl_seconds: coerce.number() });',
      errors: [ERROR],
    },
    {
      name: "reports seconds fields on extend, safeExtend, and standalone optional wrappers",
      code: 'import { z } from "zod/v4"; const Base = z.strictObject({ id: z.uuid() }); const A = Base.extend({ timeout_seconds: z.optional(z.int().positive()) }); const B = Base.safeExtend({ backoffSeconds: z.nullable(z.number()) });',
      errors: [ERROR, ERROR],
    },
  ],
});

RULE_TESTER.run("prefer-millisecond-control-duration-schema examples", rule, {
  valid: [
    {
      name: "second-timeout-schema-dynamic-member: Unknown member access does not establish API identity",
      filename: "src/request.ts",
      code: "import { z } from 'zod';\nexport const RequestSchema = z[auditDynamicMember]({ timeout_seconds: z[auditDynamicMember]()[auditDynamicMember]()[auditDynamicMember](1)[auditDynamicMember](300)[auditDynamicMember](30) });",
    },
  ],
  invalid: [
    {
      name: "second-timeout-schema-static-member: Static member access preserves the rule outcome",
      filename: "src/request.ts",
      code: "import { z } from 'zod';\nexport const RequestSchema = z[\"object\"]({ timeout_seconds: z[\"number\"]()[\"int\"]()[\"min\"](1)[\"max\"](300)[\"default\"](30) });",
      errors: [ERROR],
    },
  ],
});
