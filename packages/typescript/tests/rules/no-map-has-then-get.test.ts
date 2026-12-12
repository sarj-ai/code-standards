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
      {
        filename: "src/weakmap-undefined-value.ts",
        code: `
          export function read(cache: WeakMap<object, string | undefined>, key: object): string | undefined {
            if (cache.has(key)) return cache.get(key);
            return undefined;
          }
        `,
      },
      {
        filename: "src/generic-unconstrained.ts",
        code: `
          export function read<V>(map: Map<string, V>, key: string): V | undefined {
            if (map.has(key)) return map.get(key);
            return undefined;
          }
        `,
      },
      {
        filename: "src/generic-nullable-constraint.ts",
        code: `
          export function read<V extends number | undefined>(map: Map<string, V>, key: string): V | undefined {
            if (map.has(key)) return map.get(key);
            return undefined;
          }
        `,
      },
      {
        filename: "src/compound-or-init.ts",
        code: `
          export function ensure(map: Map<string, number>, key: string, force: boolean): number {
            if (!map.has(key) || force) {
              map.set(key, 1);
            }
            return map.get(key)!;
          }
        `,
      },
      {
        filename: "src/optional-chain-init.ts",
        code: `
          export function ensure(map: Map<string, number> | undefined, key: string): number | undefined {
            if (!map?.has(key)) map?.set(key, 1);
            return map?.get(key);
          }
        `,
      },
      {
        filename: "src/shadowed-loop.ts",
        code: `
          export function visit(map: Map<string, number>, key: string, keys: string[], consume: (v: number | undefined) => void): void {
            if (!map.has(key)) return;
            for (const key of keys) {
              consume(map.get(key));
            }
          }
        `,
      },
      {
        filename: "src/shadowed-block.ts",
        code: `
          export function read(map: Map<string, number>, key: string, other: string): number | undefined {
            if (map.has(key)) {
              const key = other;
              return map.get(key);
            }
            return undefined;
          }
        `,
      },
      {
        filename: "src/shadowed-catch.ts",
        code: `
          export function read(
            map: Map<unknown, number>,
            key: unknown,
            work: () => void,
            consume: (v: number | undefined) => void,
          ): void {
            if (map.has(key)) {
              try {
                work();
              } catch (key) {
                consume(map.get(key));
              }
            }
          }
        `,
      },
      {
        filename: "src/reassigned-in-init.ts",
        code: `
          export function read(map: Map<string, number>, key: string, other: string): number | undefined {
            if (!map.has(key)) {
              map.set(key, 1);
              key = other;
            }
            return map.get(key);
          }
        `,
      },
      {
        filename: "src/computed-index-mutated.ts",
        code: `
          export function read(map: Map<string, number>, items: string[], i: number): number | undefined {
            if (map.has(items[i]!)) {
              i++;
              return map.get(items[i]!);
            }
            return undefined;
          }
        `,
      },
      {
        filename: "src/template-key-mutated.ts",
        code: `
          export function read(map: Map<string, number>, prefix: string, id: string, next: string): number | undefined {
            if (map.has(\`\${prefix}:\${id}\`)) {
              id = next;
              return map.get(\`\${prefix}:\${id}\`);
            }
            return undefined;
          }
        `,
      },
      {
        filename: "src/destructuring-key-mutated.ts",
        code: `
          export function read(map: Map<string, number>, key: string, next: { key: string }): number | undefined {
            if (map.has(key)) {
              ({ key } = next);
              return map.get(key);
            }
            return undefined;
          }
        `,
      },
      {
        filename: "src/sibling-init-mutates-outer-key.ts",
        code: `
          export function link(graph: Map<string, Set<string>>, a: string, b: string): void {
            if (!graph.has(a)) graph.set(a, new Set());
            if (!graph.has(b)) {
              graph.set(b, new Set());
              graph.set(a, new Set());
            }
            graph.get(a)!.add(b);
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
      {
        filename: "src/weakmap.ts",
        code: `
          export function read(cache: WeakMap<object, string | null>, obj: object): string | null {
            if (cache.has(obj)) return cache.get(obj) ?? null;
            return null;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/form-data.ts",
        code: `
          export function readEmail(form: FormData): FormDataEntryValue | null {
            if (form.has("email")) return form.get("email");
            return null;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/sibling-key-init.ts",
        code: `
          export function link(graph: Map<string, Set<string>>, a: string, b: string): void {
            if (!graph.has(a)) graph.set(a, new Set());
            if (!graph.has(b)) graph.set(b, new Set());
            graph.get(a)!.add(b);
            graph.get(b)!.add(a);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }, { messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/negated-or-early-exit.ts",
        code: `
          export function read(map: Map<string, string>, key: string, disabled: boolean): string {
            if (!map.has(key) || disabled) return "";
            return map.get(key)!;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/negated-or-else.ts",
        code: `
          export function read(map: Map<string, string>, key: string, disabled: boolean): string {
            if (disabled || !map.has(key)) {
              return "";
            } else {
              return map.get(key)!;
            }
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/negated-or-ternary.ts",
        code: `
          export function read(map: Map<string, string>, key: string, disabled: boolean): string {
            return (!map.has(key) || disabled) ? "" : map.get(key)!;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/negated-or-logical.ts",
        code: `
          export function matches(map: Map<string, string>, key: string, disabled: boolean, target: string): boolean {
            return (!map.has(key) || disabled) || map.get(key) === target;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/optional-chain-positive.ts",
        code: `
          export function read(map: Map<string, number> | undefined, key: string): number | undefined {
            if (map?.has(key)) return map.get(key);
            return undefined;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/optional-chain-negated-exit.ts",
        code: `
          export function read(map: Map<string, number> | undefined, key: string): number | null {
            if (!map?.has(key)) return null;
            return map.get(key) ?? null;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/generic-constrained-object.ts",
        code: `
          export function read<V extends object>(map: Map<string, V>, key: string): V | undefined {
            if (map.has(key)) return map.get(key);
            return undefined;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/for-of-iterable-not-shadowed.ts",
        code: `
          export function visit(map: Map<string, string[]>, k: string, consume: (item: string) => void): void {
            if (!map.has(k)) return;
            for (const k of map.get(k)!) {
              consume(k);
            }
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
