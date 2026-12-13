import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-length-guard-index-zero.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

ruleTester().run(
  "no-length-guard-index-zero",
  rule,
  typed({
    valid: [
      {
        filename: "src/destructured.ts",
        code: `
          export function head(items: readonly string[]): string | null {
            const [first] = items;
            return first === undefined ? null : first;
          }
        `,
      },
      {
        filename: "src/undefined-element-array.ts",
        code: `
          export function head(items: readonly (string | undefined)[]): string | null {
            if (items.length === 0) return null;
            return items[0] ?? null;
          }
        `,
      },
      {
        filename: "src/unconstrained-generic.ts",
        code: `
          export function head<T>(items: readonly T[]): T | null {
            if (items.length === 0) return null;
            return items[0] ?? null;
          }
        `,
      },
      {
        filename: "src/nullable-generic-constraint.ts",
        code: `
          export function head<T extends string | undefined>(items: readonly T[]): T | null {
            if (items.length === 0) return null;
            return items[0] ?? null;
          }
        `,
      },
      {
        filename: "src/null-element-nullish-checks.ts",
        code: `
          export function firstNonNull(items: readonly (string | null)[]): string {
            if (items.length === 0) return "";
            const direct = items[0] ?? "fallback";
            const length = items[0]?.length ?? 0;
            const asserted = items[0]!;
            const first = items[0];
            if (!first || first === null || first == null) return direct + String(length) + asserted;
            return first;
          }
        `,
      },
      {
        filename: "src/boolean-element-truthiness.ts",
        code: `
          export function isDisabled(flags: readonly boolean[]): boolean {
            if (flags.length === 1) {
              const flag = flags[0];
              if (flag) return false;
              return !flag ? true : false;
            }
            if (flags.length > 0) {
              return flags[0] || false;
            }
            return false;
          }
        `,
      },
      {
        filename: "src/dependent-disjunctive-narrowing.ts",
        code: `
          type Parsed =
            | { readonly success: true; readonly data: readonly string[] }
            | { readonly success: false; readonly error: string };

          export function readParsed(parsed: Parsed): string | null {
            if (!parsed.success || parsed.data.length !== 1) return null;
            const item = parsed.data[0];
            if (!item) return null;
            return item;
          }
        `,
      },
      {
        filename: "src/dependent-disjunctive-direct-undefined.ts",
        code: `
          type NodeLike =
            | { readonly type: "CallExpression"; readonly arguments: readonly string[] }
            | { readonly type: "Identifier"; readonly name: string };

          export function singleArg(node: NodeLike): string | null {
            if (node.type !== "CallExpression" || node.arguments.length !== 1 || node.arguments[0] === undefined) {
              return null;
            }
            return node.arguments[0];
          }
        `,
      },
      {
        filename: "src/mutated-before-read.ts",
        code: `
          export function afterPop(items: string[]): string | null {
            if (items.length === 0) return null;
            items.pop();
            return items[0] ?? null;
          }
          export function afterLengthReset(items: string[]): string | null {
            if (items.length === 0) return null;
            items.length = 0;
            return items[0] ?? null;
          }
          export function afterLengthDecrement(items: string[]): string | null {
            if (items.length === 0) return null;
            items.length--;
            return items[0] ?? null;
          }
          export function afterDelete(items: string[]): string | null {
            if (items.length === 0) return null;
            delete items[0];
            return items[0] ?? null;
          }
        `,
      },
      {
        filename: "src/shadowed-before-read.ts",
        code: `
          export function shadowed(items: readonly string[], other: readonly string[]): string | null {
            if (items.length === 0) return null;
            {
              const items = other;
              return items[0] ?? null;
            }
          }
        `,
      },
      {
        filename: "src/upper-bound-only-guard.ts",
        code: `
          export function atMostOne(items: readonly string[]): string | null {
            if (items.length > 1) throw new Error("too many");
            return items[0] ?? null;
          }
        `,
      },
      {
        filename: "src/user-defined-filelist.ts",
        code: `
          class FileList {
            readonly length = 1;
            readonly 0: string | undefined = undefined;
          }

          export function firstEntry(files: FileList): string | null {
            if (files.length === 0) return null;
            return files[0] ?? null;
          }
        `,
      },
      {
        filename: "src/string-index.ts",
        code: `
          export function firstChar(text: string): string {
            if (text.length === 0) return "";
            return text[0] ?? "";
          }
        `,
      },
      {
        filename: "src/write-target.ts",
        code: `
          export function resetHead(items: string[]): void {
            if (items.length > 0) {
              items[0] = "reset";
            }
          }
        `,
      },
      {
        filename: "src/inline-predicate.ts",
        code: `
          export function isSingleA(items: readonly string[]): boolean {
            return items.length === 1 && items[0]?.startsWith("a") === true;
          }
        `,
      },
      {
        filename: "src/leader.test.ts",
        code: `
          export function head(items: readonly string[]): string {
            if (items.length === 0) return "";
            return items[0]!;
          }
        `,
      },
    ],
    invalid: [
      {
        filename: "src/early-exit-bang.ts",
        code: `
          export function leader(board: readonly { readonly model: string }[]): string | null {
            if (board.length === 0) return null;
            return board[0]!.model;
          }
        `,
        errors: [
          {
            messageId: "noLengthGuardIndexZero",
            data: { target: "board", access: "[0]" },
          },
        ],
      },
      {
        filename: "src/gt-zero-fallback.ts",
        code: `
          export function pickFirst(files: readonly string[]): string | null {
            if (files.length > 0) {
              return files[0] ?? null;
            }
            return null;
          }
        `,
        errors: [{ messageId: "noLengthGuardIndexZero" }],
      },
      {
        filename: "src/singleton-redundant-guard.ts",
        code: `
          export function singleName(personas: readonly { readonly name: string }[]): string | null {
            if (personas.length === 1) {
              const persona = personas[0];
              if (!persona) return null;
              return persona.name;
            }
            return null;
          }
        `,
        errors: [{ messageId: "noSingletonLengthGuardIndexZero" }],
      },
      {
        filename: "src/singleton-not-equal-wording.ts",
        code: `
          export function onlyEntry(entries: readonly string[]): string | null {
            if (entries.length !== 1) return null;
            return entries[0]!;
          }
        `,
        errors: [
          {
            message:
              "Checking `entries.length` for a single element before reading `entries[0]` with extra narrowing drops the witness. Destructure `const [only, extra] = entries` and check `only !== undefined && extra === undefined` instead.",
          },
        ],
      },
      {
        filename: "src/ge-one-optional-chain.ts",
        code: `
          export function firstId(items: readonly { readonly id: string }[]): string | undefined {
            if (items.length >= 1) {
              return items[0]?.id;
            }
            return undefined;
          }
        `,
        errors: [{ messageId: "noLengthGuardIndexZero" }],
      },
      {
        filename: "src/ternary-fallback.ts",
        code: `
          export function onlyLanguage(languages: readonly string[]): string | null {
            return languages.length === 1 ? (languages[0] ?? null) : null;
          }
        `,
        errors: [{ messageId: "noSingletonLengthGuardIndexZero" }],
      },
      {
        filename: "src/sequential-guards-deduplicated.ts",
        code: `
          export function decide(items: readonly string[]): string {
            if (items.length === 0) return "empty";
            if (items.length !== 1) return "ambiguous";
            const only = items[0];
            if (only === undefined) throw new Error("missing");
            return only;
          }
        `,
        errors: [{ messageId: "noSingletonLengthGuardIndexZero", line: 4 }],
      },
      {
        filename: "src/nested-guards-deduplicated.ts",
        code: `
          export function nested(items: readonly string[]): string | null {
            if (items.length > 0) {
              if (items.length === 1) return items[0]!;
            }
            return null;
          }
        `,
        errors: [{ messageId: "noSingletonLengthGuardIndexZero", line: 4 }],
      },
      {
        filename: "src/at-zero-variants.ts",
        code: `
          export function atBang(items: readonly string[]): string | null {
            if (items.length === 0) return null;
            return items.at(0)!;
          }
          export function atOptional(records: readonly { readonly id: string }[]): string | undefined {
            if (records.length > 0) return records.at(0)?.id;
            return undefined;
          }
          export function atInline(entries: readonly string[], fn: (value: string) => string): boolean {
            return entries.length === 1 && fn(entries.at(0) ?? "") === "ok";
          }
          export function atLocal(values: readonly string[]): string | null {
            if (values.length === 1) {
              const first = values.at(0);
              if (!first) return null;
              return first;
            }
            return null;
          }
        `,
        errors: [
          { messageId: "noLengthGuardIndexZero", data: { target: "items", access: ".at(0)" } },
          { messageId: "noLengthGuardIndexZero", data: { target: "records", access: ".at(0)" } },
          { messageId: "noSingletonLengthGuardIndexZero", data: { target: "entries", access: ".at(0)" } },
          { messageId: "noSingletonLengthGuardIndexZero", data: { target: "values", access: ".at(0)" } },
        ],
      },
      {
        filename: "src/independent-disjunctive-guards.ts",
        code: `
          export function firstOrHeld(matches: readonly string[], cursor: string | null): string {
            if (matches.length !== 1 || cursor !== null) return "held";
            return matches[0] ?? "";
          }
          export function secondDisjunct(items: readonly string[], blocked: boolean): string | null {
            if (blocked || items.length === 0) return null;
            return items[0]!;
          }
        `,
        errors: [
          { messageId: "noSingletonLengthGuardIndexZero" },
          { messageId: "noLengthGuardIndexZero" },
        ],
      },
      {
        filename: "src/direct-undefined-checks.ts",
        code: `
          export function directOr(entries: readonly string[]): string | null {
            if (entries.length !== 1 || entries[0] === undefined) return null;
            return entries[0];
          }
          export function directAnd(items: readonly string[]): string | null {
            return items.length === 1 && items[0] !== undefined ? items[0] : null;
          }
          export function nullableUndefinedCheck(items: readonly (string | null)[]): string | null {
            if (items.length === 0) return null;
            if (items[0] === undefined) return null;
            return items[0];
          }
          export function booleanNullishChecks(flags: readonly boolean[]): boolean {
            if (flags.length === 0) return false;
            return flags[0] ?? false;
          }
        `,
        errors: [
          { messageId: "noSingletonLengthGuardIndexZero" },
          { messageId: "noSingletonLengthGuardIndexZero" },
          { messageId: "noLengthGuardIndexZero" },
          { messageId: "noLengthGuardIndexZero" },
        ],
      },
      {
        filename: "src/constrained-generic.ts",
        code: `
          export function head<T extends string>(items: readonly T[]): T | null {
            if (items.length === 0) return null;
            return items[0]!;
          }
        `,
        errors: [{ messageId: "noLengthGuardIndexZero" }],
      },
      {
        filename: "src/union-of-arrays.ts",
        code: `
          export function firstItem(items: readonly string[] | readonly number[]): string | number | null {
            if (items.length === 0) return null;
            return items[0] ?? null;
          }
          export function firstRegexMatch(text: string): string | null {
            const matches = text.match(/foo/gu) ?? [];
            if (matches.length === 1) return matches.at(0) ?? null;
            return null;
          }
        `,
        errors: [
          { messageId: "noLengthGuardIndexZero" },
          { messageId: "noSingletonLengthGuardIndexZero", data: { target: "matches", access: ".at(0)" } },
        ],
      },
      {
        filename: "src/non-exiting-else-if.ts",
        code: `
          export function pickWithLog(items: readonly string[], verbose: boolean): string | null {
            if (items.length === 0) {
              return null;
            } else if (verbose) {
              void verbose;
            }
            return items[0]!;
          }
        `,
        errors: [{ messageId: "noLengthGuardIndexZero" }],
      },
      {
        name: "reports on the length guard line so eslint-disable-next-line suppresses it under oxlint (Oxlint RuleTester ignores disable directives)",
        filename: "src/inline-suppression.ts",
        code: `
          export function suppressed(items: readonly string[]): string | null {
            // eslint-disable-next-line @sarj/no-length-guard-index-zero -- intentional boundary
            if (items.length === 0) return null;
            return items[0]!;
          }
        `,
        errors: [{ messageId: "noLengthGuardIndexZero", line: 4 }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-length-guard-index-zero"])).resolves.toBeGreaterThan(0);
});
