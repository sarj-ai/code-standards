import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-bool-or-state-coupled-nullable.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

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
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-bool-or-state-coupled-nullable"])).resolves.toBeGreaterThan(0);
});
