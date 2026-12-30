import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/require-branded-id-schema.js";
import { FIXTURES, ruleTester, typed, untyped } from "./_tester.js";

const unbrandedIdSchema = { messageId: "unbrandedIdSchema" } as const;
const mixedBrandedIds = { messageId: "mixedBrandedIds" } as const;
const interchangeableIdSchemas = { messageId: "interchangeableIdSchemas" } as const;
const zod = (code: string): string => `import { z } from 'zod';\n${code}`;
const TYPED_TESTER = ruleTester({ cwd: FIXTURES });

ruleTester().run("require-branded-id-schema", rule, {
  valid: [
    { code: zod("const DealIdSchema = z.string().min(1).max(256).brand<'CalAttioDealId'>();") },
    { code: zod("z.strictObject({ recordId: DealIdSchema, name: z.string() });") },
    { code: zod("const RequestIdSchema = z.uuid(); const IdSchema = z.string();") },
    { code: zod("z.object({ accountId: z.string(), label: z.string(), count: z.number() });") },
    { code: zod("z.object({ accountId: z.string(), teamId: z.number(), trace_id: z.string() });") },
    { code: zod("z.object({ accountId: z.string(), account_id: z.uuid() });") },
    { code: zod("z.object({ userId: UserIdSchema, user_id: z.string() });") },
    { code: zod("z.object({ accountId: z.string().pipe(z.uuid().brand<'AccountId'>()), teamId: z.uuid() });") },
    { code: zod("z.object({ accountId: z.string().array(), teamId: z.uuid() });") },
    { code: zod("z.object({ accountId: z.uuid(), teamId: z.uuid(), ...shape });") },
    { code: zod("z.object({ accountId: z.uuid(), ['teamId']: z.uuid() });") },
    { code: zod("z.object({ accountId: z.uuid(), teamId: z.uuid(), accountId: AccountId });") },
    { code: zod("let AccountIdSchema = z.uuid(); function f() { const TeamIdSchema = z.uuid(); }") },
    { code: zod("function f(z: Other) { return z.object({ accountId: z.string(), teamId: z.string() }); }") },
    { code: "const z = makeSchemaBuilder(); const AccountIdSchema = z.string();" },
    { code: "import { z } from './schema'; const AccountIdSchema = z.string();" },
    { code: "import { type z } from 'zod'; const AccountIdSchema = z.string();" },
    { code: "type RequestId = string; type Id = string; type TargetId = 'primary' | 'secondary'; type UserId = z.output<typeof UserIdSchema>;" },
    { filename: "src/generated/client.ts", code: zod("const AccountIdSchema = z.uuid();") },
    { filename: "src/ids.ts", code: "// @generated\nexport type AccountId = string;" },
    { code: zod("z.strictObject({ accountId: z.optional(z.uuid().brand<'AccountId'>()), teamId: z.nullable(z.uuid()).brand<'TeamId'>() });") },
    { code: zod("const Base = z.object({ name: z.string() }); Base.extend({ accountId: z.uuid().brand<'AccountId'>() });") },
    { code: zod("const OptionalUserIdSchema = UserIdSchema.nullable(); z.object({ userId: UserIdSchema.nullable(), user_id: z.string() });") },
    { code: zod("const optionalText = z.string().optional(); z.object({ runId: optionalText.brand<'RunId'>(), datasetId: z.uuid().brand<'DatasetId'>() });") },
    { code: zod("const optionalText = z.string().optional(); function parse(optionalText: Other) { return z.object({ runId: optionalText, datasetId: DatasetIdSchema }); }") },
    { code: zod("const input: z.ZodOptional<z.ZodString> = z.string().optional(); z.object({ runId: input, datasetId: DatasetIdSchema });") },
    { code: zod("z.object({ callId: z.string().optional(), organization_ids: z.string().optional() });") },
    { code: zod("z.object({ callId: z.string(), organizationIds: z.string() });") },
    { code: zod("z.object({ callId: CallIdSchema, organization_ids: z.string() });") },
    { code: zod("const TrunkIdSchema = z.string().brand<'TrunkId'>(); z.object({ inboundGroupId: z.int().nullable(), livekitOutboundTrunkId: TrunkIdSchema.nullable() });") },
    { code: zod("const GroupIdSchema = z.int().brand<'GroupId'>(); z.object({ groupId: GroupIdSchema, accountId: z.uuid() });") },
    { code: zod("z.object({ accountId: z.uuid().brand<'AccountId'>(), groupId: z.int() });") },
    { code: zod("const EventIdSchema = z.string().min(1).brand<'EventId'>(); const ClientIdSchema = z.string().min(1).brand<'ClientId'>(); z.strictObject({ eventId: EventIdSchema, clientId: ClientIdSchema });") },
    { code: zod("const TagListSchema = z.array(z.string()); z.object({ accountId: z.string(), tagId: TagListSchema });") },
    { code: zod("z.object({ accountId: z.string().transform((v) => ({ raw: v })), teamId: z.uuid() });") },
    { code: zod("z.object({ accountId: z.string().transform((v) => new Date(v)), teamId: z.uuid() });") },
    { code: zod("type AccountId = string & { readonly __brand: 'AccountId' }; z.object({ accountId: z.string().transform((v) => v.trim() as AccountId), teamId: z.uuid() });") },
    { code: zod("z.object({ accountId: z.string().overwrite((v) => v.trim()).brand<'AccountId'>(), teamId: z.uuid().brand<'TeamId'>() });") },
    { code: zod("z.object({ accountId: z.string().pipe(z.object({ id: z.string() })), teamId: z.uuid() });") },
    { code: zod("export const SipConnectionIdSchema: z.core.$ZodBranded<z.ZodString, 'SipConnectionId'> = z.string().min(1).brand<'SipConnectionId'>(); z.object({ inboundGroupId: z.int().nullable(), sipConnectionId: SipConnectionIdSchema.nullable() });") },
    { code: zod("const CompositeAccountIdSchema = z.object({ region: z.string(), seq: z.number() }); z.object({ accountId: CompositeAccountIdSchema, groupId: z.int() });") },
    { code: zod("const SnowflakeIdSchema = z.bigint().brand<'SnowflakeId'>(); z.object({ snowflakeId: SnowflakeIdSchema, groupId: z.int() });") },
    { code: zod("z.object({ accountId: z.string().transform((v) => ({ raw: v })).brand<'AccountId'>(), groupId: z.int() });") },
    { code: zod("const GroupIdSchema = z.coerce.number().int().brand<'GroupId'>(); const ParsedGroupIdSchema = z.string().pipe(GroupIdSchema); z.object({ groupId: ParsedGroupIdSchema, accountId: z.uuid() });") },
    { code: zod("export const OrganizationIdsSchema = z.string().optional(); export const user_idsSchema = z.string();") },
    { code: zod("const ResourceIdSchema = z.instanceof(URL); z.object({ resourceId: ResourceIdSchema, groupId: z.int() });") },
    { code: zod("const CompositeIdSchema = z.custom<{ readonly tenant: string; readonly key: string }>(() => true); z.object({ compositeId: CompositeIdSchema, groupId: z.int() });") },
    { code: zod("export const AnnotatedObjIdSchema: z.core.$ZodBranded<z.ZodType<{ raw: string }>, 'ObjId'> = z.string().transform((v) => { const trimmed = v.trim(); return { raw: trimmed }; }).brand<'ObjId'>(); z.object({ objId: AnnotatedObjIdSchema, groupId: z.int() });") },
    { code: zod("const PrimaryAccountIdSchema = z.uuid().brand<'PrimaryAccountId'>(); const LegacyAccountIdSchema = z.string().min(1).brand<'LegacyAccountId'>(); const AccountIdSchema = z.union([PrimaryAccountIdSchema, LegacyAccountIdSchema]); z.object({ accountId: AccountIdSchema, groupId: z.int() });") },
    { code: zod("const ResourceIdSchema = z.templateLiteral(['res_', z.string()]); z.object({ resourceId: ResourceIdSchema, accountId: z.string().min(1) });") },
  ],
  invalid: [
    {
      name: "reports a stand-alone UUID schema",
      code: zod("const ScenarioIdSchema = z.uuid();"),
      output: null,
      errors: [unbrandedIdSchema],
    },
    {
      name: "reports an exported scalar schema with an aliased factory",
      code: "import { number as scalar } from 'zod/v4'; export const TeamIdSchema = scalar().int().positive();",
      errors: [unbrandedIdSchema],
    },
    {
      name: "reports direct primitive aliases without a Zod import",
      code: "export type PermissionId = string; type SequenceId = number; type LegacyId = string | number;",
      errors: [unbrandedIdSchema, unbrandedIdSchema, unbrandedIdSchema],
    },
    {
      name: "reports mixed branding once even when two raw IDs also share a carrier",
      code: zod("z.object({ taskId: z.string().min(1).brand<'MediaProcessingTask'>(), videoId: z.string().min(1), sourceAudioFileId: z.string().min(1) });"),
      output: null,
      errors: [mixedBrandedIds],
    },
    {
      name: "recognizes a named schema reference as a brand signal",
      code: "import * as schema from 'zod/v4'; import { TaskIdSchema } from './ids'; schema.looseObject({ task_id: TaskIdSchema, 'video_id': schema.guid() });",
      errors: [mixedBrandedIds],
    },
    {
      name: "reports the second interchangeable field",
      code: zod("z.strictObject({\n  takeId: z.uuid(),\n  sessionId: z.uuid(),\n  clipId: z.string()\n});"),
      output: null,
      errors: [{ ...interchangeableIdSchemas, line: 4, column: 3 }],
    },
    {
      name: "groups string formats and keeps fields after a spread",
      code: "import { z as schema } from 'zod'; schema.object({ ...shape, accountId: schema.guid(), userId: schema.string().min(1).optional() });",
      errors: [interchangeableIdSchemas],
    },
    {
      name: "groups numeric identifiers independently",
      code: "import { object, number, z } from 'zod'; object({ taskId: number().int(), userId: z.uuid(), videoId: number() });",
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports a stand-alone Zod v4 z.int() ID schema",
      code: zod("const MerchantIdSchema = z.int().positive();"),
      errors: [unbrandedIdSchema],
    },
    {
      name: "groups Zod v4 z.int() and z.uint32() numeric identifiers",
      code: zod("z.strictObject({ merchantId: z.int(), accountId: z.uint32() });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports mixed branding between a branded ID and raw Zod v4 z.int()",
      code: zod("z.object({ merchantId: z.int().brand<'MerchantId'>(), accountId: z.int() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports standalone wrapped and coerced ID schemas",
      code: zod("const MerchantIdSchema = z.optional(z.coerce.string()); const TeamIdSchema = z.nullable(z.coerce.number());"),
      errors: [unbrandedIdSchema, unbrandedIdSchema],
    },
    {
      name: "reports interchangeable and mixed IDs in extend and safeExtend shapes",
      code: zod("const Base = z.strictObject({ name: z.string() }); Base.extend({ accountId: z.optional(z.uuid()), teamId: z.nullish(z.string()) }); Base.safeExtend({ taskId: TaskIdSchema, videoId: z.nullable(z.uuid()) });"),
      errors: [interchangeableIdSchemas, mixedBrandedIds],
    },
    {
      name: "reports Zod v4 nonoptional, readonly, prefault, and catch wrapped ID schemas",
      code: zod("const MerchantIdSchema = z.readonly(z.uuid()); const TeamIdSchema = z.nonoptional(z.uuid()); const AccountIdSchema = z.prefault(z.string(), 'a'); const UserIdSchema = z.catch(z.uuid(), 'b');"),
      errors: [unbrandedIdSchema, unbrandedIdSchema, unbrandedIdSchema, unbrandedIdSchema],
    },
    {
      name: "reports standalone default/_default wrapped ID schemas",
      code: zod("const MerchantIdSchema = z.default(z.uuid(), 'a'); const TeamIdSchema = z._default(z.string(), 'b');"),
      errors: [unbrandedIdSchema, unbrandedIdSchema],
    },
    {
      name: "recognizes wrapped named ID schema references as branded when detecting mixed IDs",
      code: zod("z.strictObject({ userId: UserIdSchema.nullable(), organizationId: z.string() }); z.object({ taskId: z.optional(TaskIdSchema), videoId: z.uuid() });"),
      errors: [mixedBrandedIds, mixedBrandedIds],
    },
    {
      name: "reports an unbranded ID supplied through a local scalar const",
      code: zod("const optionalText = z.string().optional(); z.object({ audioArtifactId: AudioArtifactIdSchema.optional(), runId: optionalText });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports interchangeable fields when a local alias is wrapped",
      code: zod("const text = z.string().nullable(); z.object({ runId: z.optional(text), datasetId: z.uuid() });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "still reports singular string IDs after skipping plural scalar IDs",
      code: zod("z.object({ callId: z.string().optional(), organizationId: z.string().optional() });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports mixed branding when a local branded string schema shares a carrier with a raw string ID",
      code: zod("const TrunkIdSchema = z.string().brand<'TrunkId'>(); z.object({ livekitInboundTrunkId: z.string().nullable(), livekitOutboundTrunkId: TrunkIdSchema.nullable() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports mixed branding when a local branded number schema shares a carrier with a raw number ID",
      code: zod("const GroupIdSchema = z.int().brand<'GroupId'>(); z.object({ groupId: GroupIdSchema, teamId: z.int() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports interchangeable numeric IDs when a branded string ID has a different carrier",
      code: zod("const TrunkIdSchema = z.string().brand<'TrunkId'>(); z.object({ inboundGroupId: z.int(), outboundGroupId: z.int(), trunkId: TrunkIdSchema });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports interchangeable fields backed by a non-nullish local scalar const",
      code: zod("const IdentitySchema = z.string().min(1).max(200); z.strictObject({ eventId: IdentitySchema, clientId: IdentitySchema, modelId: IdentitySchema.nullable() });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports mixed branding when a non-nullish local scalar const sits beside a branded ID",
      code: zod("const IdentitySchema = z.string().min(1); z.strictObject({ callId: CallIdSchema, organizationId: IdentitySchema });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports interchangeable fields backed by a local raw z.ZodString const",
      code: zod("const VoiceIdParamSchema: z.ZodString = z.string().max(255); z.object({ excludeVoiceId: VoiceIdParamSchema.nullable().default(null), voiceId: VoiceIdParamSchema.nullable().default(null) });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports a standalone ID schema aliased to a local raw scalar const",
      code: zod("const NonEmpty = z.string().min(1); const AccountIdSchema = NonEmpty;"),
      errors: [unbrandedIdSchema],
    },
    {
      name: "reports standalone overwrite, pipe, and string-method transform ID schemas",
      code: zod("const AccountIdSchema = z.string().overwrite((v) => v.trim()); const ClipIdSchema = z.string().trim().pipe(z.uuid()); const SourceIdSchema = z.guid().transform((v) => v.toLowerCase()); const NormalizedIdSchema = z.string().transform((v) => { return v.trim().toLowerCase(); });"),
      errors: [unbrandedIdSchema, unbrandedIdSchema, unbrandedIdSchema, unbrandedIdSchema],
    },
    {
      name: "reports interchangeable fields using pipe and overwrite",
      code: zod("z.object({ accountId: z.string().trim().pipe(z.uuid()), invoiceId: z.string().overwrite((v) => v.trim()) });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "classifies piped numeric schemas by their target carrier",
      code: zod("z.object({ accountId: z.string().pipe(z.coerce.number().int()), groupId: z.int() });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports mixed branding when a raw string-method transform sits beside a branded ID",
      code: zod("const SipConnectionIdSchema = z.uuid().brand<'SipConnectionId'>(); z.object({ sipConnectionId: SipConnectionIdSchema.nullable(), sipTrunkId: z.string().transform((v) => v.trim()) });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports mixed branding when an explicitly annotated local branded string schema shares a carrier with a raw string ID",
      code: zod("export const SipConnectionIdSchema: z.core.$ZodBranded<z.ZodString, 'SipConnectionId'> = z.string().min(1).brand<'SipConnectionId'>(); z.object({ sipTrunkId: z.string().nullable(), sipConnectionId: SipConnectionIdSchema.nullable() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports mixed branding when a piped numeric ID schema shares a carrier with a raw number ID",
      code: zod("const GroupIdSchema = z.coerce.number().int().brand<'GroupId'>(); const ParsedGroupIdSchema = z.string().pipe(GroupIdSchema); z.object({ groupId: ParsedGroupIdSchema, teamId: z.int() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports mixed branding when a union of branded string schemas sits beside a raw string ID",
      code: zod("const PrimaryAccountIdSchema = z.uuid().brand<'PrimaryAccountId'>(); const LegacyAccountIdSchema = z.string().min(1).brand<'LegacyAccountId'>(); const AccountIdSchema = z.union([PrimaryAccountIdSchema, LegacyAccountIdSchema]); z.object({ accountId: AccountIdSchema, teamId: z.uuid() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports interchangeable IDs for local raw-wrapper-annotated *IdSchema bindings",
      code: zod("function make() { const AccountIdSchema: z.ZodNullable<z.ZodString> = z.string().nullable(); const TeamIdSchema: z.ZodNullable<z.ZodString> = z.string().nullable(); return z.object({ accountId: AccountIdSchema, teamId: TeamIdSchema }); }"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports interchangeable IDs (not mixedBrandedIds) when one field is a local raw-wrapper-annotated *IdSchema",
      code: zod("function make() { const AccountIdSchema: z.ZodOptional<z.ZodString> = z.string().optional(); return z.object({ accountId: AccountIdSchema, teamId: z.uuid() }); }"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "reports mixed branding when a union of branded string and number schemas sits beside a raw number ID",
      code: zod("const StringIdSchema = z.uuid().brand<'StringId'>(); const NumberIdSchema = z.int().brand<'NumberId'>(); const MixedIdSchema = z.union([StringIdSchema, NumberIdSchema]); z.object({ mixedId: MixedIdSchema, groupId: z.int() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports interchangeable IDs when an object schema transforms into a raw string field",
      code: zod("z.object({ accountId: z.object({ id: z.string() }).transform((o) => o.id), invoiceId: z.uuid() });"),
      errors: [interchangeableIdSchemas],
    },
  ],
});

const record = (code: string): string => zod(`const OwnerIdSchema = z.string().brand<'Owner'>();
const ProjectIdSchema = z.string().brand<'Project'>();
${code}`);
const fields = "id: z.string(), ownerId: OwnerIdSchema, projectId: ProjectIdSchema";

const wire = (code: string): string => record(`const Wire = z.object({ ${fields} }); ${code}`);
const scopeType = "type Scope = { ownerId: z.output<typeof OwnerIdSchema>; projectId: z.output<typeof ProjectIdSchema> };";

TYPED_TESTER.run("require-branded-id-schema (primary id)", rule, typed({
  valid: [
    { code: record("export const Entry = z.object({ id: z.string().brand<'Entry'>(), ownerId: OwnerIdSchema, projectId: ProjectIdSchema });") },
    { code: record("export const Entry = z.object({ id: z.string(), ownerId: OwnerIdSchema });") },
    { code: record("export const Entry = z.object({ id: z.string(), ownerId: OwnerIdSchema, owner_id: ProjectIdSchema });") },
    { code: record("export const Entry = z.object({ id: z.string(), ownerId: OwnerIdSchema, parentId: OwnerIdSchema.nullable() });") },
    { code: record("export const Entry = z.object({ id: z.string(), ownerId: OwnerIdSchema, parentId: z.uuid().brand<'Owner'>() });") },
    { code: record("export const Entry = z.object({ id: z.string(), ownerId: OwnerIdSchema, projectId: UnknownIdSchema });") },
    { code: record("declare const OtherIdSchema: z.ZodString; export const Entry = z.object({ id: z.string(), ownerId: OwnerIdSchema, projectId: OtherIdSchema });") },
    { code: record("export const Entry = z.object({ id: z.string(), ownerId: OwnerIdSchema, projectId: z.int().brand<'Project'>() });") },
    { code: record("export const Entry = z.object({ id: z.int64(), ownerId: z.int().brand<'Owner'>(), projectId: z.int().brand<'Project'>() });") },
    { code: record(`export const Entry = z.object({ ${fields}, ...{ id: OwnerIdSchema } });`) },
    { code: record(`export const Entry = z.object({ ${fields}, ['projectId']: OwnerIdSchema });`) },
    { code: record(`export const Entry = z.object({}).extend({ ${fields} });`) },
    { code: record(`export const Entry = z.object({ ${fields} }).transform(row => row.ownerId);`) },
    { code: wire("type Wire = z.output<typeof OwnerIdSchema>; export type { Wire };") },
    { code: wire("type Wire = z.output<typeof OwnerIdSchema>; export type { Wire as Entry };") },
    { code: wire("type Wire = z.output<typeof OwnerIdSchema>; export { type Wire };") },
    { code: record(`${scopeType} export const Entry: z.ZodType<Scope> = z.object({ ${fields} });`) },
    { code: wire(`${scopeType} export const Entry: z.ZodType<Scope> = Wire;`) },
    { code: wire(`${scopeType} export const Entry = Wire.transform<Scope>(row => ({ ...row }));`) },
    { code: wire(`${scopeType} export const Entries: z.ZodType<Scope[]> = z.array(Wire);`) },
    { code: wire("export const Entry: z.ZodType<{ id: string }> = Wire;") },
    { code: wire("export type Input = z.input<typeof Wire>; type Local = z.output<typeof Wire>;") },
    { code: wire("namespace Local { export type Row = z.infer<typeof Wire>; }") },
    { code: wire("namespace Local { export const Row = Wire; }") },
    { code: wire("namespace Local { export const Rows = z.array(Wire); }") },
    { code: wire("export const accepts = (v: unknown) => Wire.safeParse(v).success;") },
    { code: wire("export const scope = (v: unknown) => Wire.parse(v).projectId;") },
    { code: wire("const Entry = Wire.extend({ id: OwnerIdSchema }); export const decode = (v: unknown) => Entry.parse(Wire.parse(v));") },
    { code: wire("export async function decode(v: unknown) { const row = await Wire.parseAsync(v); return { ...row, id: OwnerIdSchema.parse(row.id) }; }") },
    { code: wire("export const Entries = z.array(Wire).pipe(z.array(Wire.extend({ id: OwnerIdSchema })));") },
    { code: wire("const Rows = z.array(Wire); export const Entries = Rows.pipe(z.array(Wire.extend({ id: OwnerIdSchema })));") },
    { code: wire("export const Entries = z.array(Wire).transform(rows => rows.map(row => row.ownerId));") },
    { code: wire("const Intermediate = Wire.transform(row => ({ ...row, depth: 0 })); export const Entry = Intermediate.pipe(Wire.extend({ id: OwnerIdSchema }));") },
    { code: wire("export const Entry = Wire.transform(row => ({ ...row, depth: compute(row) }));") },
    { code: wire("export const Entry = Wire.pipe(z.object({ ownerId: OwnerIdSchema }));") },
    { code: wire("export const Entry = Wire.transform(row => ({ ...row, id: OwnerIdSchema.parse(row.id) }));") },
  ],
  invalid: [
    {
      name: "anchors on the bare id between two differently branded outputs",
      code: record("export const Entry = z.object({ ownerId: OwnerIdSchema,\n  id: z.string(), projectId: ProjectIdSchema });"),
      errors: [{ ...mixedBrandedIds, line: 5, column: 3 }],
    },
    {
      name: "requires output evidence from typed external schemas through nullable wrappers",
      code: record("declare const ExternalIdSchema: typeof OwnerIdSchema; export const Entry = z.strictObject({ id: z.uuid(), ownerId: ExternalIdSchema.nullable(), projectId: ProjectIdSchema });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "checks a private schema when the transformed output retains all identifiers",
      code: wire("export const Entry = Wire.transform(row => ({ ...row, depth: 0 }));"),
      errors: [mixedBrandedIds],
    },
    {
      name: "checks the public output of an explicitly annotated pipe",
      code: wire("type Row = z.output<typeof Wire>; export const Entry: z.ZodPipe<typeof Wire, z.ZodTransform<Row & { depth: number }, Row>> = Wire.transform(row => ({ ...row, depth: 0 }));"),
      errors: [mixedBrandedIds],
    },
    {
      name: "checks the public output of an explicitly annotated object",
      code: record(`export const Entry: z.ZodObject<{ id: z.ZodString; ownerId: typeof OwnerIdSchema; projectId: typeof ProjectIdSchema }> = z.object({ ${fields} });`),
      errors: [mixedBrandedIds],
    },
    { code: wire("export { Wire };"), errors: [mixedBrandedIds] },
    {
      name: "reports the full exported record even when another export hides one branded role",
      code: wire("type PartialRow = { id: string; ownerId: z.output<typeof OwnerIdSchema> }; export const Partial: z.ZodType<PartialRow> = Wire; export const Full = Wire;"),
      errors: [mixedBrandedIds],
    },
    { code: wire("export type Entry = z.infer<typeof Wire>;"), errors: [mixedBrandedIds] },
    { code: wire("export type Entry = z.output<typeof Wire>;"), errors: [mixedBrandedIds] },
    { code: wire("export const Entry = Wire;"), errors: [mixedBrandedIds] },
    {
      name: "checks numeric identifiers in an exported array element",
      code: zod("const Wire = z.looseObject({ id: z.int(), ownerId: z.int().brand<'Owner'>(), project_id: z.number().brand<'Project'>() }); export const Entries = z.array(Wire);"),
      errors: [mixedBrandedIds],
    },
    {
      name: "keeps the existing named-field anchor and emits only once",
      code: record(`export const Entry = z.object({ ${fields},\n  teamId: z.string() });`),
      errors: [{ ...mixedBrandedIds, line: 5, column: 3 }],
    },
  ],
}));

ruleTester().run("require-branded-id-schema (untyped)", rule, untyped({
  valid: [
    { code: record(`export const Entry = z.object({ ${fields} });`) },
    {
      name: "does not collide a non-scalar transform brand with a numeric ID without tsrs",
      code: zod("z.object({ accountId: z.string().transform((v) => ({ raw: v })).brand<'AccountId'>(), groupId: z.int() });"),
    },
  ],
  invalid: [
    {
      name: "flags string-method transform schemas syntactically without tsrs",
      code: zod("const SipConnectionIdSchema = z.uuid().brand<'SipConnectionId'>(); z.object({ sipConnectionId: SipConnectionIdSchema.nullable(), sipTrunkId: z.string().transform((v) => v.trim()) });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "flags standalone string-method transform ID schemas without tsrs",
      code: zod("const SourceIdSchema = z.guid().transform((v) => v.toLowerCase());"),
      errors: [unbrandedIdSchema],
    },
  ],
}));

TYPED_TESTER.run("require-branded-id-schema (typed)", rule, typed({
  valid: [
    {
      name: "does not flag a raw string ID beside a typed helper returning a closed string enum schema",
      code: zod("function makeProviderIdSchema() { return z.enum(['openai', 'anthropic']); } const ProviderIdSchema = makeProviderIdSchema(); z.object({ providerId: ProviderIdSchema, accountId: z.string().min(1) });"),
    },
    {
      name: "does not flag a raw numeric ID beside a typed helper returning a closed numeric literal union schema",
      code: zod("function makeProtocolVersionIdSchema() { return z.union([z.literal(1), z.literal(2)]); } const ProtocolVersionIdSchema = makeProtocolVersionIdSchema(); z.object({ protocolVersionId: ProtocolVersionIdSchema, groupId: z.int() });"),
    },
    {
      name: "does not flag a numeric ID beside a typed external branded string schema",
      code: zod("const _s = z.string().brand<'LivekitOutboundTrunkId'>(); declare const LivekitOutboundTrunkIdSchema: typeof _s; z.object({ inboundGroupId: z.int().nullable(), livekitOutboundTrunkId: LivekitOutboundTrunkIdSchema.nullable() });"),
    },
    {
      name: "does not flag a string ID beside a typed external branded number schema",
      code: zod("const _n = z.int().brand<'GroupId'>(); declare const GroupIdSchema: typeof _n; z.object({ accountId: z.uuid(), groupId: GroupIdSchema.nullable() });"),
    },
    {
      name: "does not flag a numeric ID beside a typed external branded bigint schema",
      code: zod("declare const SnowflakeIdSchema: { readonly _zod: { readonly input: bigint; readonly output: bigint & { readonly __brand: 'SnowflakeId' } } }; z.object({ snowflakeId: SnowflakeIdSchema, groupId: z.int() });"),
    },
    {
      name: "does not flag a string ID beside a typed external branded object schema",
      code: zod("declare const TypedObjectIdSchema: { readonly _zod: { readonly input: string; readonly output: { readonly raw: string } & { readonly __brand: 'AccountId' } } }; z.object({ accountId: TypedObjectIdSchema, teamId: z.uuid() });"),
    },
    {
      name: "does not flag a numeric ID beside a typed union of branded string and non-scalar sentinel",
      code: zod("declare const ActorIdSchema: { readonly _zod: { readonly input: unknown; readonly output: (string & { readonly __brand: 'ActorId' }) | { readonly kind: 'system' } } }; declare const FallbackIdSchema: { readonly _zod: { readonly input: unknown; readonly output: (string & { readonly __brand: 'FallbackId' }) | false } }; z.object({ actorId: ActorIdSchema, groupId: z.int() }); z.object({ fallbackId: FallbackIdSchema, groupId: z.int() });"),
    },
    {
      name: "does not flag a numeric ID beside a branded transform returning a rich object",
      code: zod("declare function toObj(v: string): { readonly raw: string }; z.object({ accountId: z.string().transform((v) => toObj(v)).brand<'AccountId'>(), groupId: z.int() });"),
    },
    {
      name: "does not treat a transform returning a branded type as raw",
      code: zod("type AccountId = string & { readonly __brand: 'AccountId' }; declare function toAccountId(v: string): AccountId; const AccountIdSchema = z.string().transform((v) => toAccountId(v));"),
    },
    {
      name: "does not treat a transform returning a rich object as raw",
      code: zod("declare function toDate(v: string): Date; z.object({ accountId: z.string().transform((v) => toDate(v)), teamId: z.uuid() });"),
    },
  ],
  invalid: [
    {
      name: "flags an unbranded string ID beside a typed external branded string schema",
      code: zod("const _s = z.string().brand<'LivekitOutboundTrunkId'>(); declare const LivekitOutboundTrunkIdSchema: typeof _s; z.object({ livekitInboundTrunkId: z.string().nullable(), livekitOutboundTrunkId: LivekitOutboundTrunkIdSchema.nullable() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "flags an unbranded string ID beside a branded transform whose typed output is string",
      code: zod("function normalize(v: string): string { return v.trim(); } z.object({ accountId: z.string().transform((v) => normalize(v)).brand<'AccountId'>(), teamId: z.uuid() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "flags a standalone transform whose typed output is plain string",
      code: zod("function normalize(v: string): string { return v.trim(); } const AccountIdSchema = z.string().transform((v) => normalize(v));"),
      errors: [unbrandedIdSchema],
    },
    {
      name: "flags interchangeable fields when a transform outputs a plain string",
      code: zod("function normalize(v: string): string { return v.trim(); } z.object({ accountId: z.string().transform((v) => normalize(v)), teamId: z.uuid() });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "flags interchangeable fields when a non-scalar schema transforms via helper into a plain string",
      code: zod("function formatObj(o: { id: string }): string { return o.id; } z.object({ accountId: z.object({ id: z.string() }).transform((o) => formatObj(o)), invoiceId: z.uuid() });"),
      errors: [interchangeableIdSchemas],
    },
  ],
}));

const root = mkdtempSync(join(tmpdir(), "require-branded-id-schema-"));
writeFileSync(join(root, "base.ts"), `
  import { z as schema } from "zod";
  const Flag = schema.guid().brand<"Flag">();
  export const Source = schema.object({ flagId: Flag.nullable() });
  export const Raw = schema.uuid();
  type Revision = string & { readonly revision: unique symbol };
  export const Specialized = schema.strictObject({ revisionId: schema.string<Revision>() });
  export const Plain = schema.strictObject({ providerId: schema.string().min(1) });
  export const Opaque = builder.object({ providerId: schema.string() });
  export const Typed: Other = schema.object({ flagId: Flag });
`);
writeFileSync(join(root, "legacy.ts"), `
  import * as schema from "zod/v3";
  export const Legacy = schema.object({ flagId: schema.string().brand().nullable() });
`);
writeFileSync(join(root, "index.ts"), 'export { Source as Row } from "./base.js";');

const extension = (code: string) => ({
  filename: join(root, "consumer.ts"),
  code: zod(`import { Source as Base, Plain, Opaque, Typed } from "./base.js";\n${code}`),
});

ruleTester({ cwd: root }).run("require-branded-id-schema (extension fields)", rule, {
  valid: [
    extension("Base.extend({ familyId: z.string().brand<'Family'>() });"),
    extension("Base.extend({ familyId: z.int() });"),
    extension("type Family = string & { readonly family: unique symbol }; Base.extend({ familyId: z.string<Family>() });"),
    extension("import { Specialized } from './base'; Specialized.extend({ familyId: z.string().brand<'Family'>() });"),
    extension("Base.extend<{ familyId: z.ZodType }>({ familyId: z.string() });"),
    extension("z.object<{ flagId: z.ZodType }>({ flagId: z.string() }).extend({ teamId: z.string() });"),
    {
      name: "leaves Zod 3 superRefine predicates to the type checker",
      code: `import { z } from 'zod/v3';
        type Flag = string & { readonly flag: unique symbol };
        const Source = z.object({ flagId: z.string().superRefine((s): s is Flag => s.startsWith('flag-')) });
        Source.extend({ revisionId: z.string().brand<'Revision'>() });`,
    },
    extension("Base.extend({ familyId: z.string().brand<'Family', 'inout'>() });"),
    extension("Base.extend({ familyId: z.string().brand('Family') });"),
    extension("Base.extend({ familyId: z.string().brand() });"),
    extension("Plain.extend({ familyId: z.string().brand() });"),
    {
      name: "does not infer an unbranded output from a bare Zod 3 brand on a new field",
      code: `import { z } from 'zod/v3';
        const Source = z.object({ flagId: z.string().brand<'Flag'>() });
        Source.extend({ revisionId: z.string().brand() });`,
    },
    {
      name: "skips inherited bare brands across modules",
      filename: join(root, "legacy-consumer.ts"),
      code: `import { z } from 'zod/v3';
        import { Legacy } from './legacy';
        Legacy.extend({ revisionId: z.string().brand<'Revision'>() });`,
    },
    extension("type Family = string & { family: true }; Base.extend({ familyId: z.string().refine((v): v is Family => v.length > 0) });"),
    extension("z.object({ flagId: z.string().refine(v => v === 'red') }).extend({ teamId: z.string() });"),
    extension("Base.extend({ flag_id: z.string() });"),
    extension("Base.extend({ familyIds: z.string() });"),
    extension("Base.extend({ flagId: z.int(), familyId: z.string() });"),
    extension("Base.extend({ flagId: z.int() }).extend({ familyId: z.string() });"),
    extension("Base.extend({ ...override, familyId: z.string() });"),
    extension("Base.extend({ familyId: z.string(), ...override });"),
    extension("Base.extend({ [key]: z.int(), familyId: z.string() });"),
    extension("Base.extend({ familyId: z.string(), familyId: z.int() });"),
    extension("Base.extend({ familyId: z.string().transform(() => 1) });"),
    extension("Base.extend({ familyId: UnknownIdSchema });"),
    extension("function extend(Base: Other) { return Base.extend({ familyId: z.string() }); }"),
    extension("const Local = z.object({ ...fields }); Local.extend({ familyId: z.string() });"),
    extension("z.object({ ['flagId']: z.string() }).extend({ teamId: z.string() });"),
    extension("const Local: z.ZodObject = z.object({ flagId: z.string() }); Local.extend({ teamId: z.string() });"),
    extension("const Local = z.object({ familyId: z.int64() }); Local.extend({ userId: z.int() });"),
    extension("Opaque.extend({ accountId: z.string() });"),
    extension("Typed.extend({ accountId: z.string() });"),
    extension("import { Missing } from './base'; Missing.extend({ accountId: z.string() });"),
  ],
  invalid: [
    {
      name: "coercion generics constrain input only",
      ...extension("Base.extend({ familyId: z.coerce.string<number>() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "preserves direct mixed ID reports even when a bare brand is opaque across extensions",
      ...extension("z.object({ name: z.string() }).extend({ familyId: z.string().brand(), teamId: z.string() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "an input-only brand leaves the parsed identifier unbranded",
      ...extension("Base.extend({ familyId: z.string().brand<'Family', 'in'>() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "keeps inherited checks when a sibling requires type resolution",
      ...extension("Base.extend({ revisionId: z.uuid(), revision_id: z.string().transform(x => x.length) });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "resolves extension-side relative raw aliases",
      ...extension("import { Raw } from './base'; Base.extend({ revisionId: Raw });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "resolves relative Zod objects and local branded aliases in their own module",
      ...extension("Base.extend({ familyId: z.string() });"),
      errors: [{ ...mixedBrandedIds, line: 3, column: 15 }],
    },
    {
      name: "resolves aliases and re-exports before safeExtend",
      ...extension("import { Row } from './index'; const Alias = Row; Alias.safeExtend({ revisionId: z.uuid().nullable() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "reports two raw IDs from separate modules",
      ...extension("Plain.extend({ organizationId: z.string().min(1) });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "compares a new brand to a raw inherited field",
      ...extension("z.object({ groupId: z.int() }).extend({ userId: z.int().brand<'User'>() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "retains an inherited field through an intervening extension",
      ...extension("const Local = z.object({ siteId: z.int().brand<'Site'>() }); Local.extend({ n: z.string() }).extend({ agentId: z.int() });"),
      errors: [mixedBrandedIds],
    },
    {
      name: "keeps a single existing direct report when the base also contributes a brand",
      ...extension("Base.extend({ teamId: z.string(), userId: z.string() });"),
      errors: [interchangeableIdSchemas],
    },
    {
      name: "does not repeat an inherited-only conflict",
      ...extension("z.object({ teamId: z.string(), userId: z.string() }).extend({ otherId: z.number() });"),
      errors: [interchangeableIdSchemas],
    },
  ],
});
