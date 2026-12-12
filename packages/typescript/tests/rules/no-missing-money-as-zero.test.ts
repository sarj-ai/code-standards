import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-missing-money-as-zero.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

ruleTester().run(
  "no-missing-money-as-zero",
  rule,
  typed({
    valid: [
      {
        filename: "src/explicit-branch.ts",
        code: `
          export function totalCost(costUsd: number | null): number | null {
            if (costUsd === null) return null;
            return costUsd * 2;
          }
        `,
      },
      {
        filename: "src/non-money-counter.ts",
        code: `
          export function retries(entry: { readonly retryCount?: number; readonly minutes?: number }): number {
            return (entry.retryCount ?? 0) + (entry.minutes ?? 0);
          }
        `,
      },
      {
        filename: "src/layout-margin.ts",
        code: `
          export function spacing(box: { readonly marginTop?: number; readonly scrollAmount?: number }): number {
            return (box.marginTop ?? 0) + (box.scrollAmount ?? 0);
          }
        `,
      },
      {
        filename: "src/non-zero-fallback.ts",
        code: `
          export function minFee(fee: number | null): number {
            return fee ?? 5;
          }
        `,
      },
      {
        filename: "src/billing.test.ts",
        code: `
          export function sum(costUsd: number | null): number {
            return costUsd ?? 0;
          }
        `,
      },
    ],
    invalid: [
      {
        filename: "src/cost-usd.ts",
        code: `
          export function sumCost(lines: readonly { readonly costUsd: number | null }[]): number {
            return lines.reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/optional-chain-cost.ts",
        code: `
          export function delta(spend: number, lastFinish?: { readonly costUsd?: number }): number {
            return spend - (lastFinish?.costUsd ?? 0);
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/nested-cost-total.ts",
        code: `
          export function extractCost(usage?: { readonly cost?: { readonly total?: number } }): number {
            return usage?.cost?.total ?? 0;
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/logical-or-price.ts",
        code: `
          export function withTax(price: number | null, tax: number): number {
            return (price || 0) + tax;
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/balance-cents.ts",
        code: `
          export function available(account: { readonly balanceCents?: number }): number {
            return account.balanceCents ?? 0;
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-missing-money-as-zero"])).resolves.toBeGreaterThan(0);
});
