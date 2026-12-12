import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-open-record-in-domain-model.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-open-record-in-domain-model", rule, {
  valid: [
    {
      name: "accepts explicit domain interface fields",
      code: "export interface CallSummary { readonly id: string; readonly durationSeconds: number; }",
    },
    {
      name: "accepts typed Record with specific value type",
      code: "export interface CallMetrics { readonly countsByStatus: Readonly<Record<string, number>>; }",
    },
    {
      name: "exempts named JsonObject helper alias",
      code: "export type JsonObject = Readonly<Record<string, unknown>>;",
    },
    {
      name: "exempts named Metadata helper alias",
      code: "export type EventMetadata = Record<string, unknown>;",
    },
    {
      name: "ignores non-exported local types",
      code: "interface InternalBag { readonly raw: Record<string, unknown>; }",
    },
    {
      name: "skips declaration files",
      filename: "src/types.d.ts",
      code: "export interface External { readonly data: Record<string, unknown>; }",
    },
    {
      name: "skips test files",
      filename: "src/order.test.ts",
      code: "export interface Fixture { readonly data: Record<string, unknown>; }",
    },
  ],
  invalid: [
    {
      name: "reports Record<string, unknown> in exported interface",
      code: "export interface Order { readonly payload: Record<string, unknown>; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports Readonly<Record<string, any>> in exported type alias",
      code: "export type OrderProps = { readonly extra: Readonly<Record<string, any>> };",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports { [key: string]: unknown } in exported interface",
      code: "export interface BatchRow { readonly cells: { [key: string]: unknown }; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports open index signature directly on exported interface",
      code: "export interface OpenContract { readonly [key: string]: unknown; }",
      errors: [{ messageId: "openRecordInDomainModel" }],
    },
    {
      name: "reports Record<string, unknown> in exported function contract",
      code: "export function submitOrder(payload: Record<string, unknown>): Promise<Record<string, unknown>> { return Promise.resolve(payload); }",
      errors: [{ messageId: "openRecordInDomainModel" }, { messageId: "openRecordInDomainModel" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-open-record-in-domain-model"])).resolves.toBeGreaterThan(0);
});
