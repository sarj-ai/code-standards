import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-missing-money-as-zero.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { FIXTURES, ruleTester, typed, untyped } from "./_tester.js";

const TESTER = ruleTester({ cwd: FIXTURES });

TESTER.run(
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
      {
        filename: "src/non-numeric-money-name.ts",
        code: `
          export function labelOrFallback(priceLabel: string | null, invoice: { readonly id: string } | null): unknown {
            return [priceLabel ?? 0, invoice ?? 0];
          }
        `,
      },
      {
        filename: "src/non-nullable-number.ts",
        code: `
          export function alreadyNonNull(costUsd: number | null, knownPrice: number): number {
            if (costUsd === null) return knownPrice || 0;
            return costUsd ?? 0;
          }
        `,
      },
      {
        filename: "src/filter-known-const.ts",
        code: `
          interface CostLine { readonly costUsd: number | null; readonly component: string }
          export function sumKnown(lines: readonly CostLine[]): number {
            const known = lines.filter((line) => line.costUsd !== null);
            return known.reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
          }
        `,
      },
      {
        filename: "src/filter-chained-loose-null.ts",
        code: `
          interface CostLine { readonly costUsd?: number | null }
          export function sumKnown(lines: readonly CostLine[]): number {
            return lines
              .filter((line) => line.costUsd != null)
              .reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
          }
        `,
      },
      {
        filename: "src/filter-typeof-and-finite.ts",
        code: `
          interface CostLine { readonly costUsd?: number | null }
          export function sumGuarded(lines: readonly CostLine[]): number {
            const byType = lines
              .filter((line) => typeof line.costUsd === "number")
              .reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
            const byFinite = lines
              .filter((line) => Number.isFinite(line.costUsd))
              .reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
            return byType + byFinite;
          }
        `,
      },
      {
        filename: "src/parent-chain-and-aggregate-guards.ts",
        code: `
          interface Metrics {
            readonly credit: { readonly score: { readonly value?: number } };
            readonly invoice: { readonly retryCount: { readonly total?: number }; readonly minVersion?: number };
            readonly budget: { readonly maxActualThreshold?: number };
            readonly cost: { readonly maxConcurrency?: number };
          }
          export function readMetrics(m: Metrics): number {
            return (
              (m.credit.score.value ?? 0) +
              (m.invoice.retryCount.total ?? 0) +
              (m.invoice.minVersion ?? 0) +
              (m.budget.maxActualThreshold ?? 0) +
              (m.cost.maxConcurrency ?? 0)
            );
          }
        `,
      },
      {
        filename: "src/clamping-and-unrelated-ternary.ts",
        code: `
          export function clampOrGate(costUsd: number, isDiscounted: boolean): number {
            const clamped = costUsd > 0 ? costUsd : 0;
            const gated = isDiscounted ? costUsd : 0;
            return clamped + gated;
          }
        `,
      },
      {
        filename: "src/generated-billing.ts",
        code: `// @generated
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
      {
        filename: "src/bigint-balance-cents.ts",
        code: `
          export function available(account: { readonly balanceCents?: bigint }): bigint {
            return account.balanceCents ?? 0n;
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/branded-money-types.ts",
        code: `
          type Usd = number & { readonly __brand: "usd" };
          type BigCents = bigint & { readonly __brand: "cents" };
          export function branded(costUsd: Usd | null, balanceCents?: BigCents): [number, bigint] {
            return [costUsd ?? 0, balanceCents ?? 0n];
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }, { messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/compound-assignment.ts",
        code: `
          export function normalize(
            line: { costUsd?: number | null; price: number | null },
            account: { balanceCents?: bigint },
          ): void {
            line.costUsd ??= 0;
            line.price ||= 0;
            account.balanceCents ??= 0n;
          }
        `,
        errors: [
          { messageId: "noMissingMoneyAsZero" },
          { messageId: "noMissingMoneyAsZero" },
          { messageId: "noMissingMoneyAsZero" },
        ],
      },
      {
        filename: "src/nullish-and-truthy-ternaries.ts",
        code: `
          export function ternaryForms(
            line: { readonly costUsd: number | null },
            price: number | null,
            costUsd?: number,
          ): number {
            const a = line.costUsd !== null ? line.costUsd : 0;
            const b = line.costUsd == null ? 0 : line.costUsd;
            const c = price ? price : 0;
            const d = typeof costUsd === "number" ? costUsd : 0;
            return a + b + c + d;
          }
        `,
        errors: [
          { messageId: "noMissingMoneyAsZero" },
          { messageId: "noMissingMoneyAsZero" },
          { messageId: "noMissingMoneyAsZero" },
          { messageId: "noMissingMoneyAsZero" },
        ],
      },
      {
        filename: "src/partial-filter-mismatch.ts",
        code: `
          interface CostLine { readonly costUsd?: number | null }
          export function sumIncompleteFilter(lines: readonly CostLine[]): number {
            const filtered = lines.filter((line) => line.costUsd !== null);
            return filtered.reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/mutated-filtered-array.ts",
        code: `
          interface CostLine { readonly costUsd: number | null }
          export function sumMutated(lines: readonly CostLine[], extra: CostLine): number {
            const known = lines.filter((line) => line.costUsd !== null);
            known.push(extra);
            return known.reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }],
      },
      {
        filename: "src/outer-non-money-ancestor.ts",
        code: `
          interface Report {
            readonly day: { readonly revenue: { readonly total?: number } };
            readonly step: { readonly cost: { readonly netTotal?: number } };
          }
          export function readTotals(report: Report): number {
            return (report.day.revenue.total ?? 0) + (report.step.cost.netTotal ?? 0);
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }, { messageId: "noMissingMoneyAsZero" }],
      },
    ],
  }),
);

TESTER.run(
  "no-missing-money-as-zero (untyped)",
  rule,
  untyped({
    valid: [
      {
        filename: "src/untyped-filter-guard.ts",
        code: `
          export function sumKnown(lines: readonly { readonly costUsd?: number | null }[]): number {
            return lines
              .filter((line) => line.costUsd != null)
              .reduce((sum, line) => sum + (line.costUsd ?? 0), 0);
          }
        `,
      },
    ],
    invalid: [
      {
        filename: "src/untyped-cost-and-bigint.ts",
        code: `
          export function read(
            line: { readonly costUsd?: number },
            account: { readonly balanceCents?: bigint },
          ): [number, bigint] {
            return [line.costUsd ?? 0, account.balanceCents ?? 0n];
          }
        `,
        errors: [{ messageId: "noMissingMoneyAsZero" }, { messageId: "noMissingMoneyAsZero" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-missing-money-as-zero"])).resolves.toBeGreaterThan(0);
});
