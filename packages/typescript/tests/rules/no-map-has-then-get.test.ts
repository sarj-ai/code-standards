import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-map-has-then-get.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

ruleTester().run(
  "no-map-has-then-get",
  rule,
  typed({
    valid: [
      {
        filename: "src/cache.ts",
        code: `
          export function read(map: ReadonlyMap<string, number>, key: string): number | null {
            const value = map.get(key);
            return value === undefined ? null : value;
          }
        `,
      },
      {
        filename: "src/nullable-value-map.ts",
        code: `
          export function read(map: Map<string, number | undefined>, key: string): number | undefined {
            if (map.has(key)) return map.get(key);
            return undefined;
          }
        `,
      },
      {
        filename: "src/mutated-between.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number | undefined {
            if (map.has(key)) {
              map.delete(key);
              return map.get(key);
            }
            return undefined;
          }
        `,
      },
      {
        filename: "src/custom-object.ts",
        code: `
          interface Store { has(k: string): boolean; get(k: string): number | undefined; }
          export function read(store: Store, key: string): number | undefined {
            if (store.has(key)) return store.get(key);
            return undefined;
          }
        `,
      },
      {
        filename: "src/different-keys.ts",
        code: `
          export function read(map: Map<string, number>, a: string, b: string): number | undefined {
            if (map.has(a)) return map.get(b);
            return undefined;
          }
        `,
      },
      {
        filename: "src/cache.test.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number | undefined {
            if (map.has(key)) return map.get(key);
            return undefined;
          }
        `,
      },
    ],
    invalid: [
      {
        filename: "src/if-branch.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number | null {
            if (map.has(key)) {
              return map.get(key) ?? null;
            }
            return null;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/negated-early-return.ts",
        code: `
          export function read(map: ReadonlyMap<string, string>, key: string): string {
            if (!map.has(key)) return "";
            return map.get(key)!;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/get-or-init.ts",
        code: `
          export function addEdge(opponents: Map<string, Set<string>>, winner: string, loser: string): void {
            if (!opponents.has(winner)) opponents.set(winner, new Set());
            opponents.get(winner)!.add(loser);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/logical-and.ts",
        code: `
          export function changed(before: Map<string, string>, after: Map<string, string>, key: string): boolean {
            return before.has(key) && before.get(key) !== after.get(key);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/ternary.ts",
        code: `
          export function read(params: URLSearchParams, key: string): string {
            return params.has(key) ? (params.get(key) ?? "") : "default";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/headers.ts",
        code: `
          export function readHeader(headers: Headers, key: string): string | null {
            if (headers.has(key)) return headers.get(key);
            return null;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-map-has-then-get"])).resolves.toBeGreaterThan(0);
});
