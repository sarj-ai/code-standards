import rule from "../../src/rules/no-zod-presence-refinement.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "presenceRefinement" } as const;

ruleTester().run("no-zod-presence-refinement", rule, {
  valid: [
    "import { z } from 'zod';\nexport const StyleSchema = z.union([z.strictObject({ mood: z.enum(['calm']).optional(), voice: z.undefined().optional() }), z.strictObject({ mood: z.undefined().optional(), voice: z.enum(['soft']) })]);\n",
    "import { z } from 'zod';\nexport const RangeSchema = z.object({ low: z.number().optional(), high: z.number().optional() }).refine((range) => range.low === undefined || range.high === undefined || range.low <= range.high);\n",
    "import { z } from 'zod';\nexport const WindowSchema = z.object({ start: z.string(), end: z.string() }).refine((window) => window.start !== window.end);\n",
    "import { z } from 'zod';\nexport const DraftSchema = z.object({ removed: z.boolean(), ownerId: z.string() }).refine((draft) => draft.removed || draft.ownerId.length > 0);\n",
    "import { z } from 'zod';\nexport const CountSchema = z.object({ count: z.number().optional(), label: z.string() }).refine((value) => value.count === undefined || value.label !== undefined);\n",
    "import { z } from 'zod';\nexport const LimitSchema = z.object({ low: z.number().optional().default(0), high: z.number().optional() }).refine((limit) => limit.low === undefined || limit.high === undefined);\n",
    "import { z } from 'zod';\nexport const RequiredAfterNonoptionalSchema = z.object({ low: z.number().optional().nonoptional(), high: z.number().optional() }).refine((limit) => limit.low === undefined || limit.high === undefined);\n",
    "import { z } from 'zod/v4';\nexport const StandaloneNonoptionalSchema = z.object({ low: z.nonoptional(z.number().optional()), high: z.number().optional() }).refine((limit) => limit.low === undefined || limit.high === undefined);\n",
    "import { z } from 'zod';\nimport { Base } from './base';\nexport const LinkSchema = Base.refine((link) => !(link.url && link.path));\n",
    "import { z } from 'zod';\nexport const PairSchema = z.object({ first: z.string().optional(), second: z.string().optional() }).superRefine((pair, ctx) => { if (pair.first && pair.second) console.log(ctx); });\n",
    "import { z } from 'zod';\nexport const NamedSchema = z.object({ first: z.string().optional(), second: z.string().optional() }).refine(checkPair);\n",
    "import { z } from 'zod';\nexport const PatchSchema = z.object({ name: z.string().optional(), state: z.enum(['on', 'off']).optional() }).refine((input) => input.name !== undefined || input.state !== undefined, 'At least one change is required');\n",
    "import { z } from 'zod';\nexport const TrunksSchema = z.object({ inbound: z.string().nullable(), outbound: z.string().nullable() }).superRefine((value, ctx) => {\n  if (value.inbound === null && value.outbound === null) ctx.addIssue({ code: 'custom', message: 'Pick at least one' });\n});\n",
    "import { z } from 'zod';\nexport const LegsSchema = z.object({ inbound: z.string().nullable(), outbound: z.string().nullable() }).superRefine((value, ctx) => {\n  if (value.outbound !== null && value.outbound === value.inbound) ctx.addIssue({ code: 'custom', message: 'Different legs' });\n});\n",
    "import { z } from 'zod';\nexport const Tool = z.discriminatedUnion('slug', [z.object({ slug: z.literal('keypad'), size: z.number().optional(), least: z.number().optional() }).refine((pad) => pad.size === undefined || pad.least === undefined), z.object({ slug: z.literal('other') })]);\n",
    "import { z } from 'zod';\nexport const Keypad = z.object({ slug: z.literal('keypad'), size: z.number().optional(), least: z.number().optional() }).refine((pad) => pad.size === undefined || pad.least === undefined).refine((pad) => pad.slug.length > 0);\nexport const Tool = z.discriminatedUnion('slug', [Keypad, z.object({ slug: z.literal('other') })]);\n",
    "import { z } from 'zod/v4';\nconst Route = z.object({ slug: z.literal('route'), groupId: z.number().nullable(), userName: z.string().nullable() }).superRefine((route, ctx) => {\n  if (route.groupId !== null && route.userName !== null) ctx.addIssue({ code: 'custom', message: 'Pick one', path: ['userName'] });\n});\nexport const Input = z.discriminatedUnion('slug', [Route, z.object({ slug: z.literal('other') })]);\n",
    "import { z } from 'zod';\nexport const EarlyReturnSchema = z.object({ a: z.string().optional(), b: z.string().optional(), skip: z.boolean() }).superRefine((v, ctx) => {\n  if (v.skip) return;\n  if (v.a !== undefined && v.b !== undefined) ctx.addIssue({ code: 'custom', message: 'Pick one' });\n});\n",
    "import { z } from 'zod';\nexport const MutatedArraySchema = z.object({ a: z.number().optional(), b: z.number().optional(), extra: z.number() }).superRefine((v, ctx) => {\n  const fields = [v.a, v.b];\n  if (v.extra > 0) fields.push(v.extra);\n  if (fields.some((x) => x !== undefined) && fields.some((x) => x === undefined)) ctx.addIssue({ code: 'custom', message: 'Together' });\n});\n",
    "import { z } from 'zod';\nexport const AliasedEqualitySchema = z.object({ a: z.string().optional(), b: z.string().optional() }).refine((v) => {\n  const left = v.a;\n  const right = v.b;\n  return left === right;\n});\n",
    "import { z } from 'zod';\nexport const NullableArraySchema = z.object({ a: z.string().nullable().array(), b: z.string().nullable().array() }).refine((v) => !(v.a && v.b));\n",
    "import { z } from 'zod';\nexport const RequiredSchema = z.object({ a: z.string().optional(), b: z.string().optional() }).required().refine((v) => (v.a === undefined) === (v.b === undefined));\n",
    "import { z } from 'zod';\nconst op = 'array' as const;\nexport const ComputedWrapSchema = z.object({ a: z.string().nullable()[op](), b: z.string().nullable()[op]() }).refine((v) => !(v.a && v.b));\n",
    "import { z } from 'zod';\nexport const MaskedRequiredSchema = z.object({ a: z.string().optional(), b: z.string().optional() }).required({ a: true }).refine((v) => (v.a === undefined) === (v.b === undefined));\n",
  ],
  invalid: [
    {
      code: "import { z } from 'zod';\nexport const StyleSchema = z.strictObject({ mood: z.enum(['calm', 'bright']).optional(), voice: z.enum(['soft', 'loud']).optional() }).refine((style) => !(style.mood && style.voice), { message: 'Pick one' });\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nconst Ref = z.string();\nexport const QuerySchema = z.strictObject({ draftId: Ref.optional(), previewId: Ref.optional() }).refine((value) => !value.previewId || Boolean(value.draftId));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const NoticeSchema = z.object({ text: z.string().optional(), tone: z.enum(['good', 'bad']).optional() }).refine((data) => { if (data.tone) return !!data.text; if (data.text) return !!data.tone; return true; });\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nconst KeypadSchema = z.object({ size: z.number().optional(), least: z.number().optional(), most: z.number().optional(), slug: z.literal('keypad') });\nexport const Keypad = KeypadSchema.refine(({ size, least, most }) => size === undefined || (least === undefined && most === undefined));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const RouteSchema = z.object({ groupId: z.number().nullable(), userName: z.string().nullable() }).superRefine((route, ctx) => {\n  if (route.groupId !== null && route.userName !== null) {\n    ctx.addIssue({ code: 'custom', message: 'Pick one' });\n  }\n});\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const EnvSchema = z.object({ PREVIEW_URL: z.url().optional(), PREVIEW_KEY: z.string().min(1).optional(), PORT: z.coerce.number().default(80) }).superRefine((value, context) => {\n  if (Boolean(value.PREVIEW_URL) !== Boolean(value.PREVIEW_KEY)) {\n    context.addIssue({ code: 'custom', message: 'Configure both' });\n  }\n});\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod/v4';\nconst Base = z.strictObject({ id: z.uuid(), mood: z.enum(['calm', 'bright']).optional() });\nexport const ExtendedStyleSchema = Base.extend({ voice: z.enum(['soft', 'loud']).optional() }).readonly().refine((style) => !(style.mood && style.voice));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod/v4';\nexport const StandaloneWrappedSchema = z.strictObject({ mood: z.optional(z.enum(['calm', 'bright'])), voice: z.nullable(z.enum(['soft', 'loud'])) }).refine((style) => !(style.mood && style.voice));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod/v4';\nexport const LooseObjectSchema = z.object({ mood: z.enum(['calm', 'bright']).optional(), voice: z.enum(['soft', 'loud']).optional() }).loose().refine((style) => !(style.mood && style.voice));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nconst Keypad = z.object({ slug: z.literal('keypad'), size: z.number().optional(), least: z.number().optional() }).refine((pad) => pad.size === undefined || pad.least === undefined);\nexport const Tool = z.union([Keypad, z.object({ slug: z.literal('other') })]);\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const Tool = z.discriminatedUnion('slug', [z.object({ slug: z.literal('nested'), pad: z.object({ slug: z.literal('keypad'), size: z.number().optional(), least: z.number().optional() }).refine((pad) => pad.size === undefined || pad.least === undefined) }), z.object({ slug: z.literal('other') })]);\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nconst Base = z.strictObject({ id: z.string() });\nexport const TimedSampleSchema = Base.extend({ latencyMs: z.number().optional(), processingSec: z.number().optional(), attempts: z.number().optional() }).superRefine((sample, ctx) => {\n  const fields = [sample.latencyMs, sample.processingSec, sample.attempts];\n  if (fields.some((v) => v !== undefined) && fields.some((v) => v === undefined)) {\n    ctx.addIssue({ code: 'custom', message: 'Timing fields must appear together' });\n  }\n});\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const InlineArraySchema = z.object({ a: z.number().nullable(), b: z.number().nullable(), c: z.number().nullable() }).refine((v) => [v.a, v.b, v.c].every((x) => x !== null) || [v.a, v.b, v.c].every((x) => x === null));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const PatchSchema = z.object({ callerNumber: z.string().nullable(), trunkId: z.string().nullable(), label: z.string() }).partial().strict().refine((body) => (body.callerNumber === undefined) === (body.trunkId === undefined));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const NullableDefaultSchema = z.object({ a: z.string().nullable().default(null), b: z.string().nullable().default(null) }).refine((v) => (v.a === null) === (v.b === null));\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const LocalAliasSchema = z.object({ a: z.string().optional(), b: z.string().optional() }).refine((v) => {\n  const hasA = v.a !== undefined;\n  const hasB = v.b !== undefined;\n  return !(hasA && hasB);\n});\n",
      errors: [error],
    },
    {
      code: "import { z } from 'zod';\nexport const PartialMaskSchema = z.object({ a: z.string(), b: z.string(), id: z.string() }).partial({ a: true, b: true }).refine((v) => (v.a === undefined) === (v.b === undefined));\n",
      errors: [error],
    },
  ],
});
