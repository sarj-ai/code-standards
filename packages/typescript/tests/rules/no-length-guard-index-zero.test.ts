import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import { NO_LENGTH_GUARD_INDEX_ZERO_DOCUMENTATION } from "../../src/docs/no-length-guard-index-zero.js";
import rule from "../../src/rules/no-length-guard-index-zero.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

const PUBLIC_MATCH = NO_LENGTH_GUARD_INDEX_ZERO_DOCUMENTATION.examples[0];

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
        filename: "src/already-fixed-public-example.ts",
        code: PUBLIC_MATCH.fixedFiles[0].source,
      },
      {
        filename: "src/already-fixed-bracket.ts",
        code: `
          export function head(items: readonly string[]): string | null {
            return items[0] ?? null;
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
        output: null,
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
        output: null,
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
        output: null,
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
        output: null,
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
        output: null,
        errors: [{ messageId: "noLengthGuardIndexZero" }],
      },
      {
        filename: "src/ternary-fallback.ts",
        code: `
          export function onlyLanguage(languages: readonly string[]): string | null {
            return languages.length === 1 ? (languages[0] ?? null) : null;
          }
        `,
        output: null,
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
        output: null,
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
        output: null,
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
        output: `
          export function atBang(items: readonly string[]): string | null {
            return items.at(0) ?? null;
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
        output: null,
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
        output: null,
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
        output: `
          export function head<T extends string>(items: readonly T[]): T | null {
            return items[0] ?? null;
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
        output: null,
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
        output: null,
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
        output: `
          export function suppressed(items: readonly string[]): string | null {
            // eslint-disable-next-line @sarj/no-length-guard-index-zero -- intentional boundary
            return items[0] ?? null;
          }
        `,
        errors: [{ messageId: "noLengthGuardIndexZero", line: 4 }],
      },
      {
        name: "autofixes positive ternary guard forms under noUncheckedIndexedAccess",
        filename: "src/autofix-ternary-positive.ts",
        code: [
          "export function variants(items: readonly string[], fallback: string): readonly string[] {",
          "  return [",
          "    items.length > 0 ? items[0]! : fallback,",
          "    items.length >= 1 ? items[0]! : fallback,",
          "    items.length !== 0 ? items[0]! : fallback,",
          "    items.length != 0 ? items[0]! : fallback,",
          "    items.length ? items[0]! : fallback,",
          "    0 < items.length ? items[0]! : fallback,",
          "    items.length > 0 ? items.at(0)! : fallback,",
          "  ];",
          "}",
        ].join("\n"),
        output: [
          "export function variants(items: readonly string[], fallback: string): readonly string[] {",
          "  return [",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items.at(0) ?? fallback,",
          "  ];",
          "}",
        ].join("\n"),
        errors: Array.from({ length: 7 }, () => ({ messageId: "noLengthGuardIndexZero" })),
      },
      {
        name: "autofixes negative ternary guard forms under noUncheckedIndexedAccess",
        filename: "src/autofix-ternary-negative.ts",
        code: [
          "export function variants(items: readonly string[], fallback: string): readonly string[] {",
          "  return [",
          "    items.length === 0 ? fallback : items[0]!,",
          "    items.length == 0 ? fallback : items[0]!,",
          "    items.length <= 0 ? fallback : items[0]!,",
          "    items.length < 1 ? fallback : items[0]!,",
          "    !items.length ? fallback : items[0]!,",
          "    items.length === 0 ? fallback : items.at(0)!,",
          "  ];",
          "}",
        ].join("\n"),
        output: [
          "export function variants(items: readonly string[], fallback: string): readonly string[] {",
          "  return [",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items[0] ?? fallback,",
          "    items.at(0) ?? fallback,",
          "  ];",
          "}",
        ].join("\n"),
        errors: Array.from({ length: 6 }, () => ({ messageId: "noLengthGuardIndexZero" })),
      },
      {
        name: "autofixes adjacent and if-else early returns for both guard polarities",
        filename: "src/autofix-early-return.ts",
        code: [
          "export function negInline(items: readonly string[], fallback: string): string {",
          "  if (items.length === 0) return fallback;",
          "  return items[0]!;",
          "}",
          "export function negBlock(items: readonly string[], fallback: string): string {",
          "  if (!items.length) {",
          "    return fallback;",
          "  }",
          "  return items.at(0)!;",
          "}",
          "export function posBlock(items: readonly string[], fallback: string): string {",
          "  if (items.length > 0) {",
          "    return items[0]!;",
          "  }",
          "  return fallback;",
          "}",
          "export function posInline(items: readonly string[], fallback: string): string {",
          "  if (items.length >= 1) return items[0]!;",
          "  return fallback;",
          "}",
          "export function posElse(items: readonly string[], fallback: string): string {",
          "  if (items.length > 0) {",
          "    return items[0]!;",
          "  } else {",
          "    return fallback;",
          "  }",
          "}",
          "export function negElse(items: readonly string[], fallback: string): string {",
          "  if (items.length === 0) {",
          "    return fallback;",
          "  } else {",
          "    return items[0]!;",
          "  }",
          "}",
        ].join("\n"),
        output: [
          "export function negInline(items: readonly string[], fallback: string): string {",
          "  return items[0] ?? fallback;",
          "}",
          "export function negBlock(items: readonly string[], fallback: string): string {",
          "  return items.at(0) ?? fallback;",
          "}",
          "export function posBlock(items: readonly string[], fallback: string): string {",
          "  return items[0] ?? fallback;",
          "}",
          "export function posInline(items: readonly string[], fallback: string): string {",
          "  return items[0] ?? fallback;",
          "}",
          "export function posElse(items: readonly string[], fallback: string): string {",
          "  return items[0] ?? fallback;",
          "}",
          "export function negElse(items: readonly string[], fallback: string): string {",
          "  return items[0] ?? fallback;",
          "}",
        ].join("\n"),
        errors: Array.from({ length: 6 }, () => ({ messageId: "noLengthGuardIndexZero" })),
      },
      {
        name: "autofixes boolean elements, member receivers, and union of arrays",
        filename: "src/autofix-receivers-and-types.ts",
        code: [
          "export function firstFlag(flags: readonly boolean[]): boolean {",
          "  return flags.length > 0 ? flags[0]! : false;",
          "}",
          "export function firstStateItem(state: { readonly rows: readonly string[] }): string | null {",
          "  if (state.rows.length === 0) return null;",
          "  return state.rows[0]!;",
          "}",
          "export function firstUnion(items: readonly string[] | readonly number[]): string | number | null {",
          "  return items.length > 0 ? items[0]! : null;",
          "}",
        ].join("\n"),
        output: [
          "export function firstFlag(flags: readonly boolean[]): boolean {",
          "  return flags[0] ?? false;",
          "}",
          "export function firstStateItem(state: { readonly rows: readonly string[] }): string | null {",
          "  return state.rows[0] ?? null;",
          "}",
          "export function firstUnion(items: readonly string[] | readonly number[]): string | number | null {",
          "  return items[0] ?? null;",
          "}",
        ].join("\n"),
        errors: Array.from({ length: 3 }, () => ({ messageId: "noLengthGuardIndexZero" })),
      },
      {
        name: "parenthesizes low-precedence and mixed-logical fallbacks on the right of ??",
        filename: "src/autofix-parenthesization.ts",
        code: [
          "export function fallbacks(items: readonly string[], a: string, b: string, flag: boolean): readonly (string | (() => string))[] {",
          "  let slot = '';",
          "  return [",
          "    items.length > 0 ? items[0]! : a || b,",
          "    items.length > 0 ? items[0]! : a && b,",
          "    items.length > 0 ? items[0]! : flag ? a : b,",
          "    items.length > 0 ? items[0]! : () => a,",
          "    items.length > 0 ? items[0]! : (slot = a),",
          "    items.length > 0 ? items[0]! : a ?? b,",
          "    items.length > 0 ? items[0]! : (a || b) ?? slot,",
          "  ];",
          "}",
        ].join("\n"),
        output: [
          "export function fallbacks(items: readonly string[], a: string, b: string, flag: boolean): readonly (string | (() => string))[] {",
          "  let slot = '';",
          "  return [",
          "    items[0] ?? (a || b),",
          "    items[0] ?? (a && b),",
          "    items[0] ?? (flag ? a : b),",
          "    items[0] ?? (() => a),",
          "    items[0] ?? (slot = a),",
          "    items[0] ?? a ?? b,",
          "    items[0] ?? (a || b) ?? slot,",
          "  ];",
          "}",
        ].join("\n"),
        errors: Array.from({ length: 7 }, () => ({ messageId: "noLengthGuardIndexZero" })),
      },
      {
        name: "autofixes nested ternaries cleanly across passes",
        filename: "src/autofix-nested-ternary.ts",
        code: "export const pick = (a: readonly string[], b: readonly string[]): string => a.length > 0 ? a[0]! : b.length > 0 ? b[0]! : 'none';\n",
        output: "export const pick = (a: readonly string[], b: readonly string[]): string => a[0] ?? (b[0] ?? 'none');\n",
        recursive: true,
        errors: [{ messageId: "noLengthGuardIndexZero" }, { messageId: "noLengthGuardIndexZero" }],
      },
      {
        name: "preserves CRLF line endings, Unicode separators in strings, and surrounding comments",
        filename: "src/autofix-physical-lines.ts",
        code:
          "export function pick(items: readonly string[]): string {\r\n" +
          "  const sep = \"a\u2028b\u2029c\";\r\n" +
          "  // leading\r\n" +
          "  if (items.length === 0) return sep;\r\n" +
          "  return items[0]!; // trailing\r\n" +
          "}\r\n",
        output:
          "export function pick(items: readonly string[]): string {\r\n" +
          "  const sep = \"a\u2028b\u2029c\";\r\n" +
          "  // leading\r\n" +
          "  return items[0] ?? sep; // trailing\r\n" +
          "}\r\n",
        errors: [{ messageId: "noLengthGuardIndexZero" }],
      },
      {
        name: "preserves ASI style when return statements omit semicolons",
        filename: "src/autofix-asi.ts",
        code: "export function pick(items: readonly string[]): string | null {\n  if (items.length === 0) return null\n  return items[0]!\n}\n",
        output: "export function pick(items: readonly string[]): string | null {\n  return items[0] ?? null\n}\n",
        errors: [{ messageId: "noLengthGuardIndexZero" }],
      },
      {
        name: "bails out on singleton ternary and singleton positive early-return guards",
        filename: "src/bailout-singleton.ts",
        code: [
          "export function ternaryPos(items: readonly string[]): string | null {",
          "  return items.length === 1 ? items[0]! : null;",
          "}",
          "export function ternaryNeg(items: readonly string[]): string | null {",
          "  return items.length !== 1 ? null : items[0]!;",
          "}",
          "export function earlyPos(items: readonly string[]): string | null {",
          "  if (items.length === 1) {",
          "    return items[0]!;",
          "  }",
          "  return null;",
          "}",
        ].join("\n"),
        output: null,
        errors: [
          { messageId: "noSingletonLengthGuardIndexZero" },
          { messageId: "noSingletonLengthGuardIndexZero" },
          { messageId: "noSingletonLengthGuardIndexZero" },
        ],
      },
      {
        name: "bails out on compound conditions in ternary and early-return guards",
        filename: "src/bailout-compound-condition.ts",
        code: [
          "export function ternaryAnd(items: readonly string[], ready: boolean): string | null {",
          "  return ready && items.length > 0 ? items[0]! : null;",
          "}",
          "export function ternaryOr(items: readonly string[], blocked: boolean): string | null {",
          "  return blocked || items.length === 0 ? null : items[0]!;",
          "}",
          "export function ifAnd(items: readonly string[], ready: boolean): string | null {",
          "  if (ready && items.length > 0) return items[0]!;",
          "  return null;",
          "}",
        ].join("\n"),
        output: null,
        errors: [
          { messageId: "noLengthGuardIndexZero" },
          { messageId: "noLengthGuardIndexZero" },
          { messageId: "noLengthGuardIndexZero" },
        ],
      },
      {
        name: "bails out on interior comments inside ternary or between adjacent statements",
        filename: "src/bailout-comments.ts",
        code: [
          "export function ternaryComment(items: readonly string[]): string | null {",
          "  return items.length > 0 /* non-empty */ ? items[0]! : null;",
          "}",
          "export function betweenComment(items: readonly string[]): string | null {",
          "  if (items.length === 0) return null;",
          "  // keep rationale",
          "  return items[0]!;",
          "}",
          "export function trailingIfComment(items: readonly string[]): string | null {",
          "  if (items.length === 0) return null; // empty",
          "  return items[0]!;",
          "}",
          "export function insideBlockComment(items: readonly string[]): string | null {",
          "  if (items.length > 0) {",
          "    // head",
          "    return items[0]!;",
          "  }",
          "  return null;",
          "}",
        ].join("\n"),
        output: null,
        errors: Array.from({ length: 4 }, () => ({ messageId: "noLengthGuardIndexZero" })),
      },
      {
        name: "bails out on wrapped reads, bare return, intervening statements, and multi-statement blocks",
        filename: "src/bailout-shapes.ts",
        code: [
          "export function wrappedCall(items: readonly string[], fn: (v: string) => string): string | null {",
          "  return items.length > 0 ? fn(items[0]!) : null;",
          "}",
          "export function erasedReceiver(items: readonly string[]): string | null {",
          "  return items.length > 0 ? (items as readonly string[])[0]! : null;",
          "}",
          "export function castPositive(items: readonly string[]): unknown {",
          "  return items.length > 0 ? items[0]! as unknown : null;",
          "}",
          "export function bareReturn(items: readonly string[]): string | undefined {",
          "  if (items.length === 0) return;",
          "  return items[0]!;",
          "}",
          "export function interveningStatement(items: readonly string[], log: () => void): string | null {",
          "  if (items.length === 0) return null;",
          "  log();",
          "  return items[0]!;",
          "}",
          "export function multiStatementBlock(items: readonly string[], log: () => void): string | null {",
          "  if (items.length > 0) {",
          "    log();",
          "    return items[0]!;",
          "  }",
          "  return null;",
          "}",
        ].join("\n"),
        output: null,
        errors: Array.from({ length: 6 }, () => ({ messageId: "noLengthGuardIndexZero" })),
      },
    ],
  }),
);

const POLICY_ROOT = mkdtempSync(join(tmpdir(), "no-length-guard-index-zero-"));
afterAll(() => rmSync(POLICY_ROOT, { recursive: true, force: true }));

function makeProject(name: string, compilerOptions: Readonly<Record<string, unknown>>): string {
  const directory = join(POLICY_ROOT, name);
  mkdirSync(directory, { recursive: true });
  writeFileSync(
    join(directory, "tsconfig.json"),
    JSON.stringify({ compilerOptions: { strict: true, noEmit: true, types: [], ...compilerOptions } }),
  );
  return directory;
}

const ES2022_CHECKED_OFF = makeProject("es2022-unchecked-off", {
  target: "ES2022",
  lib: ["ES2022"],
  noUncheckedIndexedAccess: false,
});
const ES2020_NO_AT = makeProject("es2020-no-at", {
  target: "ES2020",
  lib: ["ES2020"],
  noUncheckedIndexedAccess: false,
});
const ES2020_DOM = makeProject("es2020-dom", {
  target: "ES2020",
  lib: ["ES2020", "DOM"],
  noUncheckedIndexedAccess: false,
});

ruleTester().run("no-length-guard-index-zero compiler-option guards", rule, {
  valid: [],
  invalid: [
    {
      name: "emits .at(0) ?? fallback when noUncheckedIndexedAccess is false and ES2022 lib defines at",
      filename: join(ES2022_CHECKED_OFF, "es2022.ts"),
      cwd: ES2022_CHECKED_OFF,
      settings: { sarj: { typeAware: true } },
      code: [
        "export function ternary(items: readonly string[]): string | null {",
        "  return items.length > 0 ? items[0]! : null;",
        "}",
        "export function early(items: readonly string[]): string | null {",
        "  if (items.length === 0) return null;",
        "  return items[0]!;",
        "}",
        "export function alreadyAt(items: readonly string[]): string | null {",
        "  if (items.length === 0) return null;",
        "  return items.at(0)!;",
        "}",
      ].join("\n"),
      output: [
        "export function ternary(items: readonly string[]): string | null {",
        "  return items.at(0) ?? null;",
        "}",
        "export function early(items: readonly string[]): string | null {",
        "  return items.at(0) ?? null;",
        "}",
        "export function alreadyAt(items: readonly string[]): string | null {",
        "  return items.at(0) ?? null;",
        "}",
      ].join("\n"),
      errors: [
        { messageId: "noLengthGuardIndexZero" },
        { messageId: "noLengthGuardIndexZero" },
        { messageId: "noLengthGuardIndexZero" },
      ],
    },
    {
      name: "bails out on heterogeneous tuple bracket access when noUncheckedIndexedAccess is false",
      filename: join(ES2022_CHECKED_OFF, "tuple.ts"),
      cwd: ES2022_CHECKED_OFF,
      settings: { sarj: { typeAware: true } },
      code: [
        "export function firstTuple(pair: readonly [string, number]): string | null {",
        "  if (pair.length === 0) return null;",
        "  return pair[0]!;",
        "}",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "noLengthGuardIndexZero" }],
    },
    {
      name: "bails out when noUncheckedIndexedAccess is false and lib lacks Array.prototype.at",
      filename: join(ES2020_NO_AT, "es2020.ts"),
      cwd: ES2020_NO_AT,
      settings: { sarj: { typeAware: true } },
      code: [
        "export function head(items: readonly string[]): string | null {",
        "  if (items.length === 0) return null;",
        "  return items[0]!;",
        "}",
        "export function ternaryHead(items: readonly string[]): string | null {",
        "  return items.length > 0 ? items[0]! : null;",
        "}",
      ].join("\n"),
      output: null,
      errors: [
        { messageId: "noLengthGuardIndexZero" },
        { messageId: "noLengthGuardIndexZero" },
      ],
    },
    {
      name: "emits [0] ?? fallback for DOM array-likes even without noUncheckedIndexedAccess or ES2022 at",
      filename: join(ES2020_DOM, "dom.ts"),
      cwd: ES2020_DOM,
      settings: { sarj: { typeAware: true } },
      code: [
        "export function firstFile(files: FileList): File | null {",
        "  if (files.length === 0) return null;",
        "  return files[0]!;",
        "}",
        "export function firstNode(nodes: NodeListOf<Element>): Element | null {",
        "  return nodes.length > 0 ? nodes[0]! : null;",
        "}",
        "export function firstElement(elements: HTMLCollection): Element | null {",
        "  if (elements.length > 0) {",
        "    return elements[0]!;",
        "  }",
        "  return null;",
        "}",
      ].join("\n"),
      output: [
        "export function firstFile(files: FileList): File | null {",
        "  return files[0] ?? null;",
        "}",
        "export function firstNode(nodes: NodeListOf<Element>): Element | null {",
        "  return nodes[0] ?? null;",
        "}",
        "export function firstElement(elements: HTMLCollection): Element | null {",
        "  return elements[0] ?? null;",
        "}",
      ].join("\n"),
      errors: [
        { messageId: "noLengthGuardIndexZero" },
        { messageId: "noLengthGuardIndexZero" },
        { messageId: "noLengthGuardIndexZero" },
      ],
    },
  ],
});

it("declares safe autofix metadata and executes the documented examples", async () => {
  expect(RULES["no-length-guard-index-zero"].documentation.autofix).toBe("safe");
  await expect(verifyRuleExamples(RULES["no-length-guard-index-zero"])).resolves.toBeGreaterThan(0);
});
