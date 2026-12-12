import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unchecked-numeric-parse.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

ruleTester().run(
  "no-unchecked-numeric-parse",
  rule,
  typed({
    valid: [
      {
        filename: "src/checked-finite.ts",
        code: `
          export function parseLimit(raw: string): number {
            const parsed = Number.parseInt(raw, 10);
            if (!Number.isFinite(parsed)) return 20;
            return parsed;
          }
        `,
      },
      {
        filename: "src/checked-isnan.ts",
        code: `
          export function parseRatio(raw: string): number | null {
            const value = Number.parseFloat(raw);
            return Number.isNaN(value) ? null : value;
          }
        `,
      },
      {
        filename: "src/checked-safe-int.ts",
        code: `
          export function parseCount(raw: string): number | null {
            const count = Number(raw);
            return Number.isSafeInteger(count) ? count : null;
          }
        `,
      },
      {
        filename: "src/numeric-literal-union.ts",
        code: `
          export function toBit(flag: "0" | "1"): number {
            return Number(flag);
          }
        `,
      },
      {
        filename: "src/date-number.ts",
        code: `
          export function toMillis(when: Date): number {
            return Number(when);
          }
        `,
      },
      {
        filename: "src/regex-guarded.ts",
        code: `
          export function formatIndex(segment: string): string {
            if (/^\\d+$/.test(segment)) return String(Number(segment) + 1);
            return segment;
          }
        `,
      },
      {
        filename: "src/regex-capture.ts",
        code: `
          export function parseSeconds(input: string): number | null {
            const match = /^(\\d+)s$/.exec(input);
            if (!match) return null;
            return Number(match[1]);
          }
        `,
      },
      {
        filename: "src/fallback-or.ts",
        code: `
          export function parsePositive(raw: string): number {
            return Number.parseInt(raw, 10) || 20;
          }
        `,
      },
      {
        filename: "src/search-param-owned-elsewhere.ts",
        code: `
          export function parsePage(params: URLSearchParams): number {
            return Number.parseInt(params.get("page") ?? "1", 10);
          }
        `,
      },
      {
        filename: "src/parse.test.ts",
        code: `
          export function parseLimit(raw: string): number {
            return Number.parseInt(raw, 10);
          }
        `,
      },
    ],
    invalid: [
      {
        filename: "src/unchecked-parse-int.ts",
        code: `
          export function parseLimit(raw: string | undefined): number {
            const limit = raw ? Number.parseInt(raw, 10) : 20;
            return limit;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/unchecked-global-parse-int.ts",
        code: `
          export function parsePort(raw: string): number {
            return parseInt(raw, 10);
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/unchecked-parse-float.ts",
        code: `
          export function parseWeight(raw: string): number {
            return Number.parseFloat(raw) * 2;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/unchecked-number.ts",
        code: `
          export function parseAmount(raw: string): number {
            return Number(raw) + 1;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/nullish-coalescing-does-not-catch-nan.ts",
        code: `
          export function parseSize(raw: string): number {
            return Number.parseInt(raw, 10) ?? 10;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unchecked-numeric-parse"])).resolves.toBeGreaterThan(0);
});
