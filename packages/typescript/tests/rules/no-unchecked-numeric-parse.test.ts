import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unchecked-numeric-parse.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed, untyped } from "./_tester.js";

ruleTester().run(
  "no-unchecked-numeric-parse (untyped)",
  rule,
  untyped({
    valid: [
      {
        filename: "src/untyped.ts",
        code: `
          export function parsePort(raw: string): number {
            return Number.parseInt(raw, 10);
          }
        `,
      },
    ],
    invalid: [],
  }),
);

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
        filename: "src/checked-object-is-nan.ts",
        code: `
          export function parseWithObjectIs(raw: string): number {
            const parsed = Number.parseInt(raw, 10);
            if (Object.is(NaN, parsed)) return 0;
            return parsed;
          }
        `,
      },
      {
        filename: "src/checked-relational-negated.ts",
        code: `
          export function parsePositive(raw: string): number {
            const parsed = Number.parseInt(raw, 10);
            if (!(parsed > 0)) return 0;
            return parsed;
          }
        `,
      },
      {
        filename: "src/checked-relational-ternary.ts",
        code: `
          export function parsePositiveOrDefault(raw: string): number {
            const parsed = Number.parseInt(raw, 10);
            return parsed > 0 ? parsed : 20;
          }
        `,
      },
      {
        filename: "src/checked-relational-disjunction.ts",
        code: `
          export function parseRating(raw: string): number | null {
            const n = Number(raw);
            if (n === 0 || n === 1 || n === 2) return n;
            return null;
          }
        `,
      },
      {
        filename: "src/checked-relational-only-reads.ts",
        code: `
          export function isInRange(raw: string, min: number, max: number): boolean {
            const parsed = Number.parseInt(raw, 10);
            return parsed >= min && parsed <= max;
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
        filename: "src/number-format-roundtrip.ts",
        code: `
          export function roundValues(cost: number): [number, number] {
            return [Number(cost.toFixed(6)), Number(cost.toPrecision(4))];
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
        filename: "src/regex-guard-early-return.ts",
        code: `
          export function inRange(value: string, min: number, max: number): boolean {
            if (!/^\\d+$/u.test(value)) return false;
            const parsed = Number(value);
            return parsed >= min && parsed <= max;
          }
        `,
      },
      {
        filename: "src/regex-guard-or-shortcircuit.ts",
        code: `
          export function withinWindow(ts: string | null, now: number): boolean {
            if (ts === null || !/^\\d+$/u.test(ts) || Math.abs(now - Number(ts) * 1000) > 60_000) return false;
            return true;
          }
        `,
      },
      {
        filename: "src/regex-guard-nullish-and-prefix-slice.ts",
        code: `
          const REF = /^t[1-9][0-9]*$/u;
          export function lookup(parts: string[], ref: string, items: string[]): [number | null, string | undefined] {
            const n = /^[1-9][0-9]{0,15}$/u.test(parts[3] ?? "") ? Number(parts[3]) : null;
            const item = REF.test(ref) ? items[Number(ref.slice(1)) - 1] : undefined;
            return [n, item];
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
        filename: "src/regex-capture-destructured-and-hex.ts",
        code: `
          const LINE = /^cmd (\\d+)$/u;
          export function parseLineAndFlags(text: string, header: string): [number | null, number | null] {
            const [, ms] = LINE.exec(text) ?? [];
            const parsedMs = ms === undefined ? null : Number(ms);
            const match = header.match(/^00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$/u);
            if (!match) return [parsedMs, null];
            const [, , , flags] = match;
            return [parsedMs, Number.parseInt(flags, 16) & 1];
          }
        `,
      },
      {
        filename: "src/regex-capture-match-all.ts",
        code: `
          export function sumItems(text: string): number {
            let total = 0;
            for (const [, count] of text.matchAll(/(\\d+) items/gu)) total += Number(count);
            const extra = [...text.matchAll(/(?<count>\\d+) more/gu)].map((m) => Number(m.groups?.["count"]));
            return total + extra.length;
          }
        `,
      },
      {
        filename: "src/regex-capture-replace-and-digits.ts",
        code: `
          const WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];
          export function transformText(path: string, cmd: string, text: string): [string, string, string] {
            const decoded = path.replaceAll(/%([0-9a-f]{2})/giu, (_, hex: string) =>
              String.fromCharCode(Number.parseInt(hex, 16)),
            );
            const clamped = cmd.replaceAll(/(--max=)(\\d+)/gu, (_, flag: string, mb: string) =>
              \`\${flag}\${Math.min(Number(mb), 4096)}\`,
            );
            const spelled = text.replace(/[0-9]+/gu, (digits) =>
              [...digits].map((d) => WORDS[Number(d)]).join(" "),
            );
            return [decoded, clamped, spelled];
          }
        `,
      },
      {
        filename: "src/regex-capture-dynamic-and-wrappers.ts",
        code: `
          const MONTH = "(?:jan|feb)";
          export function parseDynamic(text: string, url: string | null, v: unknown, ts: string): number[] {
            const m = new RegExp(String.raw\`\\b(\\d{1,2})\\s*\${MONTH}\\b\`, "iu").exec(text);
            const a = m ? Number(m[1]) : 0;
            const num = url === null ? undefined : /\\/pull\\/(\\d+)$/u.exec(url)?.[1];
            const b = num !== undefined ? Number(num) : 0;
            const err = typeof v === "string" && /^err_([1-5][0-9]{2})$/u.exec(v);
            const c = err ? Number(err[1]) : 0;
            const pick = /^#?([1-9])$/u.exec(text)?.[1];
            const d = pick ? Number(pick) - 1 : 0;
            const micros = /\\.\\d{3}(\\d{0,3})/.exec(ts)?.[1] ?? "";
            const e = Number(micros.padEnd(3, "0"));
            const dm = /(\\d{1,2})\\/(\\d{1,2})(?:\\/(20\\d{2}|\\d{2}))?/u.exec(text);
            const f = dm?.[3] ? Number(dm[3].length === 2 ? \`20\${dm[3]}\` : dm[3]) : 0;
            return [a, b, c, d, e, f];
          }
        `,
      },
      {
        filename: "src/post-arithmetic-and-array-validation.ts",
        code: `
          export function parseRateLimit(resetHeader: string, after: number, now: number, cond: boolean): number {
            const reset = Number(resetHeader) * 1000;
            if (Number.isFinite(reset)) return Math.max(0, reset - now);
            const maybeReset = cond ? Number(resetHeader) * 1000 : NaN;
            const valid = [after, maybeReset].filter((d) => Number.isFinite(d) && d > now);
            return valid[0] ?? 0;
          }
        `,
      },
      {
        filename: "src/array-every-and-destructured-map.ts",
        code: `
          export function parsePair(line: string, aRaw: string, bRaw: string): number {
            const a = Number.parseInt(aRaw, 10);
            const b = Number.parseInt(bRaw, 10);
            if (![a, b].every(Number.isSafeInteger)) return 0;
            const [seconds = Number.NaN, changes = Number.NaN] = line.split(" ").map((f) => Number(f));
            if (!(seconds > 0) || !Number.isInteger(changes)) throw new Error("bad");
            return a + b + seconds + changes;
          }
        `,
      },
      {
        filename: "src/schema-validation.ts",
        code: `
          declare const TimeSchema: { parse(v: unknown): number };
          declare const ItemSchema: { safeParse(v: unknown): { success: boolean } };
          declare const Schema: { decodeResult<T>(s: T): (v: unknown) => unknown };
          declare const PortSchema: object;
          export function validateThroughSchemas(raw: string): unknown {
            const t = TimeSchema.parse(Number(raw) * 1000);
            const item = ItemSchema.safeParse({ count: Number(raw) });
            const port = Schema.decodeResult(PortSchema)(Number(raw));
            return [t, item, port];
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
      {
        filename: "src/cyclic-regex-alias-no-crash.ts",
        code: `
          export function parseCyclic(raw: string): number {
            const a: RegExp = b;
            const b: RegExp = a;
            if (a.test(raw)) return Number(raw);
            return 0;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/nan-bypass-less-than.ts",
        code: `
          export function parseNonNegative(raw: string): number {
            const x = Number.parseInt(raw, 10);
            if (x < 0) return 0;
            return x;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/nan-bypass-range-disjunction.ts",
        code: `
          export function parseBounded(raw: string): number {
            const x = Number.parseInt(raw, 10);
            if (x < 0 || x > 100) return 0;
            return x;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/nan-bypass-not-equal.ts",
        code: `
          export function parseNonZero(raw: string): number {
            const x = Number.parseInt(raw, 10);
            if (x !== 0) return x;
            return 1;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/nan-bypass-equal-alternate.ts",
        code: `
          export function parseOrNull(raw: string): number | null {
            const x = Number.parseInt(raw, 10);
            return x === 0 ? null : x + 1;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/object-is-zero-does-not-check-nan.ts",
        code: `
          export function parseWithWrongObjectIs(raw: string): number {
            const x = Number.parseInt(raw, 10);
            if (Object.is(x, 0)) return 0;
            return x;
          }
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/zod-transform-still-flagged.ts",
        code: `
          declare const z: { string(): { transform<T>(fn: (val: string) => T): unknown } };
          export const schema = z.string().transform((val) => Number.parseInt(val, 10));
        `,
        errors: [{ messageId: "noUncheckedNumericParse" }],
      },
      {
        filename: "src/json-parse-not-a-schema.ts",
        code: `
          export function parseThroughJson(raw: string): unknown {
            return JSON.parse(String(Number(raw)));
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
