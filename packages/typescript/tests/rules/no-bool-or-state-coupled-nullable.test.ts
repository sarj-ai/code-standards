import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-bool-or-state-coupled-nullable.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed, untyped } from "./_tester.js";

ruleTester().run(
  "no-bool-or-state-coupled-nullable",
  rule,
  typed({
    valid: [
      {
        filename: "src/discriminated.ts",
        code: `
          export type FetchResult =
            | { readonly ok: true; readonly data: string }
            | { readonly ok: false; readonly error: string };
        `,
      },
      {
        filename: "src/props.tsx",
        code: `
          export interface ModalProps {
            readonly isError: boolean;
            readonly error?: string;
            readonly data: string | null;
          }
        `,
      },
      {
        filename: "src/patch.ts",
        code: `
          export interface JobPatch {
            readonly status?: "pending" | "active" | "failed";
            readonly completedAt?: Date | null;
            readonly failedAt?: Date | null;
          }
        `,
      },
      {
        filename: "src/db-row.ts",
        code: `
          export interface CredentialRow {
            readonly status: "pending" | "active" | "revoked";
            readonly activatedAt: Date | null;
            readonly revokedAt: Date | null;
          }
        `,
      },
      {
        filename: "src/single-lifecycle-field.ts",
        code: `
          export interface Task {
            readonly status: "open" | "done";
            readonly completedAt: Date | null;
            readonly createdAt: Date;
          }
        `,
      },
      {
        filename: "src/result.test.ts",
        code: `
          export interface FixtureResult {
            readonly success: boolean;
            readonly error?: string;
          }
        `,
      },
      {
        filename: "src/non-zod-enum-ident.ts",
        code: `
          import { z } from "zod";
          import { schema } from "./schema-builder";
          const JobStatus = schema.enum(["pending", "completed", "failed"]);
          export const JobSchema = z.object({
            status: JobStatus,
            completedAt: z.string().nullable(),
            failedAt: z.string().nullable(),
          });
        `,
      },
      {
        filename: "src/zod-optional-state-ident.ts",
        code: `
          import { z } from "zod";
          const JobStatus = z.enum(["pending", "completed", "failed"]);
          export const JobSchema = z.object({
            status: JobStatus.optional(),
            id: z.string(),
            completedAt: z.string().nullable(),
            failedAt: z.string().nullable(),
          });
        `,
      },
      {
        filename: "src/zod-open-string-ident.ts",
        code: `
          import { z } from "zod";
          const JobStatus = z.string().min(1);
          export const JobSchema = z.object({
            status: JobStatus,
            completedAt: z.string().nullable(),
            failedAt: z.string().nullable(),
          });
        `,
      },
      {
        filename: "src/open-indexed-status.ts",
        code: `
          declare const NAMES: string[];
          type RunStatus = (typeof NAMES)[number];
          export interface RunView {
            readonly status: RunStatus;
            readonly startedAt: string | null;
            readonly finishedAt: string | null;
          }
        `,
      },
      {
        filename: "src/absent-error-variant.ts",
        code: `
          interface SentResponse {
            readonly data: unknown;
            readonly error?: never;
            readonly success: boolean;
          }
          interface FailedResponse {
            readonly data: null;
            readonly error: string;
            readonly success: false;
          }
          export type TestResponse = FailedResponse | SentResponse;
        `,
      },
      {
        filename: "src/absent-lifecycle-variant.ts",
        code: `
          export interface QueuedRun {
            readonly status: "queued" | "running";
            readonly startedAt?: undefined;
            readonly finishedAt?: undefined;
          }
        `,
      },
      {
        filename: "src/inline-query-parameter.tsx",
        code: `
          export function shown<T>(query: { data: T | undefined; isError: boolean }): T | null {
            return query.isError ? null : (query.data ?? null);
          }
        `,
      },
      {
        filename: "src/inline-query-prop.tsx",
        code: `
          export function Chart({ query }: { readonly query: { data: string | undefined; isError: boolean } }) {
            return query.isError ? null : query.data;
          }
        `,
      },
      {
        filename: "src/inline-callback-return.ts",
        code: `
          export function run(check: () => Promise<{ ok: boolean; error?: string }>): void {
            void check();
          }
        `,
      },
      {
        filename: "src/inline-wire-read.ts",
        code: `
          declare function getJson<T>(url: string): Promise<T>;
          export const read = async () => getJson<{ ok: boolean; error?: string }>("/status");
        `,
      },
      {
        filename: "src/inline-mapped-return.ts",
        code: `
          export function edit(): Partial<{ ok: boolean; error?: string }> {
            return {};
          }
        `,
      },
      {
        filename: "src/inline-key-return.ts",
        code: `
          export function key(): keyof { ok: boolean; error?: string } {
            return "ok";
          }
        `,
      },
      {
        filename: "src/inline-other-use-state.ts",
        code: `
          interface Store { useState<T>(key: string): T }
          declare const store: Store;
          declare function useState<T>(key: string): T;
          export const first = store.useState<{ ok: boolean; error?: string }>("a");
          export const second = useState<{ ok: boolean; error?: string }>("b");
        `,
      },
      {
        filename: "src/inline-use-ref.ts",
        code: `
          import { useRef } from "react";
          export const useLast = () => useRef<{ ok: boolean; error?: string }>(null);
        `,
      },
      {
        filename: "src/inline-discriminated-return.ts",
        code: `
          export async function save(): Promise<{ ok: true; data: string } | { ok: false; error: string }> {
            return { ok: true, data: "" };
          }
        `,
      },
      {
        filename: "src/zod-exempt-schema-suffixes.ts",
        code: `
          import { z } from "zod";
          export const JobRowSchema = z.object({
            status: z.enum(["pending", "running", "done"]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const RunRowsSchema = z.array(
            z.object({
              status: z.enum(["pending", "running", "done"]),
              startedAt: z.string().nullable(),
              finishedAt: z.string().nullable(),
            }),
          );
          export const JobUpdateSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
          export const JobUpdatesSchema = z.array(z.object({ ok: z.boolean(), error: z.string().optional() }));
          export const JobPatchSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
          export const JobPatchesSchema = z.array(z.object({ ok: z.boolean(), error: z.string().optional() }));
          export const SavedSettingsSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
          export const JobOptionsSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
          export const JobConfigSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
          export const JobConfigsSchema = z.array(z.object({ ok: z.boolean(), error: z.string().optional() }));
          export const JobFilterSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
          export const JobDraftSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
          export const JobDraftsSchema = z.array(z.object({ ok: z.boolean(), error: z.string().optional() }));
          export const UserEntitiesSchema = z.array(
            z.object({
              status: z.enum(["pending", "active", "done"]),
              startedAt: z.string().nullable(),
              finishedAt: z.string().nullable(),
            }),
          );
          export const ModalPropsSchema = z.object({ ok: z.boolean(), error: z.string().optional() });
        `,
      },
      {
        filename: "src/zod-optional-with-default.ts",
        code: `
          import { z } from "zod";
          declare const maybeStatus: "pending" | undefined;
          export const CheckResultSchema = z.object({
            ok: z.boolean(),
            message: z.string().optional().default(""),
          });
          export const DescribedDefaultSchema = z.object({
            ok: z.boolean(),
            message: z.string().optional().describe("detail").default(""),
          });
          export const NonOptionalResultSchema = z.object({
            ok: z.boolean(),
            message: z.string().optional().nonoptional(),
          });
          export const PrefaultOptionalStatusSchema = z.object({
            status: z.enum(["pending", "done"]).optional().prefault(maybeStatus),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const StatusLogSchema = z.object({
            status: z.enum(["pending", "active", "done"]),
            error: z.string().nullable().default(""),
            result: z.string().optional().default(""),
          });
        `,
      },
      {
        filename: "src/zod-widened-local-const-enum.ts",
        code: `
          import { z } from "zod";
          const LOCAL_OPEN_STATUSES: [string, ...string[]] = ["pending", "done"];
          export const LocalWidenedSchema = z.object({
            status: z.enum(LOCAL_OPEN_STATUSES),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        filename: "src/zod-mini-standalone-default.ts",
        code: `
          import * as z from "zod/mini";
          export const CheckResultSchema = z.object({
            ok: z.boolean(),
            message: z._default(z.optional(z.string()), ""),
          });
        `,
      },
      {
        filename: "src/zod-single-const-enum.ts",
        code: `
          import { z } from "zod";
          const ONLY_STATUS = ["pending"] as const;
          export const SingleStateSchema = z.object({
            status: z.enum(ONLY_STATUS),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        filename: "src/zod-local-optional-enum-const.ts",
        code: `
          import { z } from "zod";
          const STATUSES = ["pending", "running", "done"] as const;
          const OptionalStatusSchema = z.enum(STATUSES).optional();
          export const JobSchema = z.object({
            status: OptionalStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
    ],
    invalid: [
      {
        filename: "src/inline-promise-return.ts",
        code: `
          export async function save(): Promise<{ success: boolean; message?: string }> {
            return { success: true };
          }
        `,
        errors: [{ messageId: "boolCoupledNullable", data: { flag: "success", fields: "message" } }],
      },
      {
        filename: "src/inline-method-return.ts",
        code: `
          export class Outreach {
            cancel(): Readonly<{ ok: boolean; reason?: string }> | null {
              return null;
            }
          }
        `,
        errors: [{ messageId: "boolCoupledNullable", data: { flag: "ok", fields: "reason" } }],
      },
      {
        filename: "src/inline-arrow-return.ts",
        code: `
          export const list = (): readonly { valid: boolean; error: string | null }[] => [];
        `,
        errors: [{ messageId: "boolCoupledNullable", data: { flag: "valid", fields: "error" } }],
      },
      {
        filename: "src/inline-array-wrappers.ts",
        code: `
          export const first = (): Array<{ ok: boolean; error?: string }> => [];
          export const second = (): ReadonlyArray<{ ok: boolean; error?: string }> => [];
        `,
        errors: [{ messageId: "boolCoupledNullable" }, { messageId: "boolCoupledNullable" }],
      },
      {
        filename: "src/alias-beside-inline.ts",
        code: `
          type Outcome = { ok: boolean; error?: string };
          export const first = (): Outcome => ({ ok: true });
          export const second = (): { ok: boolean; error?: string } => ({ ok: true });
        `,
        errors: [
          { messageId: "boolCoupledNullable", line: 2 },
          { messageId: "boolCoupledNullable", line: 4 },
        ],
      },
      {
        filename: "src/inline-typed-status-return.ts",
        code: `
          const RUN_STATUSES = ["queued", "running", "failed"] as const;
          type RunStatus = (typeof RUN_STATUSES)[number];
          export function run(): { status: RunStatus; startedAt: string | null; failedAt: string | null } {
            return { status: "queued", startedAt: null, failedAt: null };
          }
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/inline-lifecycle-return.ts",
        code: `
          export function job(): { status: "open" | "done"; startedAt: Date | null; finishedAt: Date | null } {
            return { status: "open", startedAt: null, finishedAt: null };
          }
        `,
        errors: [{ messageId: "stateCoupledNullable", data: { state: "status", fields: "startedAt`, `finishedAt" } }],
      },
      {
        filename: "src/inline-use-state.tsx",
        code: `
          import * as React from "react";
          import { useState as useLocalState } from "react";
          export function useComparison() {
            const first = useLocalState<{ detail: null | string; failed: boolean }>({ detail: null, failed: false });
            const second = React.useState<{ detail: null | string; failed: boolean } | null>(null);
            return [first, second];
          }
        `,
        errors: [
          { messageId: "boolCoupledNullable", data: { flag: "failed", fields: "detail" } },
          { messageId: "boolCoupledNullable", data: { flag: "failed", fields: "detail" } },
        ],
      },
      {
        filename: "src/never-in-payload-union.ts",
        code: `
          export interface SentResponse {
            readonly data: unknown;
            readonly error?: never | string;
            readonly success: boolean;
          }
        `,
        errors: [{ messageId: "boolCoupledNullable" }],
      },
      {
        filename: "src/outcome-interface.ts",
        code: `
          export interface RequestOutcome {
            readonly success: boolean;
            readonly data: unknown;
            readonly error?: string;
          }
        `,
        errors: [{ messageId: "boolCoupledNullable" }],
      },
      {
        filename: "src/query-state-type.ts",
        code: `
          export type QuerySnapshot = {
            readonly data: string | null;
            readonly isError: boolean;
            readonly isPending: boolean;
          };
        `,
        errors: [{ messageId: "boolCoupledNullable" }],
      },
      {
        filename: "src/state-lifecycle-interface.ts",
        code: `
          export interface TokenRecord {
            readonly status: "pending" | "active" | "revoked" | "failed";
            readonly activatedAt: Date | null;
            readonly revokedAt: Date | null;
          }
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/state-alias-interface.ts",
        code: `
          type RunStatus = "queued" | "running" | "completed" | "failed";
          export interface RunSummary {
            readonly status: RunStatus;
            readonly completedAt: string | null;
            readonly failedAt: string | null;
          }
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/zod-outcome.ts",
        code: `
          import { z } from "zod";
          export const DeliveryResponseSchema = z.object({
            ok: z.boolean(),
            error: z.string().optional(),
          });
        `,
        errors: [{ messageId: "boolCoupledNullable" }],
      },
      {
        filename: "src/zod-lifecycle.ts",
        code: `
          import { z } from "zod";
          export const JobSchema = z.strictObject({
            status: z.enum(["pending", "completed", "failed"]),
            completedAt: z.string().nullable(),
            failedAt: z.string().nullable(),
          });
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/zod-loose-outcome.ts",
        code: `
          import { z } from "zod";
          const ProviderResponseSchema = z.looseObject({ ok: z.boolean(), error: z.string().optional() });
        `,
        errors: [{ messageId: "boolCoupledNullable" }],
      },
      {
        filename: "src/zod-local-enum-ident.ts",
        code: `
          import { z } from "zod";
          export const CredentialStatus = z.enum(["pending", "active", "revoked"]);
          export const CredentialSchema = z
            .object({
              status: CredentialStatus,
              activatedAt: z.string().nullable(),
              revokedAt: z.string().nullable(),
            })
            .strict();
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/zod-local-literal-union-ident.ts",
        code: `
          import { z } from "zod";
          const RunPhase = z.union([z.literal("queued"), z.literal("running"), z.literal("finished")]);
          export const RunSchema = z.object({
            phase: RunPhase.default("queued"),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/typed-indexed-status.ts",
        code: `
          const RUN_STATUSES = ["queued", "running", "completed", "failed"] as const;
          type RunStatus = (typeof RUN_STATUSES)[number];
          export interface RunView {
            readonly status: RunStatus;
            readonly startedAt: string | null;
            readonly completedAt: string | null;
          }
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/zod-local-const-enum.ts",
        code: `
          import { z } from "zod";
          const TASK_STATUSES = ["pending", "running", "succeeded", "failed"] as const;
          const TaskStatusSchema = z.enum(TASK_STATUSES);
          export const JobStatusSchema = z.object({
            status: TaskStatusSchema,
            error: z.string().nullable(),
            result: z.string().nullable(),
          });
          export const InlineConstSchema = z.object({
            status: z.enum(TASK_STATUSES),
            startedAt: z.string().nullable(),
            completedAt: z.string().nullable(),
          });
        `,
        errors: [{ messageId: "stateCoupledNullable" }, { messageId: "stateCoupledNullable" }],
      },
      {
        filename: "src/zod-non-exempt-schema-suffix.ts",
        code: `
          import { z } from "zod";
          export const Schema = z.object({
            ok: z.boolean(),
            error: z.string().optional(),
          });
        `,
        errors: [{ messageId: "boolCoupledNullable" }],
      },
      {
        filename: "src/zod-nullable-with-default-still-nullable.ts",
        code: `
          import { z } from "zod";
          export const NullableDefaultSchema = z.object({
            ok: z.boolean(),
            error: z.string().nullable().default("none"),
          });
          export const NullishDefaultSchema = z.object({
            ok: z.boolean(),
            error: z.string().nullish().default("none"),
          });
          export const NullableOptionalNullDefaultSchema = z.object({
            ok: z.boolean(),
            error: z.string().nullable().optional().default(null),
          });
          export const StateTwoNullableDefaultsSchema = z.object({
            status: z.enum(["pending", "active", "done"]),
            error: z.string().nullable().default(""),
            result: z.string().nullable().default(""),
          });
        `,
        errors: [
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "stateCoupledNullable" },
        ],
      },
      {
        filename: "src/zod-undefined-default-and-outer-optional.ts",
        code: `
          import { z } from "zod";
          export const UndefinedDefaultSchema = z.object({
            ok: z.boolean(),
            error: z.string().optional().default(undefined),
          });
          export const FnUndefinedDefaultSchema = z.object({
            ok: z.boolean(),
            error: z.string().optional().default(() => undefined),
          });
          export const DefaultThenOptionalSchema = z.object({
            ok: z.boolean(),
            error: z.string().default("none").optional(),
          });
          export const OptionalCatchSchema = z.object({
            ok: z.boolean(),
            error: z.string().optional().catch("none"),
          });
          export const NullableCatchSchema = z.object({
            ok: z.boolean(),
            error: z.string().nullable().catch("none"),
          });
          declare const maybeMsg: string | undefined;
          export const PrefaultMaybePayloadSchema = z.object({
            ok: z.boolean(),
            message: z.string().optional().prefault(maybeMsg),
          });
          export const PrefaultLiteralPayloadSchema = z.object({
            ok: z.boolean(),
            message: z.string().optional().prefault(""),
          });
        `,
        errors: [
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
        ],
      },
      {
        filename: "src/zod-advanced-finite-state-forms.ts",
        code: `
          import { z } from "zod";
          const PENDING = "pending" as const;
          const DONE = "done" as const;
          const BASE = ["pending"] as const;
          const ALL_STATUSES = [...BASE, "done"] as const;
          enum JobStatusEnum { Pending = "pending", Done = "done" }
          export const ConstElemEnumSchema = z.object({
            status: z.enum([PENDING, DONE]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const LocalSpreadEnumSchema = z.object({
            status: z.enum(ALL_STATUSES),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const MultiLiteralStatusSchema = z.object({
            status: z.literal(["pending", "done"]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const NativeEnumStatusSchema = z.object({
            status: z.nativeEnum(JobStatusEnum),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const PipedStatusSchema = z.object({
            status: z.string().pipe(z.enum(["pending", "done"])),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
        errors: [
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
        ],
      },
      {
        filename: "src/zod-mini-pipe-and-prefault.ts",
        code: `
          import * as z from "zod/mini";
          export const PipedMiniStatusSchema = z.object({
            status: z.pipe(z.string(), z.enum(["pending", "done"])),
            startedAt: z.nullable(z.string()),
            finishedAt: z.nullable(z.string()),
          });
          export const MiniPrefaultPayloadSchema = z.object({
            ok: z.boolean(),
            message: z.prefault(z.optional(z.string()), ""),
          });
          export const MiniDefaultNullablePayloadSchema = z.object({
            ok: z.boolean(),
            error: z._default(z.nullable(z.string()), "none"),
          });
          export const MiniDefaultUndefinedPayloadSchema = z.object({
            ok: z.boolean(),
            error: z._default(z.optional(z.string()), undefined),
          });
        `,
        errors: [
          { messageId: "stateCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
          { messageId: "boolCoupledNullable" },
        ],
      },
    ],
  }),
);

const relativeImportRoot = mkdtempSync(join(tmpdir(), "no-bool-or-state-coupled-nullable-"));
writeFileSync(
  join(relativeImportRoot, "execution-statuses.ts"),
  `export type ExecutionStatus = "pending" | "running" | "completed" | "failed";
export const EXECUTION_STATUSES = ["pending", "running", "completed", "failed"] as const satisfies readonly ExecutionStatus[];
`,
);
writeFileSync(
  join(relativeImportRoot, "enums.ts"),
  `import { z } from "zod";
const BASE = ["pending"] as const;
export const TASK_STATUSES = ["pending", "running", "succeeded", "failed"] as const;
export const COMBINED_STATUSES = [...BASE, "done"] as const;
export const OPEN_STATUSES: [string, ...string[]] = ["pending", "done"];
export const MUTABLE_ARR = ["pending", "done"];
export const ANNOTATED_OPEN_ARR: readonly [string, ...string[]] = ["pending", "done"] as const;
export const ANNOTATED_OPEN_STR_A: string = "pending";
export const ANNOTATED_OPEN_STR_B: string = "done";
export const PENDING = "pending";
export const DONE = "done";
export const TaskStatusSchema = z.enum(TASK_STATUSES);
export const OptionalTaskStatusSchema = z.enum(TASK_STATUSES).optional();
export const PipedStatusSchema = z.string().pipe(z.enum(["pending", "done"]));
export const OpenStatusSchema: z.ZodType<string> = z.enum(["pending", "done"]);
export const SingleLiteralSchema = z.literal("pending");
export const MultiLiteralSchema = z.literal(["pending", "done"]);
`,
);
writeFileSync(
  join(relativeImportRoot, "barrel.ts"),
  `export { TaskStatusSchema, OptionalTaskStatusSchema } from "./enums";
`,
);

ruleTester({ cwd: relativeImportRoot }).run(
  "no-bool-or-state-coupled-nullable (relative Zod enum imports)",
  rule,
  {
    valid: [
      {
        filename: join(relativeImportRoot, "valid-optional-imported.ts"),
        code: `
          import { z } from "zod";
          import { OptionalTaskStatusSchema } from "./barrel";
          export const JobSchema = z.object({
            status: OptionalTaskStatusSchema,
            error: z.string().nullable(),
            result: z.string().nullable(),
          });
        `,
      },
      {
        filename: join(relativeImportRoot, "valid-widened-imported.ts"),
        code: `
          import { z } from "zod";
          import {
            ANNOTATED_OPEN_ARR,
            ANNOTATED_OPEN_STR_A,
            ANNOTATED_OPEN_STR_B,
            MUTABLE_ARR,
            OPEN_STATUSES,
            OpenStatusSchema,
            SingleLiteralSchema,
          } from "./enums";
          export const ImportedWidenedSchema = z.object({
            status: z.enum(OPEN_STATUSES),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ImportedMutableSchema = z.object({
            status: z.enum(MUTABLE_ARR),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ImportedAnnotatedArrSchema = z.object({
            status: z.enum(ANNOTATED_OPEN_ARR),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ImportedAnnotatedElemsSchema = z.object({
            status: z.enum([ANNOTATED_OPEN_STR_A, ANNOTATED_OPEN_STR_B]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ImportedAnnotatedSchemaWrapper = z.object({
            status: OpenStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ImportedSingleLiteralSchema = z.object({
            status: SingleLiteralSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
    ],
    invalid: [
      {
        filename: join(relativeImportRoot, "imported-and-const-enum.ts"),
        code: `
          import { z } from "zod";
          import { COMBINED_STATUSES, TASK_STATUSES, TaskStatusSchema } from "./enums";
          export const JobStatusSchema = z.object({
            status: TaskStatusSchema,
            error: z.string().nullable(),
            result: z.string().nullable(),
          });
          const LocalStatusSchema = z.enum(TASK_STATUSES);
          export const ExecutionSummarySchema = z.object({
            status: LocalStatusSchema,
            startedAt: z.string().nullable(),
            completedAt: z.string().nullable(),
          });
          export const ImportedSpreadEnumSchema = z.object({
            status: z.enum(COMBINED_STATUSES),
            startedAt: z.string().nullable(),
            completedAt: z.string().nullable(),
          });
        `,
        errors: [
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
        ],
      },
      {
        filename: join(relativeImportRoot, "reexported-and-zod-mini.ts"),
        code: `
          import * as z from "zod/mini";
          import { TaskStatusSchema } from "./barrel";
          import { EXECUTION_STATUSES } from "./execution-statuses";
          const ExecutionStatusSchema = z.enum(EXECUTION_STATUSES);
          export const ReexportedStatusSchema = z.object({
            status: TaskStatusSchema,
            error: z.nullable(z.string()),
            result: z.nullable(z.string()),
          });
          export const MiniExecutionSummarySchema = z.object({
            status: ExecutionStatusSchema,
            started_at: z.nullable(z.string()),
            completed_at: z.nullable(z.string()),
          });
        `,
        errors: [{ messageId: "stateCoupledNullable" }, { messageId: "stateCoupledNullable" }],
      },
      {
        filename: join(relativeImportRoot, "imported-plain-const-and-pipe.ts"),
        code: `
          import { z } from "zod";
          import { DONE, MultiLiteralSchema, PENDING, PipedStatusSchema } from "./enums";
          export const ImportedConstStringsSchema = z.object({
            status: z.enum([PENDING, DONE]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ImportedMethodPipeSchema = z.object({
            status: PipedStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ImportedMultiLiteralSchema = z.object({
            status: MultiLiteralSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
        errors: [
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
          { messageId: "stateCoupledNullable" },
        ],
      },
    ],
  },
);

ruleTester().run(
  "no-bool-or-state-coupled-nullable (untyped guards & widening casts)",
  rule,
  untyped({
    valid: [
      {
        filename: "src/untyped-mutable-and-annotated.ts",
        code: `
          import { z } from "zod";
          const MUTABLE_STATUSES = ["pending", "done"];
          const LOCAL_OPEN: [string, ...string[]] = ["pending", "done"] as const;
          const OpenStatusSchema: z.ZodType<string> = z.enum(["pending", "done"]);
          const CastStatusSchema = z.enum(["pending", "done"]) as z.ZodType<string>;
          export const MutableArrayJobSchema = z.object({
            status: z.enum(MUTABLE_STATUSES),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const AnnotatedConstArrayJobSchema = z.object({
            status: z.enum(LOCAL_OPEN),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const AnnotatedSchemaJobSchema = z.object({
            status: OpenStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const CastInlineJobSchema = z.object({
            status: z.enum(["pending", "done"]) as z.ZodType<string>,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const CastConstJobSchema = z.object({
            status: CastStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const CastNullableBoolSchema = z.object({
            ok: z.boolean() as z.ZodType<boolean | null>,
            error: z.string().nullable(),
          });
          export const PipedWidenedOutSchema = z.object({
            status: z.string().pipe(z.enum(["pending", "done"]) as z.ZodType<string, string>),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          declare const schemaBuilder: {
            pipe<A, B>(first: A, second: (s: A) => B): B;
          };
          export const CustomPipeSchema = z.object({
            status: schemaBuilder.pipe(z.enum(["pending", "done"]), (s) => s),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        filename: "src/untyped-mini-default-clears-optional.ts",
        code: `
          import * as z from "zod/mini";
          export const CheckResultSchema = z.object({
            ok: z.boolean(),
            message: z._default(z.optional(z.string()), "none"),
          });
        `,
      },
    ],
    invalid: [],
  }),
);

ruleTester({ cwd: FIXTURES }).run(
  "no-bool-or-state-coupled-nullable (tsrs external Zod schemas)",
  rule,
  typed({
    valid: [
      {
        code: `
          import { z } from "zod";
          const ONLY = "pending";
          const BASE = ["pending"] as const;
          export const DupEnumSchema = z.object({
            status: z.enum(["pending", "pending"]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const DupSpreadEnumSchema = z.object({
            status: z.enum([...BASE, ONLY]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const DupLiteralSchema = z.object({
            status: z.literal(["pending", "pending"]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const DupUnionSchema = z.object({
            status: z.union([z.literal("pending"), z.literal("pending")]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          const WIDENED_CONST = ["pending", "done"] as const as unknown as [string, ...string[]];
          const OPEN_A = "pending" as string;
          const OPEN_B = "done" as string;
          export const ChainedAsWidenedSchema = z.object({
            status: z.enum(WIDENED_CONST),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const InlineWidenedTupleSchema = z.object({
            status: z.enum(["pending", "done"] as [string, ...string[]]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const InlineWidenedElemSchema = z.object({
            status: z.enum(["pending" as string, "done" as string]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ConstWidenedElemSchema = z.object({
            status: z.enum([OPEN_A, OPEN_B]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          enum SingleValueEnum { Pending = "pending", Initial = "pending" }
          declare function computeStatusCode(seed: number): number;
          enum ComputedCodeEnum { First = computeStatusCode(1), Second = computeStatusCode(2) }
          export const DupTsEnumSchema = z.object({
            status: z.enum(SingleValueEnum),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const ComputedTsEnumSchema = z.object({
            status: z.nativeEnum(ComputedCodeEnum),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          declare const ExtExactOptStatus: z.ZodExactOptional<z.ZodEnum<{ pending: "pending"; done: "done" }>>;
          export const ExternalExactOptSchema = z.object({
            status: ExtExactOptStatus,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          const OpenStatusSchema: z.ZodType<string> = z.enum(["pending", "done"]);
          const NullableStatusSchema: z.ZodType<string | null> = z.enum(["pending", "done"]);
          const CastStatusSchema = z.enum(["pending", "done"]) as z.ZodType<string>;
          export const OpenAnnotatedJobSchema = z.object({
            status: OpenStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const NullableAnnotatedJobSchema = z.object({
            status: NullableStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const CastJobSchema = z.object({
            status: CastStatusSchema,
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
          export const CastNullableBoolSchema = z.object({
            ok: z.boolean() as z.ZodType<boolean | null>,
            error: z.string().nullable(),
          });
          declare const schemaBuilder: {
            pipe<A extends z.ZodTypeAny, B extends z.ZodTypeAny>(first: A, second: (s: A) => B): B;
          };
          export const CustomMultiArgPipeSchema = z.object({
            status: schemaBuilder.pipe(z.enum(["pending", "done"]), (s) => s.optional()),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          declare const OptionalExternalStatusSchema: z.ZodOptional<z.ZodEnum<{ pending: "pending"; done: "done" }>>;
          export const JobStatusSchema = z.object({
            status: OptionalExternalStatusSchema,
            error: z.string().nullable(),
            result: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          declare const OpenStringSchema: z.ZodString;
          export const JobStatusSchema = z.object({
            status: OpenStringSchema,
            error: z.string().nullable(),
            result: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          declare const NonZodEnum: { readonly values: readonly ["pending", "done"] };
          export const JobStatusSchema = z.object({
            status: NonZodEnum as unknown as z.ZodType<string>,
            error: z.string().nullable(),
            result: z.string().nullable(),
          });
        `,
      },
      {
        code: `
          import { z } from "zod";
          const LOCAL_OPEN_STATUSES: [string, ...string[]] = ["pending", "done"];
          export const LocalWidenedSchema = z.object({
            status: z.enum(LOCAL_OPEN_STATUSES),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
      },
    ],
    invalid: [
      {
        code: `
          import { z } from "zod";
          declare const zTaskStatus: z.ZodEnum<{ pending: "pending"; running: "running"; failed: "failed" }>;
          export const TaskStatusTypeSchema: typeof zTaskStatus = zTaskStatus;
          export const JobStatusSchema = z.object({
            status: TaskStatusTypeSchema,
            error: z.string().nullable(),
            result: z.string().nullable(),
          });
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        code: `
          import { z } from "zod";
          declare const zTaskStatus: z.ZodEnum<{ pending: "pending"; running: "running"; archived: "archived" }>;
          export const ActiveJobStatusSchema = z.object({
            status: zTaskStatus.exclude(["archived"]),
            startedAt: z.string().nullable(),
            completedAt: z.string().nullable(),
          });
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
      {
        code: `
          import { z } from "zod";
          declare const EXTERNAL_A: "pending";
          declare const EXTERNAL_B: "done";
          export const ExternalConstElemSchema = z.object({
            status: z.enum([EXTERNAL_A, EXTERNAL_B]),
            startedAt: z.string().nullable(),
            finishedAt: z.string().nullable(),
          });
        `,
        errors: [{ messageId: "stateCoupledNullable" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-bool-or-state-coupled-nullable"])).resolves.toBeGreaterThan(0);
});
