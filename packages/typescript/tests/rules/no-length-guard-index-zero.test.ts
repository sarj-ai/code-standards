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
        errors: [{ messageId: "noLengthGuardIndexZero" }],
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
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-length-guard-index-zero"])).resolves.toBeGreaterThan(0);
});
