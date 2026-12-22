// vitest: shared-module-graph
import rule from "../../src/rules/require-request-schema-length-bounds.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("require-request-schema-length-bounds", rule, {
  valid: [
    "import { z } from 'zod';\nexport const CreateProjectRequestSchema = z.strictObject({ name: z.string().min(1).max(120), tags: z.array(z.string().max(32)).max(20) });\n",
    {
      name: "fixed-format and named schemas",
      code: "import { z } from 'zod'; export const InviteInputSchema = z.object({ id: z.uuid(), email: z.email(), role: z.enum(['admin', 'member']), orgId: OrgIdSchema, createdAt: z.iso.datetime(), code: z.string().length(6) });",
    },
    {
      name: "response and error body schemas are excluded",
      code: "import { z } from 'zod'; export const ProjectResponseSchema = z.object({ name: z.string(), items: z.array(z.string()) }); export const ApiErrorBodySchema = z.object({ message: z.string() });",
    },
    {
      name: "failure body and receipt request schemas are excluded",
      code: "import { z } from 'zod'; export const CreationFailureBodySchema = z.object({ detail: z.object({ message: z.string() }) }); export const DeliveryReceiptRequestSchema = z.object({ recipient: z.string() });",
    },
    {
      name: "payload and command schemas excluded without explicit boundary",
      code: "import { z } from 'zod'; export const WebhookPayloadSchema = z.object({ eventType: z.string(), data: z.array(z.string()) }); export const QueuePayloadSchema = z.strictObject({ text: z.string().min(1) }); export const SendNoticeCommandSchema = z.strictObject({ text: z.string().min(1) });",
    },
    {
      name: "internal domain model and generic CLI CommandSchema excluded",
      code: "import { z } from 'zod'; export const ProjectRecordSchema = z.object({ title: z.string(), labels: z.array(z.string()) }); export const CommandSchema = z.object({ summary: z.string(), options: z.array(z.string()) });",
    },
    {
      name: "looseObject and .loose() excluded on name-only heuristic",
      code: "import { z } from 'zod'; export const ExternalInputSchema = z.looseObject({ name: z.string() }); export const WireBodySchema = z.object({ text: z.string() }).loose(); export const PassthroughBodySchema = z.object({ text: z.string() }).passthrough();",
    },
    {
      name: "catch block error parsing excluded in server action and route files",
      filename: "src/actions/profile.ts",
      code: "'use server';\nimport { z } from 'zod';\nexport async function saveProfile(id: string) { try { await updateUpstream(id); } catch (error) { const refusal = z.object({ detail: z.string() }).safeParse(error); return refusal.success ? refusal.data.detail : 'failed'; } }",
    },
    {
      name: "catch block error parsing excluded in route file",
      filename: "src/app/api/profile/route.ts",
      code: "import { z } from 'zod';\nconst ErrorDetailSchema = z.object({ detail: z.string() });\nexport async function POST(req: Request) { try { await handle(req); } catch (err) { return Response.json(ErrorDetailSchema.safeParse(err)); } }",
    },
    {
      name: "upstream fetch response parsing excluded in route file",
      filename: "src/app/api/judge/route.ts",
      code: "import { z } from 'zod';\nconst UpstreamVerdictSchema = z.object({ summary: z.string(), issues: z.array(z.string()) });\nexport async function POST(req: Request) { const input = z.object({ prompt: z.string().max(1000) }).parse(await req.json()); const res = await fetch('https://example.invalid/judge', { body: JSON.stringify(input) }); const raw = await res.json(); return Response.json(UpstreamVerdictSchema.parse(raw)); }",
    },
    {
      name: "bounded array elements and wrapper factories accepted",
      code: "import { z } from 'zod'; export const CreateTagRequestSchema = z.strictObject({ tags: z.array(z.string().max(32)).max(20), note: z.optional(z.string().max(200)), label: z.nullable(z.string().max(64)), extra: z.readonly(z.array(z.string().max(16)).max(10)) });",
    },
    {
      name: "bounded chained .array() on non-string schemas and Zod v4 .check(z.maxLength/z.length)",
      code: "import { z } from 'zod'; const Base = z.object({ id: z.uuid() }); export const CheckedInputSchema = Base.safeExtend({ note: z.string().check(z.maxLength(200)), code: z.string().check(z.length(6)), counts: z.int().array().max(10), roles: z.enum(['a', 'b']).array().check(z.maxLength(5)), items: z.object({ name: z.string().max(40) }).array().max(20) });",
    },
    {
      name: "bounded standalone v4 wrappers and standalone parse in route",
      filename: "src/app/api/bounded/route.ts",
      code: "import { z, parse } from 'zod'; const Body = z.object({ note: z.nonoptional(z.string().max(120)), label: z.prefault(z.string().max(40), 'a'), fallback: z.catch(z.string().max(40), 'b') }); export async function POST(req: Request) { return Response.json(parse(Body, await req.json())); }",
    },
    {
      name: "named field schemas that are bounded, branded, bounded at the field, imported, reassignable, or objects",
      code: "import { z } from 'zod'; import { NoteSchema } from './note'; const NameSchema = z.string().min(1).max(80); const IdSchema = z.string().min(1).brand<'Id'>(); const TextSchema = z.string().min(1); const TagsSchema = z.array(NameSchema).max(5); let LooseSchema = z.string(); const OwnerSchema = z.object({ bio: z.string() }); export const SaveInputSchema = z.object({ name: NameSchema.optional(), id: IdSchema, text: TextSchema.max(20), tags: TagsSchema, note: NoteSchema, loose: LooseSchema, owner: OwnerSchema });",
    },
    {
      name: "non-Zod file abstains cleanly",
      code: "export const CreateRequestSchema = { name: 'unbounded' };",
    },
    {
      name: "test file excluded",
      filename: "tests/schema.test.ts",
      code: "import { z } from 'zod'; export const CreateRequestSchema = z.object({ name: z.string() });",
    },
  ],
  invalid: [
    {
      name: "named field schemas declared in the same file without a bound",
      code: "import { z } from 'zod'; const NonEmptyStringSchema = z.string().min(1); const AliasSchema = NonEmptyStringSchema; const TagsSchema = z.array(z.string().max(8)); export const SaveInputSchema = z.object({ id: NonEmptyStringSchema, alias: AliasSchema.optional(), names: z.array(NonEmptyStringSchema).max(5), tags: TagsSchema.nullable(), ids: NonEmptyStringSchema.array().max(5), note: z.optional(NonEmptyStringSchema) });",
      errors: [
        { messageId: "unboundedString", data: { field: "id" } },
        { messageId: "unboundedString", data: { field: "alias" } },
        { messageId: "unboundedString", data: { field: "names" } },
        { messageId: "unboundedArray", data: { field: "tags" } },
        { messageId: "unboundedString", data: { field: "ids" } },
        { messageId: "unboundedString", data: { field: "note" } },
      ],
    },
    {
      name: "unbounded string and array in RequestSchema",
      code: "import { z } from 'zod';\nexport const CreateProjectRequestSchema = z.strictObject({ name: z.string().min(1), tags: z.array(z.string().max(32)) });\n",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedArray" }],
    },
    {
      name: "unbounded string in InputSchema and QuerySchema",
      code: "import { z } from 'zod'; export const SearchQuerySchema = z.object({ q: z.string().optional() }); export const UpdateInputSchema = z.object({ ids: z.string().max(36).array() });",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedArray" }],
    },
    {
      name: "chained named inbound schemas with refine, strict, meta, and extend",
      code: "import { z } from 'zod'; const BaseSchema = z.object({ id: z.string().max(36) }); export const UpdateProviderInputSchema = z.object({ providerName: z.string().min(1).optional() }).refine((v) => v.providerName !== undefined); export const StrictMetaBodySchema = z.object({ title: z.string() }).strict().meta({ id: 'body' }); export const ExtendedRequestSchema = BaseSchema.extend({ note: z.string() });",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedString" }, { messageId: "unboundedString" }],
    },
    {
      name: "bounded array with unbounded string element and unbounded array of unbounded strings",
      code: "import { z } from 'zod'; export const InviteRequestSchema = z.strictObject({ tags: z.array(z.string().min(1)).max(20), rawTags: z.array(z.string()) });",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedArray" }, { messageId: "unboundedString" }],
    },
    {
      name: "nested unbounded array inside bounded array",
      code: "import { z } from 'zod'; export const MatrixRequestSchema = z.object({ matrix: z.array(z.array(z.string().max(10))).max(5) });",
      errors: [{ messageId: "unboundedArray" }],
    },
    {
      name: "standalone wrapper factories around unbounded strings and arrays",
      code: "import { z } from 'zod'; export const WrapperInputSchema = z.object({ note: z.optional(z.string()), items: z.nullable(z.array(z.string().max(10))), tag: z.nullish(z.string()), labels: z.readonly(z.array(z.string().max(8))) });",
      errors: [
        { messageId: "unboundedString" },
        { messageId: "unboundedArray" },
        { messageId: "unboundedString" },
        { messageId: "unboundedArray" },
      ],
    },
    {
      name: "zValidator request schema",
      code: "import { z } from 'zod'; const Body = z.object({ title: z.string() }); app.post('/items', zValidator('json', Body), handler);",
      errors: [{ messageId: "unboundedString" }],
    },
    {
      name: "OpenAPI request query and body schema",
      code: "import { z } from 'zod'; const Query = z.object({ search: z.string() }); const Body = z.object({ tags: z.array(z.string().max(16)) }); createRoute({ request: { query: Query, body: { content: { 'application/json': { schema: Body } } } } });",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedArray" }],
    },
    {
      name: "inline parse in route file",
      filename: "src/app/api/items/route.ts",
      code: "import { z } from 'zod'; export async function POST(req: Request) { const data = z.object({ note: z.string() }).parse(await req.json()); return data; }",
      errors: [{ messageId: "unboundedString" }],
    },
    {
      name: "module-level schema parsed from req.json and req.formData in route file",
      filename: "src/app/api/vote/route.ts",
      code: "import { z } from 'zod'; const VotePayload = z.object({ assignmentId: z.string().trim().min(1) }); const FormInput = z.object({ comment: z.string() }); export async function POST(req: Request) { const parsed = VotePayload.safeParse(await req.json().catch(() => null)); return Response.json(parsed); } export async function PUT(req: Request) { const fd = await req.formData(); return Response.json(FormInput.parse({ comment: fd.get('comment') })); }",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedString" }],
    },
    {
      name: "inline parse in server action file",
      filename: "src/actions/items.ts",
      code: "'use server';\nimport { z } from 'zod'; export async function save(raw: unknown) { return z.object({ items: z.array(z.string().max(10)) }).safeParse(raw); }",
      errors: [{ messageId: "unboundedArray" }],
    },
    {
      name: "module-level non-Request schema parsed from server action parameter",
      filename: "src/actions/invite.ts",
      code: "'use server';\nimport { z } from 'zod'; const InviteMembers = z.object({ emails: z.array(z.string()).min(1).max(50), organizationId: z.string().min(1) }); export async function inviteMembers(input: unknown) { const parsed = InviteMembers.parse(input); return parsed; }",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedString" }],
    },
    {
      name: "discriminatedUnion and union at explicit zValidator and route boundaries",
      filename: "src/app/api/events/route.ts",
      code: "import { z } from 'zod'; const Alpha = z.object({ kind: z.literal('a'), note: z.string() }); const Beta = z.object({ kind: z.literal('b'), tags: z.array(z.string().max(16)) }); const Discriminated = z.discriminatedUnion('kind', [Alpha, Beta]); const Unioned = z.union([z.object({ text: z.string() }), z.object({ count: z.number() })]); app.post('/a', zValidator('json', Discriminated), handler); export async function POST(req: Request) { return Response.json(Unioned.parse(await req.json())); }",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedArray" }, { messageId: "unboundedString" }],
    },
    {
      name: "safeExtend, .spa(), and chained .array() on non-string and inline object schemas",
      filename: "src/app/api/items/route.ts",
      code: "import { z } from 'zod'; const Base = z.object({ id: z.uuid() }); export const ExtendedInputSchema = Base.safeExtend({ note: z.string(), counts: z.int().array(), items: z.object({ label: z.string().max(30) }).safeExtend({ extra: z.string() }).array(), matrix: z.array(z.string().max(10)).max(5).array() }); const Body = z.object({ raw: z.string() }); export async function POST(req: Request) { return Response.json(await Body.spa(await req.json())); }",
      errors: [
        { messageId: "unboundedString" },
        { messageId: "unboundedArray" },
        { messageId: "unboundedArray" },
        { messageId: "unboundedString" },
        { messageId: "unboundedArray" },
        { messageId: "unboundedString" },
      ],
    },
    {
      name: "standalone Zod v4 parse in route and server action, xor union, and nonoptional/prefault/catch wrappers",
      filename: "src/app/api/standalone/route.ts",
      code: "import { z, parse, safeParse } from 'zod'; const Exclusive = z.xor([z.object({ note: z.string() }), z.object({ tags: z.array(z.string().max(8)) })]); const Wrapped = z.object({ label: z.nonoptional(z.string()), title: z.prefault(z.string(), 'x'), backup: z.catch(z.array(z.string().max(8)), []) }); export async function POST(req: Request) { return Response.json(parse(Exclusive, await req.json())); } export async function PUT(req: Request) { return Response.json(safeParse(Wrapped, await req.json())); }",
      errors: [
        { messageId: "unboundedString" },
        { messageId: "unboundedArray" },
        { messageId: "unboundedString" },
        { messageId: "unboundedString" },
        { messageId: "unboundedArray" },
      ],
    },
    {
      name: "standalone Zod v4 safeParse in server action",
      filename: "src/actions/standalone.ts",
      code: "'use server';\nimport { z } from 'zod'; const Payload = z.object({ note: z.string() }); export async function submit(raw: unknown) { return z.safeParse(Payload, raw); }",
      errors: [{ messageId: "unboundedString" }],
    },
  ],
});
