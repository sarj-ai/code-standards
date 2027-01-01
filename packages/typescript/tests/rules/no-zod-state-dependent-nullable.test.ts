import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-zod-state-dependent-nullable.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const err = (tags: string, fields: string) => ({
  messageId: "stateDependentNullable",
  data: { tags, fields },
});

ruleTester().run(
  "no-zod-state-dependent-nullable",
  rule,
  withDefaults(
    { filename: "src/contracts.ts" },
    {
      valid: [
        {
          name: "discriminated union instead of flat schema",
          code:
            "import { z } from 'zod';\n" +
            "export const StatusSchema = z.discriminatedUnion('status', [\n" +
            "  z.strictObject({ status: z.literal('pending'), failureCode: z.null() }),\n" +
            "  z.strictObject({ status: z.literal('failed'), failureCode: z.enum(['timeout', 'conflict']) }),\n" +
            "]);\n",
        },
        {
          name: "presence-only relation between two optional fields without a tag (owned by no-zod-presence-refinement)",
          code:
            "import { z } from 'zod';\n" +
            "export const StyleSchema = z.strictObject({ mood: z.string().optional(), voice: z.string().optional() }).refine((s) => !(s.mood && s.voice));\n",
        },
        {
          name: "tag-only relation between two required fields without an absentable field",
          code:
            "import { z } from 'zod';\n" +
            "export const RequestSchema = z.strictObject({ method: z.enum(['GET', 'POST']), transport: z.enum(['header', 'body']) }).superRefine((v, ctx) => {\n" +
            "  if (v.method === 'GET' && v.transport === 'body') ctx.addIssue({ code: 'custom', message: 'GET has no body' });\n" +
            "});\n",
        },
        {
          name: "value check on an optional string field is not a presence check",
          code:
            "import { z } from 'zod';\n" +
            "export const ConfigSchema = z.strictObject({ mode: z.enum(['a', 'b']), label: z.string().optional() }).refine((v) => v.mode !== 'a' || v.label === 'special');\n",
        },
        {
          name: "numeric comparison guarded by null check without a tag",
          code:
            "import { z } from 'zod';\n" +
            "export const RangeSchema = z.strictObject({ min: z.number().nullable(), max: z.number().nullable() }).refine((v) => v.min === null || v.max === null || v.min <= v.max);\n",
        },
        {
          name: "optional field with default is not absentable",
          code:
            "import { z } from 'zod';\n" +
            "export const OptsSchema = z.strictObject({ mode: z.enum(['a', 'b']), tag: z.string().optional().default('x') }).refine((v) => v.mode === 'a' || v.tag !== undefined);\n",
        },
        {
          name: "helper call inside refinement stays silent",
          code:
            "import { z } from 'zod';\n" +
            "declare function isValid(x: string): boolean;\n" +
            "export const VoiceSchema = z.strictObject({ provider: z.string(), voiceId: z.string().nullable() }).refine((v) => v.provider !== 'custom' || (v.voiceId !== null && isValid(v.voiceId)));\n",
        },
        {
          name: "conjunction with runtime value check in superRefine stays silent",
          code:
            "import { z } from 'zod';\n" +
            "export const CheckSchema = z.strictObject({ status: z.enum(['ok', 'bad']), score: z.number().nullable() }).superRefine((v, ctx) => {\n" +
            "  if (v.status === 'ok' && v.score !== null && v.score < 0.5) ctx.addIssue({ code: 'custom', message: 'Low score' });\n" +
            "});\n",
        },
        {
          name: "tautological tag check stays silent",
          code:
            "import { z } from 'zod';\n" +
            "export const TautSchema = z.strictObject({ status: z.enum(['a', 'b']), code: z.string().nullable() }).refine((v) => (v.status === 'a' || v.status !== 'a') && v.code !== null);\n",
        },
        {
          name: "option of same-file discriminatedUnion is excluded",
          code:
            "import { z } from 'zod';\n" +
            "const Option = z.strictObject({ kind: z.literal('x'), sub: z.enum(['a', 'b']), code: z.string().nullable() }).refine((v) => v.sub !== 'a' || v.code !== null);\n" +
            "export const Union = z.discriminatedUnion('kind', [Option, z.strictObject({ kind: z.literal('y') })]);\n",
        },
        {
          name: "non-object schema refinement is ignored",
          code:
            "import { z } from 'zod';\n" +
            "export const TextSchema = z.string().refine((v) => v !== 'bad' && v !== null);\n",
        },
        {
          name: "nullable boolean value comparison is not a presence check",
          code:
            "import { z } from 'zod';\n" +
            "export const FlagSchema = z.object({ status: z.enum(['a', 'b']), flag: z.boolean().nullable() }).refine((v) => v.status !== 'a' || v.flag === false);\n",
        },
        {
          name: "bare truthiness on an optional boolean is not a presence check",
          code:
            "import { z } from 'zod';\n" +
            "export const TierSchema = z.object({ tier: z.enum(['free', 'pro']), enableAi: z.boolean().optional() }).refine((v) => v.tier !== 'free' || !v.enableAi);\n",
        },
        {
          name: "superRefine after an early return guard is conditional on the guard",
          code:
            "import { z } from 'zod';\n" +
            "export const GuardedSchema = z.object({ status: z.enum(['ok', 'failed']), failureCode: z.string().nullable(), score: z.number() }).superRefine((v, ctx) => {\n" +
            "  if (v.score > 0.5) return;\n" +
            "  if (v.status === 'failed' && v.failureCode === null) ctx.addIssue({ code: 'custom', message: 'missing code' });\n" +
            "});\n",
        },
        {
          name: "tautological some/every array presence disjunction stays silent",
          code:
            "import { z } from 'zod';\n" +
            "export const TautArraySchema = z.object({ status: z.enum(['a', 'b']), x: z.number().nullable(), y: z.number().nullable() }).superRefine((v, ctx) => {\n" +
            "  const xs = [v.x, v.y];\n" +
            "  if (v.status === 'a' && (xs.some((t) => t != null) || xs.every((t) => t == null))) ctx.addIssue({ code: 'custom', message: 'always' });\n" +
            "});\n",
        },
        {
          name: "unsatisfiable mixed direct and array presence stays silent",
          code:
            "import { z } from 'zod';\n" +
            "export const ContradictoryArraySchema = z.object({ status: z.enum(['a', 'b']), x: z.number().nullable(), y: z.number().nullable() }).superRefine((v, ctx) => {\n" +
            "  if (v.status === 'a' && v.x === null && v.y === null && [v.x, v.y].some((t) => t != null)) ctx.addIssue({ code: 'custom', message: 'impossible' });\n" +
            "});\n",
        },
        {
          name: "singleton literal tag field stays silent",
          code:
            "import { z } from 'zod';\n" +
            "export const SingletonTagSchema = z.object({ kind: z.literal('only'), code: z.string().nullable() }).refine((v) => v.kind === 'only' && v.code !== null);\n",
        },
        {
          name: "value equality between aliased optional strings is not a presence biconditional",
          code:
            "import { z } from 'zod';\n" +
            "export const AliasCompareSchema = z.object({ mode: z.enum(['a', 'b']), label: z.string().optional(), other: z.string().optional() }).refine((v) => {\n" +
            "  const a = v.label;\n" +
            "  const b = v.other;\n" +
            "  return v.mode !== 'a' || a === b;\n" +
            "});\n",
        },
        {
          name: "value equality between logical fallback strings is not a presence biconditional",
          code:
            "import { z } from 'zod';\n" +
            "export const FallbackCompareSchema = z.object({ mode: z.enum(['a', 'b']), a: z.string().optional(), b: z.string().optional(), c: z.string().optional(), d: z.string().optional() }).refine((v) => v.mode !== 'a' || (v.a || v.b) === (v.c || v.d));\n",
        },
        {
          name: "array truthiness check on optional booleans is not a presence check",
          code:
            "import { z } from 'zod';\n" +
            "export const BoolArraySchema = z.object({ tier: z.enum(['free', 'pro']), enableAi: z.boolean().optional(), enableSso: z.boolean().optional() }).refine((v) => v.tier !== 'free' || [v.enableAi, v.enableSso].every((f) => !f));\n",
        },
        {
          name: "transformed optional field is not classified by its pre-transform input shape",
          code:
            "import { z } from 'zod';\n" +
            "export const TransformedFlagSchema = z.object({ tier: z.enum(['free', 'pro']), flag: z.boolean().optional().transform((b) => b ?? false) }).refine((v) => v.tier !== 'free' || !v.flag);\n",
        },
        {
          name: "union via .or() stops classification before inner optional",
          code:
            "import { z } from 'zod';\n" +
            "export const UnionFlagSchema = z.object({ tier: z.enum(['free', 'pro']), enableAi: z.boolean().optional().or(z.null()) }).refine((v) => v.tier !== 'free' || !v.enableAi);\n",
        },
        {
          name: "array of nullable elements is not itself absentable",
          code:
            "import { z } from 'zod';\n" +
            "export const ArrayFieldSchema = z.object({ mode: z.enum(['a', 'b']), items: z.string().nullable().array() }).refine((v) => v.mode !== 'a' || v.items !== null);\n",
        },
        {
          name: "branded optional boolean keeps boolean classification",
          code:
            "import { z } from 'zod';\n" +
            "export const BrandedBoolSchema = z.object({ tier: z.enum(['free', 'pro']), enableAi: z.boolean().brand<'Flag'>().optional() }).refine((v) => v.tier !== 'free' || !v.enableAi);\n",
        },
        {
          name: "same-file const alias for boolean field keeps boolean classification",
          code:
            "import { z } from 'zod';\n" +
            "const FlagSchema = z.boolean();\n" +
            "export const AliasedBoolSchema = z.object({ tier: z.enum(['free', 'pro']), enableAi: FlagSchema.optional() }).refine((v) => v.tier !== 'free' || !v.enableAi);\n",
        },
        {
          name: "truthiness on optional falsy literal is not a presence check",
          code:
            "import { z } from 'zod';\n" +
            "export const FalsyLiteralSchema = z.object({ tier: z.enum(['free', 'pro']), zero: z.literal(0, { error: 'must be 0' }).optional() }).refine((v) => v.tier !== 'free' || !v.zero);\n",
        },
        {
          name: "unwrapped optional field is not classified as absentable",
          code:
            "import { z } from 'zod';\n" +
            "const OptFlag = z.boolean().optional();\n" +
            "export const UnwrappedSchema = z.object({ tier: z.enum(['free', 'pro']), enableAi: OptFlag.unwrap() }).refine((v) => v.tier !== 'free' || !v.enableAi);\n",
        },
        {
          name: "truthiness on optional number or imported schema is not a pure presence check",
          code:
            "import { z } from 'zod';\n" +
            "import { FlagSchema } from './flags';\n" +
            "export const DiscountSchema = z.object({ tier: z.enum(['free', 'pro']), discount: z.number().optional(), flag: FlagSchema.optional() }).refine((v) => v.tier !== 'free' || (!v.discount && !v.flag));\n",
        },
        {
          name: "2-argument singleton literal tag is not reported",
          code:
            "import { z } from 'zod';\n" +
            "export const SingletonSchema = z.object({ kind: z.literal('only', { error: 'must be only' }), code: z.string().nullable() }).refine((v) => v.kind === 'only' && v.code !== null);\n",
        },
        {
          name: "exhaustive enum covering every member identically is not reported",
          code:
            "import { z } from 'zod';\n" +
            "export const ExhaustiveEnumSchema = z.object({ role: z.enum(['admin', 'member']), orgId: z.string().nullable() }).refine((v) => (v.role === 'admin' || v.role === 'member') && v.orgId !== null);\n",
        },
        {
          name: "mutated local field array in superRefine is not cached",
          code:
            "import { z } from 'zod';\n" +
            "export const MutatedArraySchema = z.object({ status: z.enum(['a', 'b']), x: z.number().nullable(), extra: z.number() }).superRefine((v, ctx) => {\n" +
            "  const xs = [v.x];\n" +
            "  if (v.extra > 0) xs.push(v.extra);\n" +
            "  if (v.status === 'a' && xs.every((t) => t === null)) ctx.addIssue({ code: 'custom', message: 'need value' });\n" +
            "});\n",
        },
        {
          name: "computed member call stops wrapper traversal safely",
          code:
            "import { z } from 'zod';\n" +
            "const op = 'array' as const;\n" +
            "export const ComputedWrapSchema = z.object({ mode: z.enum(['a', 'b']), items: z.string().nullable()[op]() }).refine((v) => v.mode !== 'a' || v.items !== null);\n",
        },
        {
          name: "standalone z.catch clears truthy literal assumption",
          code:
            "import { z } from 'zod';\n" +
            "export const StandaloneCatchSchema = z.object({ tier: z.enum(['free', 'pro']), tag: z.catch(z.literal('a'), '' as unknown as 'a').optional() }).refine((v) => v.tier !== 'free' || !v.tag);\n",
        },
        {
          name: "required mask clears optionality on non-nullable field",
          code:
            "import { z } from 'zod';\n" +
            "export const ReqSchema = z.object({ mode: z.enum(['a', 'b']), code: z.string().optional() }).required({ code: true }).refine((v) => v.mode === 'a' ? v.code !== undefined : v.code === undefined);\n",
        },
        {
          name: "conditional RHS with dynamic helper branch stays silent",
          code:
            "import { z } from 'zod';\n" +
            "declare function fallbackBasis(): string;\n" +
            "export const DynamicCondSchema = z.strictObject({ source: z.enum(['live', 'batch']), startMs: z.number().nullable(), basis: z.enum(['unanchored', 'live_est', 'batch_rel']) }).refine((c) => c.startMs === null ? c.basis === 'unanchored' : c.basis === (c.source === 'live' ? 'live_est' : fallbackBasis()));\n",
        },
        {
          name: "opaque partial mask stays silent",
          code:
            "import { z } from 'zod';\n" +
            "declare const mask: { code: true };\n" +
            "export const OpaquePartialSchema = z.object({ mode: z.enum(['a', 'b']), code: z.string() }).partial(mask).refine((v) => v.mode === 'a' ? v.code !== undefined : v.code === undefined);\n",
        },
        {
          name: "unmasked partial makes tag optional so schema stays silent",
          code:
            "import { z } from 'zod';\n" +
            "export const AllPartialSchema = z.object({ mode: z.enum(['a', 'b']), detail: z.string() }).partial().refine((v) => v.mode === 'a' ? v.detail !== undefined : v.detail === undefined);\n",
        },
        {
          name: "test files are excluded",
          filename: "src/contracts.test.ts",
          code:
            "import { z } from 'zod';\n" +
            "export const StatusSchema = z.strictObject({ status: z.enum(['ok', 'failed']), code: z.string().nullable() }).refine((v) => v.status === 'failed' ? v.code !== null : v.code === null);\n",
        },
      ],
      invalid: [
        {
          name: "ternary coupling status literal to nullable field",
          code:
            "import { z } from 'zod';\n" +
            "export const StatusSchema = z.strictObject({ status: z.enum(['pending', 'failed']), failureCode: z.string().nullable() }).refine((v) => v.status === 'failed' ? v.failureCode !== null : v.failureCode === null);\n",
          errors: [err("`status`", "`failureCode`")],
        },
        {
          name: "mixed conjunction in refine extracts pure tag-presence conjunct",
          code:
            "import { z } from 'zod';\n" +
            "export const DatasetSchema = z.strictObject({ count: z.number(), status: z.enum(['ok', 'failed']), failureCode: z.string().nullable() }).refine((v) => v.count <= 100 && (v.status === 'failed' ? v.failureCode !== null : v.failureCode === null));\n",
          errors: [err("`status`", "`failureCode`")],
        },
        {
          name: "biconditional between enum tag and nullable field",
          code:
            "import { z } from 'zod';\n" +
            "export const CellSchema = z.object({ fit: z.enum(['strong', 'none']), readiness: z.string().nullable() }).refine((c) => (c.fit === 'none') === (c.readiness === null));\n",
          errors: [err("`fit`", "`readiness`")],
        },
        {
          name: "implication with nullish field",
          code:
            "import { z } from 'zod';\n" +
            "export const ReplySchema = z.object({ kind: z.enum(['reply', 'scenario']), scenario: z.string().nullish() }).refine((r) => r.kind !== 'scenario' || (r.scenario !== null && r.scenario !== undefined));\n",
          errors: [err("`kind`", "`scenario`")],
        },
        {
          name: "open string tag field coupled to nullable field",
          code:
            "import { z } from 'zod';\n" +
            "export const VoiceSchema = z.strictObject({ provider: z.string(), voiceId: z.string().nullable() }).refine((v) => v.provider === 'custom' || v.voiceId === null);\n",
          errors: [err("`provider`", "`voiceId`")],
        },
        {
          name: "boolean tag field coupled to nullable field",
          code:
            "import { z } from 'zod';\n" +
            "export const ToolSchema = z.strictObject({ offerInCall: z.boolean(), followUp: z.string().nullable() }).refine((d) => d.offerInCall || d.followUp !== null);\n",
          errors: [err("`offerInCall`", "`followUp`")],
        },
        {
          name: "superRefine with local const presence aliases and includes array",
          code:
            "import { z } from 'zod';\n" +
            "export const CredSchema = z.object({ status: z.enum(['pending', 'active', 'revoked']), activatedAt: z.string().nullable(), revokedAt: z.string().nullable() }).strict().superRefine((c, ctx) => {\n" +
            "  const activated = c.activatedAt !== null;\n" +
            "  const revoked = c.revokedAt !== null;\n" +
            "  const valid = (c.status === 'pending' && !activated && !revoked) || (['active'].includes(c.status) && activated && !revoked) || (c.status === 'revoked' && activated && revoked);\n" +
            "  if (!valid) { ctx.addIssue({ code: 'custom', message: 'bad lifecycle' }); }\n" +
            "});\n",
          errors: [err("`status`", "`activatedAt`, `revokedAt`")],
        },
        {
          name: "superRefine with distributed OR disjuncts under tag guard",
          code:
            "import { z } from 'zod';\n" +
            "export const CheckResultSchema = z.strictObject({ status: z.enum(['accepted', 'failed']), binding: z.strictObject({ id: z.string() }).nullable(), score: z.number().nullable() }).superRefine((r, ctx) => {\n" +
            "  if (r.status === 'accepted' && (!r.binding || (r.score !== null && r.score < 0))) {\n" +
            "    ctx.addIssue({ code: 'custom', message: 'Accepted requires binding' });\n" +
            "  }\n" +
            "});\n",
          errors: [err("`status`", "`binding`")],
        },
        {
          name: "superRefine with array of nullish fields checked via some",
          code:
            "import { z } from 'zod';\n" +
            "export const BoardEntrySchema = z.object({ status: z.enum(['measured', 'estimated']), quality: z.number().nullish(), latency: z.number().nullish() }).superRefine((e, ctx) => {\n" +
            "  const measured = [e.quality, e.latency];\n" +
            "  if (e.status !== 'measured' && measured.some((v) => v != null)) {\n" +
            "    ctx.addIssue({ code: 'custom', message: 'Unmeasured cannot carry evidence' });\n" +
            "  }\n" +
            "});\n",
          errors: [err("`status`", "`quality`, `latency`")],
        },
        {
          name: "chained refine on same-file const base schema narrowing to one variant",
          code:
            "import { z } from 'zod/v4';\n" +
            "const BaseSchema = z.strictObject({ status: z.enum(['pending', 'active']), activatedAt: z.string().nullable() });\n" +
            "export const ActiveSchema = BaseSchema.refine((c) => c.status === 'active' && c.activatedAt !== null);\n",
          errors: [err("`status`", "`activatedAt`")],
        },
        {
          name: "optional literal field tested by exact literal equality alongside absentable field",
          code:
            "import { z } from 'zod';\n" +
            "export const ProfileSchema = z.strictObject({ checker: z.string(), policy: z.literal('v1').optional(), maxRate: z.number().optional() }).refine((p) => p.checker === 'c1' ? p.policy === 'v1' && p.maxRate === undefined : p.policy === undefined && p.maxRate !== undefined);\n",
          errors: [err("`checker`", "`policy`, `maxRate`")],
        },
        {
          name: "ternary pairing some(present) and every(absent) on array of nullable fields",
          code:
            "import { z } from 'zod';\n" +
            "export const MetricsSchema = z.object({ status: z.enum(['active', 'idle']), a: z.number().nullable(), b: z.number().nullable() }).refine((v) => {\n" +
            "  const xs = [v.a, v.b];\n" +
            "  return v.status === 'active' ? xs.some((x) => x != null) : xs.every((x) => x == null);\n" +
            "});\n",
          errors: [err("`status`", "`a`, `b`")],
        },
        {
          name: "conditional RHS on tag equality couples timing basis and source to nullable start offset",
          code:
            "import { z } from 'zod';\n" +
            "export const TimingCandidateSchema = z.strictObject({ source: z.enum(['live', 'batch']), startMs: z.number().nullable(), basis: z.enum(['unanchored', 'live_est', 'batch_rel']) }).refine((c) => c.startMs === null ? c.basis === 'unanchored' : c.basis === (c.source === 'live' ? 'live_est' : 'batch_rel'));\n",
          errors: [err("`basis`, `source`", "`startMs`")],
        },
        {
          name: "symmetric conditional LHS on tag equality is reported",
          code:
            "import { z } from 'zod';\n" +
            "export const SymmetricCondSchema = z.strictObject({ source: z.enum(['live', 'batch']), startMs: z.number().nullable(), basis: z.enum(['unanchored', 'live_est', 'batch_rel']) }).refine((c) => c.startMs === null ? c.basis === 'unanchored' : (c.source === 'live' ? 'live_est' : 'batch_rel') === c.basis);\n",
          errors: [err("`basis`, `source`", "`startMs`")],
        },
        {
          name: "nullable field with default(null) remains nullable after parsing",
          code:
            "import { z } from 'zod';\n" +
            "export const DefaultNullSchema = z.object({ enabled: z.boolean().default(true), fallback: z.string().nullable().default(null) }).refine((v) => v.enabled || v.fallback !== null);\n",
          errors: [err("`enabled`", "`fallback`")],
        },
        {
          name: "nullable field with non-null default still allows null input",
          code:
            "import { z } from 'zod';\n" +
            "export const NullableDefaultValSchema = z.object({ mode: z.enum(['auto', 'manual']), target: z.string().nullable().default('primary') }).refine((v) => v.mode === 'auto' ? v.target === null : v.target !== null);\n",
          errors: [err("`mode`", "`target`")],
        },
        {
          name: "partial mask makes targeted field optional while tag stays required",
          code:
            "import { z } from 'zod';\n" +
            "export const PartialMaskSchema = z.object({ mode: z.enum(['a', 'b']), detail: z.string() }).partial({ detail: true }).refine((v) => v.mode === 'a' ? v.detail !== undefined : v.detail === undefined);\n",
          errors: [err("`mode`", "`detail`")],
        },
        {
          name: "required mask on nullish field still preserves nullability",
          code:
            "import { z } from 'zod';\n" +
            "export const RequiredNullishSchema = z.object({ mode: z.enum(['a', 'b']), code: z.string().nullish() }).required({ code: true }).refine((v) => v.mode === 'a' ? v.code !== null : v.code === null);\n",
          errors: [err("`mode`", "`code`")],
        },
        {
          name: "nullable or optional field followed by catch still allows null or undefined",
          code:
            "import { z } from 'zod';\n" +
            "export const CatchNullableSchema = z.object({ mode: z.enum(['a', 'b']), code: z.string().nullable().catch('fallback') }).refine((v) => v.mode === 'a' ? v.code !== null : v.code === null);\n",
          errors: [err("`mode`", "`code`")],
        },
      ],
    },
  ),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-zod-state-dependent-nullable"])).resolves.toBeGreaterThan(0);
});
