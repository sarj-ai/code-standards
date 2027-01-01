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
        output: null,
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
        output: `
          export function read(map: ReadonlyMap<string, string>, key: string): string {
            return map.get(key) ?? "";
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
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/ternary-getter-key.ts",
        code: `
          let reads = 0;
          const input = { get key() { return reads++ === 0 ? "a" : "b"; } };
          export function read(map: Map<string, number>): number {
            return map.has(input.key) ? map.get(input.key)! : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/return-guard-getter-receiver.ts",
        code: `
          export function read(first: ReadonlyMap<string, number>, second: ReadonlyMap<string, number>): number {
            let reads = 0;
            const input = { get map() { return reads++ === 0 ? first : second; } };
            if (!input.map.has("key")) return 0;
            return input.map.get("key")!;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/ternary-computed-property-in-key.ts",
        code: `
          export function read(map: Map<string, number>, keys: string[], index: number): number {
            return map.has("prefix-" + keys[index]) ? map.get("prefix-" + keys[index])! : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/ternary-coercing-concatenation.ts",
        code: `
          let reads = 0;
          const key = { [Symbol.toPrimitive]() { return ++reads; } };
          const map = new Map([["p1", 1], ["p2", 2]]);
          export const value = map.has("p" + key) ? map.get("p" + key)! : 0;
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      ...[
        ["template", "`p${key}`"],
        ["unary-plus", "+(key as unknown as number)"],
        ["exponentiation", "2 ** (key as unknown as number)"],
        ["nested-interpolation", "`p${~(key as unknown as number)}`"],
        ["loose-equality", "(key as unknown as number) == 1"],
        ["proxy-has", "'name' in key"],
      ].map(([name, expression]) => ({
        filename: `src/negated-coercion-${name}.ts`,
        code: `
          export function read(map: Map<string | number | boolean, number>, key: object): number {
            if (!map.has(${expression})) return 0;
            return map.get(${expression})!;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" as const }],
      })),
      {
        filename: "src/ternary-instanceof-hook.ts",
        code: `
          export function read(map: Map<boolean, number>, key: object, matcher: { [Symbol.hasInstance](value: object): boolean }): number {
            return map.has(key instanceof matcher) ? map.get(key instanceof matcher)! : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-primitive-interpolation.ts",
        code: `
          export function read(map: Map<string, number> | undefined, key: string | number, index: number): number {
            return map?.has(\`p\${key}:\${2 ** index}\`) ? map.get(\`p\${key}:\${2 ** index}\`)! : 0;
          }
        `,
        output: `
          export function read(map: Map<string, number> | undefined, key: string | number, index: number): number {
            return map?.get(\`p\${key}:\${2 ** index}\`) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/ternary-coercing-this.ts",
        code: `
          const map = new Map([["p1", 1], ["p2", 2]]);
          function read(this: string): number {
            return map.has("p" + this) ? map.get("p" + this)! : 0;
          }
          function readAliased(this: string): number {
            const key = this;
            return map.has("p" + key) ? map.get("p" + key)! : 0;
          }
          read.call("x");
          readAliased.call("x");
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }, { messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-strict-script.ts",
        code: `
          "use strict";
          const key: string = "item";
          const map = new Map([["pitem", 1]]);
          const value = map.has("p" + key) ? map.get("p" + key)! : 0;
        `,
        output: `
          "use strict";
          const key: string = "item";
          const map = new Map([["pitem", 1]]);
          const value = map.get("p" + key) ?? 0;
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-constrained-primitive-key.ts",
        code: `
          type Index = number & { readonly brand: unique symbol };
          export function read<Key extends string | number>(map: Map<string, number>, key: Key, index: Index): number {
            return map.has(\`p\${key}:\${2 ** index}\`) ? map.get(\`p\${key}:\${2 ** index}\`)! : 0;
          }
        `,
        output: `
          type Index = number & { readonly brand: unique symbol };
          export function read<Key extends string | number>(map: Map<string, number>, key: Key, index: Index): number {
            return map.get(\`p\${key}:\${2 ** index}\`) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-object-identity-key.ts",
        code: `
          export function read(map: Map<boolean, number>, key: object, other: object): number {
            if (!map.has(key === other)) return 0;
            return map.get(key === other)!;
          }
        `,
        output: `
          export function read(map: Map<boolean, number>, key: object, other: object): number {
            return map.get(key === other) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-ternary-positive-map.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            return map.has(key) ? map.get(key)! : 0;
          }
        `,
        output: `
          export function read(map: Map<string, number>, key: string): number {
            return map.get(key) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-ternary-negated-map.ts",
        code: `
          export function read(map: ReadonlyMap<string, string>, key: string, fallback: string): string {
            return !map.has(key) ? fallback : map.get(key)!;
          }
        `,
        output: `
          export function read(map: ReadonlyMap<string, string>, key: string, fallback: string): string {
            return map.get(key) ?? fallback;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-ternary-weakmap.ts",
        code: `
          export function read(cache: WeakMap<object, number>, key: object): number {
            return cache.has(key) ? cache.get(key)! : -1;
          }
        `,
        output: `
          export function read(cache: WeakMap<object, number>, key: object): number {
            return cache.get(key) ?? -1;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-ternary-headers.ts",
        code: `
          export function read(headers: Headers, key: string): string {
            return headers.has(key) ? headers.get(key)! : "none";
          }
        `,
        output: `
          export function read(headers: Headers, key: string): string {
            return headers.get(key) ?? "none";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-ternary-url-search-params.ts",
        code: `
          export function read(params: URLSearchParams, key: string): string {
            return !params.has(key) ? "default" : params.get(key)!;
          }
        `,
        output: `
          export function read(params: URLSearchParams, key: string): string {
            return params.get(key) ?? "default";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-if-form-data.ts",
        code: `
          export function read(form: FormData): FormDataEntryValue {
            if (form.has("email")) return form.get("email")!;
            return "";
          }
        `,
        output: `
          export function read(form: FormData): FormDataEntryValue {
            return form.get("email") ?? "";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-optional-chain-ternary-insert.ts",
        code: `
          export function read(map: Map<string, number> | undefined, key: string): number {
            return map?.has(key) ? map.get(key)! : 0;
          }
        `,
        output: `
          export function read(map: Map<string, number> | undefined, key: string): number {
            return map?.get(key) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-optional-chain-ternary-preserve.ts",
        code: `
          export function read(map: Map<string, number> | undefined, key: string): number {
            return !map?.has(key) ? 0 : map?.get(key)!;
          }
        `,
        output: `
          export function read(map: Map<string, number> | undefined, key: string): number {
            return map?.get(key) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-optional-chain-computed-get.ts",
        code: `
          export function peek(map: Map<string, number>, key: string): number | undefined {
            return map.get(key);
          }
          export function read(map: Map<string, number> | undefined, key: string): number {
            return map?.has(key) ? map["get"](key)! : 0;
          }
        `,
        output: `
          export function peek(map: Map<string, number>, key: string): number | undefined {
            return map.get(key);
          }
          export function read(map: Map<string, number> | undefined, key: string): number {
            return map?.["get"](key) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-nested-optional-chain.ts",
        code: `
          export function read(holder: { cache: Map<string, number> } | undefined, key: string): number {
            return holder?.cache?.has(key) ? holder?.cache.get(key)! : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-optional-chain-if-return.ts",
        code: `
          export function read(map: Map<string, number> | undefined, key: string): number {
            if (map?.has(key)) {
              return map.get(key)!;
            }
            return 0;
          }
        `,
        output: `
          export function read(map: Map<string, number> | undefined, key: string): number {
            return map?.get(key) ?? 0;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-if-block-positive.ts",
        code: `
          export function read(map: ReadonlyMap<string, number>, key: string): number | null {
            if (map.has(key)) {
              return map.get(key)!;
            }
            return null;
          }
        `,
        output: `
          export function read(map: ReadonlyMap<string, number>, key: string): number | null {
            return map.get(key) ?? null;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-if-block-negated.ts",
        code: `
          export function read(map: ReadonlyMap<string, number>, key: string): number {
            if (!map.has(key)) {
              return 42;
            }
            return map.get(key)!;
          }
        `,
        output: `
          export function read(map: ReadonlyMap<string, number>, key: string): number {
            return map.get(key) ?? 42;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-if-else-return.ts",
        code: `
          export function read(map: Map<string, string>, key: string): string {
            if (map.has(key)) {
              return map.get(key)!;
            } else {
              return "fallback";
            }
          }
        `,
        output: `
          export function read(map: Map<string, string>, key: string): string {
            return map.get(key) ?? "fallback";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-if-else-negated-return.ts",
        code: `
          export function read(map: Map<string, string>, key: string): string {
            if (!map.has(key)) {
              return "fallback";
            } else {
              return map.get(key)!;
            }
          }
        `,
        output: `
          export function read(map: Map<string, string>, key: string): string {
            return map.get(key) ?? "fallback";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-generic-non-nullable-constraint.ts",
        code: `
          export function read<V extends object>(map: Map<string, V>, key: string, fallback: V): V {
            if (map.has(key)) return map.get(key)!;
            return fallback;
          }
        `,
        output: `
          export function read<V extends object>(map: Map<string, V>, key: string, fallback: V): V {
            return map.get(key) ?? fallback;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-fallback-logical-or.ts",
        code: `
          export function read(map: Map<string, string>, key: string, a: string, b: string): string {
            return map.has(key) ? map.get(key)! : a || b;
          }
        `,
        output: `
          export function read(map: Map<string, string>, key: string, a: string, b: string): string {
            return map.get(key) ?? (a || b);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-fallback-logical-and.ts",
        code: `
          export function read(map: Map<string, boolean>, key: string, a: boolean, b: boolean): boolean {
            if (!map.has(key)) return a && b;
            return map.get(key)!;
          }
        `,
        output: `
          export function read(map: Map<string, boolean>, key: string, a: boolean, b: boolean): boolean {
            return map.get(key) ?? (a && b);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-fallback-conditional.ts",
        code: `
          export function read(map: Map<string, number>, key: string, flag: boolean): number {
            return map.has(key) ? map.get(key)! : flag ? 1 : 2;
          }
        `,
        output: `
          export function read(map: Map<string, number>, key: string, flag: boolean): number {
            return map.get(key) ?? (flag ? 1 : 2);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-fallback-assignment.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            let last = 0;
            return map.has(key) ? map.get(key)! : (last = 1);
          }
        `,
        output: `
          export function read(map: Map<string, number>, key: string): number {
            let last = 0;
            return map.get(key) ?? (last = 1);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-fallback-yield.ts",
        code: `
          export function* read(map: Map<string, number>, key: string): Generator<number, number, number> {
            if (!map.has(key)) return yield 1;
            return map.get(key)!;
          }
        `,
        output: `
          export function* read(map: Map<string, number>, key: string): Generator<number, number, number> {
            return map.get(key) ?? (yield 1);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-fallback-sequence.ts",
        code: `
          export function read(map: Map<string, number>, key: string, touch: () => void): number {
            if (!map.has(key)) return (touch(), 0);
            return map.get(key)!;
          }
        `,
        output: `
          export function read(map: Map<string, number>, key: string, touch: () => void): number {
            return map.get(key) ?? (touch(), 0);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-fallback-arrow.ts",
        code: `
          export function read(map: Map<string, () => number>, key: string): () => number {
            return map.has(key) ? map.get(key)! : () => 0;
          }
        `,
        output: `
          export function read(map: Map<string, () => number>, key: string): () => number {
            return map.get(key) ?? (() => 0);
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-outer-embedded.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            const sum = (map.has(key) ? map.get(key)! : 0) + 1;
            return sum;
          }
        `,
        output: `
          export function read(map: Map<string, number>, key: string): number {
            const sum = (map.get(key) ?? 0) + 1;
            return sum;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-parens-outer-logical.ts",
        code: `
          export function read(map: Map<string, string>, key: string, backup: string): string {
            return (map.has(key) ? map.get(key)! : "") || backup;
          }
        `,
        output: `
          export function read(map: Map<string, string>, key: string, backup: string): string {
            return (map.get(key) ?? "") || backup;
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-crlf-and-unicode-separators.ts",
        code:
          "export function read(map: ReadonlyMap<string, string>, key: string): string {\r\n" +
          "  const sep = \"\u2028\u2029\";\r\n" +
          "  if (map.has(key)) {\r\n" +
          "    return map.get(key)!;\r\n" +
          "  }\r\n" +
          "  return sep;\r\n" +
          "}\r\n",
        output:
          "export function read(map: ReadonlyMap<string, string>, key: string): string {\r\n" +
          "  const sep = \"\u2028\u2029\";\r\n" +
          "  return map.get(key) ?? sep;\r\n" +
          "}\r\n",
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-multiline-fallback.ts",
        code: `
          export function read(map: ReadonlyMap<string, { id: string }>, key: string): { id: string } {
            if (map.has(key)) {
              return map.get(key)!;
            }
            return {
              id: key,
            };
          }
        `,
        output: `
          export function read(map: ReadonlyMap<string, { id: string }>, key: string): { id: string } {
            return map.get(key) ?? {
              id: key,
            };
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-multiple-findings.ts",
        code: `
          export function first(a: Map<string, number>, k: string): number {
            if (!a.has(k)) return 0;
            return a.get(k)!;
          }
          export function second(b: Map<string, string>, k: string): string {
            return b.has(k) ? b.get(k)! : "none";
          }
        `,
        output: `
          export function first(a: Map<string, number>, k: string): number {
            return a.get(k) ?? 0;
          }
          export function second(b: Map<string, string>, k: string): string {
            return b.get(k) ?? "none";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }, { messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-preserves-surrounding-comments.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            // Read cached score
            if (!map.has(key)) return 0;
            return map.get(key)!; // score is always non-negative
          }
        `,
        output: `
          export function read(map: Map<string, number>, key: string): number {
            // Read cached score
            return map.get(key) ?? 0; // score is always non-negative
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/autofix-no-semicolon.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            if (map.has(key)) return map.get(key)!
            return 0
          }
        `,
        output: `
          export function read(map: Map<string, number>, key: string): number {
            return map.get(key) ?? 0
          }
        `,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-nullable-map-ternary.ts",
        code: `
          export function read(map: Map<string, number | null>, key: string): number | null {
            return map.has(key) ? map.get(key)! : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-nullable-readonly-map-if.ts",
        code: `
          export function read(map: ReadonlyMap<string, string | null>, key: string): string | null {
            if (!map.has(key)) return "fallback";
            return map.get(key)!;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-nullable-weakmap.ts",
        code: `
          export function read(cache: WeakMap<object, string | null>, key: object): string | null {
            if (cache.has(key)) return cache.get(key)!;
            return "fallback";
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-nullable-generic-constraint.ts",
        code: `
          export function read<V extends string | null>(map: Map<string, V>, key: string): V | string {
            if (map.has(key)) return map.get(key)!;
            return "fallback";
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-missing-non-null-ternary.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number | undefined {
            return map.has(key) ? map.get(key) : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-missing-non-null-headers.ts",
        code: `
          export function read(headers: Headers, key: string): string | null {
            return headers.has(key) ? headers.get(key) : "none";
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-compound-positive-branch-ternary.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            return map.has(key) ? map.get(key)! + 1 : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-compound-positive-return-if.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            if (!map.has(key)) return 0;
            return map.get(key)! + 1;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-wrapped-non-null-assertion.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            return map.has(key) ? (map.get(key) as number)! : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-comment-inside-ternary.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            return map.has(key) /* cached */ ? map.get(key)! : 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-comment-between-if-and-return.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            if (!map.has(key)) return 0;
            // Presence was checked above
            return map.get(key)!;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-comment-inside-if-block.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number {
            if (map.has(key)) {
              /* cache hit */
              return map.get(key)!;
            }
            return 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-multi-statement-if-block.ts",
        code: `
          export function read(map: Map<string, number>, key: string, onMiss: () => void): number {
            if (!map.has(key)) {
              onMiss();
              return 0;
            }
            return map.get(key)!;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-non-adjacent-return.ts",
        code: `
          export function read(map: Map<string, number>, key: string, onMiss: () => void): number {
            if (map.has(key)) return map.get(key)!;
            onMiss();
            return 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-bare-return.ts",
        code: `
          export function read(map: Map<string, number>, key: string): number | undefined {
            if (!map.has(key)) return;
            return map.get(key)!;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-else-if-chain.ts",
        code: `
          export function read(map: Map<string, number>, key: string, force: boolean): number {
            if (force) {
              return -1;
            } else if (map.has(key)) {
              return map.get(key)!;
            } else {
              return 0;
            }
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        filename: "src/bailout-optional-chain-mismatch.ts",
        code: `
          export function read(map: Map<string, number> | undefined, key: string): number {
            if (map?.has(key)) return map!.get(key)!;
            return 0;
          }
        `,
        output: null,
        errors: [{ messageId: "noMapHasThenGet" }],
      },
      {
        name: "reports on the has() guard line so eslint-disable-next-line suppresses the diagnostic and autofix under oxlint",
        filename: "src/inline-suppression-line.ts",
        code: `
          export function read(map: ReadonlyMap<string, string>, key: string): string {
            // eslint-disable-next-line @sarj/no-map-has-then-get -- intentional check
            if (!map.has(key)) return "";
            return map.get(key)!;
          }
        `,
        output: `
          export function read(map: ReadonlyMap<string, string>, key: string): string {
            // eslint-disable-next-line @sarj/no-map-has-then-get -- intentional check
            return map.get(key) ?? "";
          }
        `,
        errors: [{ messageId: "noMapHasThenGet", line: 4 }],
      },
    ],
  }),
);

it("declares safe autofix metadata and executes the documented examples", async () => {
  expect(RULES["no-map-has-then-get"].documentation.autofix).toBe("safe");
  await expect(verifyRuleExamples(RULES["no-map-has-then-get"])).resolves.toBeGreaterThan(0);
});
