import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-percent-in-name.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const namePercent = (name: string, example: string) => ({ messageId: "namePercent" as const, data: { name, example } });

ruleTester({ lang: "tsx" }).run("require-percent-in-name", rule, {
  valid: [
    { name: "a fraction", code: `const successRate = total === 0 ? 0 : passed / total;` },
    { name: "a name that says percent", code: `const successRatePercent = (passed / total) * 100;` },
    { name: "a short name that says percent", code: `const ratePct = (passed / total) * 100;` },
    { name: "a fraction rounded to two digits", code: `const ratio = Math.round((width / height) * 100) / 100;` },
    { name: "another factor", code: `const rate = (bytes / elapsedMs) * 1000;` },
    { name: "no division of unknown values", code: `const share = (limit / 100) * 100;` },
    { name: "cents, not percent", code: `const hourlyRate = (amount / hours) * 100;` },
    { name: "an amount in cents", code: `const rate = price * 100;` },
    { name: "a word that is no fraction", code: `const score = (passed / total) * 100;` },
    { name: "a comment beside it", code: `const share = (part / whole) * 100; // 0 to 100` },
    { name: "a comment above it", code: `/** Percent of all calls. */\nfunction share(part: number, whole: number) { return (part / whole) * 100; }` },
    { name: "a comment on the type member", code: `interface Row {\n  /** 0–100 */\n  share: number;\n}\nconst row: Row = { share: (part / whole) * 100 };` },
    { name: "a type that says it", code: `const share: Percent = ((part / whole) * 100) as Percent;` },
    { name: "a result type that says it", code: `function share(part: number, whole: number): Percent { return (part / whole) * 100; }` },
    { name: "printed with a percent sign", code: "const share = (part / whole) * 100; const style = { width: `${share}%` }; const text = `${share.toFixed(1)}%`;" },
    { name: "rendered with a percent sign", code: `function Share() { const share = (part / whole) * 100; return <b>{Math.round(share)}%</b>; }` },
    { name: "a key of another program", code: `send({ success_rate: (passed / total) * 100, "error-rate": (failed / total) * 100 });` },
    { name: "a callback without a name", code: `const rates = rows.map((row) => (row.passed / row.total) * 100);` },
    { name: "a shadowed Math", code: `function f(Math: Rounder) { const share = Math.round((part / whole) * 100); return share; }` },
    { name: "an Arabic percent sign", code: `function Share() { const share = (part / whole) * 100; return <b>{share}٪</b>; }` },
    { name: "joined with a percent sign", code: `const share = (part / whole) * 100; const text = share.toFixed(1) + "%";` },
    { name: "a key beside one of another program", code: `reply({ rate: (passed / total) * 100, not_resolved: open });` },
    { name: "amounts per unit in cents", code: `const monthlyRate = (annual / months) * 100; const unitRate = (total / count) * 100;` },
    { name: "one divided by time", code: `const rate = 100 / elapsedSeconds;` },
    { name: "a quotient that is part of an amount", code: `const shippingRate = (base + extra / count) * 100;` },
    { name: "the whole from a part", code: `const share = fee / (feeLevel / 100);` },
    { name: "a constant that is no hundred", code: `const PERCENT = 1 / 100; const share = (part / whole) * PERCENT;` },
    { name: "a comparison", code: `const progress = (done / total) * 100 > 50;` },
    { name: "the result of a nested function", code: `function share() { const inner = () => { return (part / whole) * 100; }; return inner; }` },
    { name: "a test", code: `const share = (part / whole) * 100;`, filename: "/src/share.test.ts" },
  ],
  invalid: [
    { name: "a variable", code: `const successRate = (passed / total) * 100;`, errors: [namePercent("successRate", "successRatePercent")] },
    { name: "the factor in front", code: `const rate = (100 * passed) / total;`, errors: 1 },
    { name: "rounded, limited and with a fallback", code: `const share = total > 0 ? Math.min(100, Math.max(0, Math.round((part / total) * 100))) : null;`, errors: 1 },
    { name: "one decimal", code: `const share = Math.round((part / total) * 1000) / 10;`, errors: 1 },
    { name: "text with one decimal", code: `const share = ((part / total) * 100).toFixed(1);`, errors: 1 },
    { name: "a number made from that text", code: `const share = Number(((part / total) * 100).toFixed(1));`, errors: 1 },
    { name: "what remains", code: `const coverage = 100 - (missed / total) * 100; const accuracy = (1 - wrong / total) * 100;`, errors: 2 },
    { name: "weighted parts", code: `const rate = ((full + half * 0.5) / total) * 100;`, errors: 1 },
    { name: "a constant of this file", code: `const FULL = 100; const share = (part / total) * FULL;`, errors: 1 },
    { name: "a constant of another file", code: `import { PERCENT } from "./scale.js"; const share = (part * PERCENT) / total;`, errors: 1 },
    { name: "an object key", code: `rows.map((row) => ({ ...row, pickupRate: row.total === 0 ? null : (row.answered / row.total) * 100 }));`, errors: [namePercent("pickupRate", "pickupRatePercent")] },
    { name: "a function, once", code: `function rateOf(a: number, b: number): number | null { if (b > 9) return (a / b) * 100; return (a / b) * 100; }`, errors: [namePercent("rateOf", "ratePercentOf")] },
    { name: "an arrow function", code: `const share = (part: number, whole: number) => (part / whole) * 100;`, errors: 1 },
    { name: "a method", code: `class Board { share() { return (this.part / this.whole) * 100; } }`, errors: 1 },
    { name: "a constant in capitals and a name with underscores", code: `const PAID_SHARE = (PAID / PRICE) * 100; const paid_share = (paid / price) * 100;`, errors: [namePercent("PAID_SHARE", "PAID_SHARE_PERCENT"), namePercent("paid_share", "paid_share_percent")] },
    { name: "one use without a percent sign", code: "const share = (part / whole) * 100; const text = `${share}%`; if (share > 50) warn(text);", errors: 1 },
    { name: "an exported variable, which others read without the sign", code: "export const share = (part / whole) * 100; log(`${share}%`);", errors: 1 },
    { name: "a percent sign elsewhere in the function", code: `function share(a: number, b: number) { log("share of %s", a); return (a / b) * 100; }`, errors: 1 },
    { name: "a promise", code: `async function winRate(): Promise<number | null> { return (won / played) * 100; }`, errors: 1 },
    { name: "a limit in front", code: `const share = Math.min(cap, part / whole) * 100;`, errors: 1 },
    { name: "Of in capitals", code: `const RATE_OF = (a: number, b: number) => (a / b) * 100;`, errors: [namePercent("RATE_OF", "RATE_PERCENT_OF")] },
    { name: "a comment with another number of percent", code: `// 10% of the calls are sampled, in batches of 100 rows.\nconst hitRate = (hits / calls) * 100;`, errors: 1 },
    { name: "a comment about something else", code: `// Calls of this week.\nconst share = (part / whole) * 100;`, errors: 1 },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-percent-in-name"])).resolves.toBeGreaterThan(0);
});
