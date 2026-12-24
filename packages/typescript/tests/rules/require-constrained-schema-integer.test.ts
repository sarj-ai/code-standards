// vitest: shared-module-graph
import rule from "../../src/rules/require-constrained-schema-integer.js";
import { ruleTester } from "./_tester.js";

const TESTER = ruleTester();

const UNCONSTRAINED_LIMIT_EXAMPLE = "import { z } from 'zod'; const OptionsSchema = z.object({ limit: z.number() });";
const CONSTRAINED_FIELDS_EXAMPLE =
  "import { z } from 'zod'; const OptionsSchema = z.object({ limit: z.number().int().positive(), version: z.int().nonnegative() });";
const SIGNED_WIRE_TIMEOUT_EXAMPLE =
  "import { z } from 'zod'; const Settings = z.object({ eotTimeoutMs: z.number().int().nullish() });";

TESTER.run("require-constrained-schema-integer", rule, {
  valid: [
    CONSTRAINED_FIELDS_EXAMPLE,
    { name: "a configured wire timeout can be signed", code: SIGNED_WIRE_TIMEOUT_EXAMPLE, options: [{ signedDurationFields: ["eotTimeoutMs"] }] },
    { name: "exclusive upper bounds for fractional and integer percentages", code: "import { z } from 'zod'; const S = z.object({ percent: z.number().min(0).lt(100), completionPercentage: z.int().nonnegative().lt(101) });" },
    { name: "unrelated numeric domain", code: "import { z } from 'zod'; const S = z.object({ temperature: z.number() });" },
    { name: "signed count and trend percentage", code: "import { z } from 'zod'; const S = z.object({ deltaCount: z.number(), change_count: z.number(), growthPercentage: z.number(), successRateTrendPercentage: z.number() });" },
    { name: "Zod 4 numeric domain", code: "import { z } from 'zod/v4'; const S = z.strictObject({ rowCount: z.int().nonnegative(), threshold: z.coerce.number().min(0).max(1) });" },
    { name: "Zod 3 constrained nullable count", code: "import { z } from 'zod/v3'; const S = z.object({ row_count: z.number().int().nonnegative().nullable() });" },
    { name: "bounded pagination, offset, port, percentage, and durations", code: "import { z } from 'zod'; const S = z.object({ page: z.number().int().min(1), pageSize: z.number().int().min(1).max(100), offset: z.number().int().min(0), port: z.number().int().min(0).max(65535), serverPort: z.number().int().positive().max(65535), percentage: z.number().min(0).max(100), timeoutMs: z.number().nonnegative(), durationSeconds: z.number().finite().positive(), delayMs: z.number().int().min(0) });" },
    { name: "elapsed seconds can be fractional and nullish", code: "import { z } from 'zod'; const S = z.object({ averageDurationSeconds: z.number().min(0).nullish(), average_duration_seconds: z.number().min(1).nullable() });" },
    { name: "exclusive lower bound for integer seconds", code: "import { z } from 'zod'; const S = z.object({ averageDurationSeconds: z.number().gt(-1).int().nullish() });" },
    { name: "duration changes and trends can be signed", code: "import { z } from 'zod'; const S = z.object({ deltaDurationSeconds: z.number(), trend_average_duration_seconds: z.number(), averageDurationTrendPercentage: z.number() });" },
    { name: "unimported field constructor", code: "import { object } from 'zod'; const S = object({ pageSize: custom.number() });" },
    { name: "named domain", code: "import { z } from 'zod'; const S = z.object({ limit: LimitSchema, port: PortSchema });" },
    { name: "different validation provider", code: "import { z } from './schema.js'; const S = z.object({ limit: z.number() });" },
    { name: "shadowed provider", code: "import { z } from 'zod'; function f(z) { return z.object({ limit: z.number() }); }" },
    { name: "string version domain", code: "import { z } from 'zod'; const S = z.object({ version: z.string() });" },
    { name: "version zero origin", code: "import { z } from 'zod'; const S = z.object({ version: z.number().int().min(0) });" },
    { name: "explicit named lower bound", code: "import { z } from 'zod'; const S = z.object({ limit: z.number().int().min(MINIMUM_LIMIT) });" },
    { name: "other checks may own the domain", code: "import { z } from 'zod'; const S = z.object({ limit: z.number().check(z.int(), z.gte(1)), offset: z.int().check(z.gte(0)) });" },
    { name: "transform owns domain", code: "import { z } from 'zod'; const S = z.object({ limit: z.number().transform(decodeLimit) });" },
    { name: "generated artifact", filename: "src/options.generated.ts", code: UNCONSTRAINED_LIMIT_EXAMPLE },
    { name: "standalone wrapped constrained integer", code: "import { z } from 'zod/v4'; const S = z.strictObject({ limit: z.optional(z.int().positive()), timeoutMs: z.nullable(z.number().nonnegative()) });" },
    { name: "nonoptional and step on constrained integers", code: "import { z } from 'zod/v4'; const S = z.strictObject({ rowCount: z.int().nonnegative().nonoptional(), pageSize: z.int().positive().step(5) });" },
  ],
  invalid: [
    { code: UNCONSTRAINED_LIMIT_EXAMPLE, errors: [{ messageId: "constrainInteger" }] },
    { name: "an unconfigured timeout still needs a lower bound", code: SIGNED_WIRE_TIMEOUT_EXAMPLE, errors: [{ messageId: "constrainNonNegative" }] },
    {
      name: "wire durations need integer validation and other fields keep their bounds",
      code: "import { z } from 'zod'; const Settings = z.object({ eotTimeoutMs: z.number().nullish(), requestTimeoutMs: z.int().nullish(), limit: z.int() });",
      options: [{ signedDurationFields: ["eotTimeoutMs", "limit"] }],
      errors: [{ messageId: "constrainSignedInteger" }, { messageId: "constrainNonNegative" }, { messageId: "constrainInteger" }],
    },
    { name: "exclusive upper bounds above 100 still allow fractional percentages above 100", code: "import { z } from 'zod'; const S = z.object({ completionPercentage: z.number().min(0).lt(100.5), percent: z.number().min(0).lt(101) });", errors: [{ messageId: "constrainPercentage" }, { messageId: "constrainPercentage" }] },
    { name: "wrapped count and page size", code: "import z from 'zod'; const S = z.object({ rowCount: z.number().optional(), page_size: z.number().default(20) });", errors: [{ messageId: "constrainInteger" }, { messageId: "constrainInteger" }] },
    { name: "coerced measurement has no domain", code: "import { z } from 'zod/v3'; const S = z.object({ threshold: z.coerce.number().nullish() });", errors: [{ messageId: "numericDomain" }] },
    { name: "separately imported coercion factory", code: "import { object, coerce as convert } from 'zod'; const S = object({ threshold: convert.number().prefault(0) });", errors: [{ messageId: "numericDomain" }] },
    { name: "unbounded port and port missing upper bound", code: "import { z } from 'zod'; const S = z.object({ port: z.number(), httpPort: z.number().int().min(1) });", errors: [{ messageId: "constrainPort" }, { messageId: "constrainPort" }] },
    { name: "unbounded percentage", code: "import { z } from 'zod'; const S = z.object({ completionPercentage: z.number().min(0), percent: z.number() });", errors: [{ messageId: "constrainPercentage" }, { messageId: "constrainPercentage" }] },
    { name: "unbounded durations and timeouts", code: "import { z } from 'zod'; const S = z.object({ timeoutMs: z.number(), durationMs: z.number().nullish(), durationSeconds: z.number().nullable(), delayMs: z.number() });", errors: [{ messageId: "constrainNonNegative" }, { messageId: "constrainNonNegative" }, { messageId: "constrainNonNegative" }, { messageId: "constrainNonNegative" }] },
    { name: "unbounded elapsed seconds with prefixes", code: "import { z } from 'zod'; const S = z.object({ averageDurationSeconds: z.number().int(), average_duration_seconds: z.number().nullish() });", errors: [{ messageId: "constrainNonNegative" }, { messageId: "constrainNonNegative" }] },
    { name: "negative fractional elapsed seconds", code: "import { z } from 'zod'; const S = z.object({ averageDurationSeconds: z.number().gt(-1).nullish() });", errors: [{ messageId: "constrainNonNegative" }] },
    ...[
      ["unbounded integer", "import { z } from 'zod'; const S = z.object({ version: z.int() });"],
      ["unbounded integer check", "import { z } from 'zod'; const S = z.object({ limit: z.number().check(z.int('Whole number')) });"],
      ["fractional positive", "import { z } from 'zod'; const S = z.object({ limit: z.number().positive() });"],
      ["zero limit", "import { z } from 'zod'; const S = z.object({ limit: z.number().int().nonnegative() });"],
      ["zero page", "import { z } from 'zod'; const S = z.object({ page: z.number().int().nonnegative() });"],
      ["unbounded offset", "import { z } from 'zod'; const S = z.object({ offset: z.number() });"],
      ["unbounded maxRetries", "import { z } from 'zod'; const S = z.object({ maxRetries: z.number().max(5) });"],
      ["unbounded rowCount int", "import { z } from 'zod/v4'; const S = z.strictObject({ rowCount: z.int() });"],
      ["negative version", "import { z } from 'zod'; const S = z.object({ version: z.int().min(-1) });"],
      ["upper bound only", "import { z } from 'zod'; const S = z.object({ version: z.number().int().max(100) });"],
      ["default without validation", "import { z } from 'zod'; const S = z.strictObject({ version: z.number().default(1) });"],
      ["coercion needs domain", "import { z } from 'zod'; const S = z.object({ limit: z.coerce.number() });"],
      ["aliased provider", "import { z as schema } from 'zod'; const S = schema.object({ limit: schema.number() });"],
      ["named factory", "import { object, number } from 'zod'; const S = object({ limit: number() });"],
      ["quoted field", "import { z } from 'zod'; const S = z.object({ 'limit': z.number() });"],
      ["float32 limit field", "import { z } from 'zod'; const S = z.object({ limit: z.float32().positive() });"],
      ["float64 version field", "import { z } from 'zod'; const S = z.object({ version: z.float64().min(1) });"],
      ["standalone wrapped unbounded limit", "import { z } from 'zod/v4'; const S = z.strictObject({ limit: z.optional(z.int()) });"],
      ["extend shape unbounded limit", "import { z } from 'zod/v4'; const Base = z.object({ id: z.uuid() }); const S = Base.extend({ limit: z.number() });"],
      ["safeExtend shape wrapped unbounded page", "import { z } from 'zod/v4'; const Base = z.strictObject({ id: z.uuid() }); const S = Base.safeExtend({ page: z.nullish(z.int()) });"],
      ["nonoptional unbounded limit", "import { z } from 'zod/v4'; const S = z.strictObject({ limit: z.int().nonoptional() });"],
      ["stepped unbounded page", "import { z } from 'zod/v4'; const S = z.strictObject({ page: z.int().step(2) });"],
    ].map(([name, code]) => ({ name, code, errors: [{ messageId: "constrainInteger" as const }] })),
  ],
});
