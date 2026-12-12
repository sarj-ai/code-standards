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
    ],
    invalid: [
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
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-bool-or-state-coupled-nullable"])).resolves.toBeGreaterThan(0);
});
