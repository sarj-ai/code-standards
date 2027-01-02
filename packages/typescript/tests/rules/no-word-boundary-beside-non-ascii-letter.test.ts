import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-word-boundary-beside-non-ascii-letter.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const errors = [{ messageId: "asciiBoundary" }];

ruleTester({ lang: "ts" }).run("no-word-boundary-beside-non-ascii-letter", rule, withDefaults({ filename: "src/replies.ts" }, {
  valid: [
    { name: "an English word", code: String.raw`/\b(?:yes|no)\b/iu.test(reply);` },
    { name: "Unicode lookarounds", code: String.raw`/(?<!\p{L})(?:yes|نعم)(?!\p{L})/u.test(reply);` },
    { name: "Arabic without a boundary beside it", code: String.raw`/نعم|\byes\b|لا/u.test(reply);` },
    { name: "a space between the word and the boundary", code: String.raw`/نعم \byes\b/u.test(reply);` },
    { name: "a digit that must touch the letter", code: String.raw`/\d+\bريال/u.test(price); /[\d.]\b(?:ريال|دولار)/u.test(price); /ص\b\d/u.test(price);` },
    { name: "a digit that a lookbehind requires", code: String.raw`/(?<=\d)\bريال/u.test(price);` },
    { name: "a digit outside the group", code: String.raw`/\d+(?:SAR|\bريال)/u.test(price); /(\d+)(\bريال)/u.test(price); /(?:نعم\b)ok/u.test(reply);` },
    { name: "a digit before an optional character", code: String.raw`/\d+%?\bريال/u.test(price); /\d+(?:%|\s)*?\bريال/u.test(price);` },
    { name: "a range without letters", code: String.raw`/\b[\u2010-\u2015]/u.test(reply);` },
    { name: "a Latin script", code: String.raw`/\b\p{Script=Latin}+\b/u.test(reply);` },
    { name: "a name that is not text", code: String.raw`/(?<é>[a-z])\b-\b\k<é>/u.test(reply); /[\\u0646]\b/u.test(reply);` },
    { name: "another way to end the word", code: String.raw`/نعم(?:\b|$|\s)/u.test(reply);` },
    { name: "a backspace in a class", code: String.raw`/[\b]نعم/u.test(reply);` },
    { name: "an escaped backslash", code: String.raw`/\\bنعم/u.test(reply);` },
    { name: "not a word boundary", code: String.raw`/\Bنعم\B/u.test(reply);` },
    { name: "punctuation and symbols", code: String.raw`/\byes\b؟/u.test(reply); /\b(?:SAR|€)/u.test(price);` },
    { name: "a negated class", code: String.raw`/\b[^ء-ي]+\b/u.test(reply);` },
    { name: "a letter property", code: String.raw`/\b\p{L}/gu.test(title);` },
    { name: "a negative lookahead", code: String.raw`/\b(?!نعم)\w+/u.test(reply);` },
    { name: "a dynamic pattern", code: "new RegExp(`\\\\b${word}\\\\b`, 'u').test(reply);" },
    { name: "a local RegExp", code: String.raw`class RegExp {} new RegExp("\\bنعم\\b");` },
    { name: "the v flag", code: String.raw`/\bنعم\b/v.test(reply);` },
    { name: "an escaped ASCII letter", code: String.raw`/\b\u0041\x42\b/u.test(reply);` },
    { name: "a very deep or long pattern", code: `/\\b${"(".repeat(3000)}é${")".repeat(3000)}/u.test(reply); /\\b(?:${"é|".repeat(6000)}é)/u.test(reply);` },
    { name: "a generated file", code: String.raw`/\bنعم\b/u.test(reply);`, filename: "src/generated/replies.ts" },
  ],
  invalid: [
    { name: "a word", code: String.raw`/\bنعم\b/u.test(reply);`, errors },
    { name: "the start of a word", code: String.raw`/\bنعم/.test(reply);`, errors },
    { name: "the end of a word", code: String.raw`/نعم\b/.test(reply);`, errors },
    { name: "one alternative of a group", code: String.raw`/^(?:yes|ok|نعم)\b/iu.test(reply);`, errors },
    { name: "a nested group", code: String.raw`/\b(?<answer>(?:no|(لا))+)\s/u.test(reply);`, errors },
    { name: "a repeated letter", code: String.raw`/لا+\b/u.test(reply); /\bو?نعم/u.test(reply);`, errors: [...errors, ...errors] },
    { name: "a counted letter", code: String.raw`/ه{2,}\b/u.test(reply);`, errors },
    { name: "a class that names Arabic letters or digits", code: String.raw`/\b[0-9٠-٩]+/u.test(reply); /[\u0600-\u06FF]+\b/.test(reply);`, errors: [...errors, ...errors] },
    { name: "past an optional character", code: String.raw`/نعم[.!؟]?\b/u.test(reply); /\b(?:mr )?نعم/u.test(reply); /\b(?:\+)?نعم/u.test(reply);`, errors: [...errors, ...errors, ...errors] },
    { name: "a script", code: String.raw`/\b\p{Script=Arabic}+/u.test(reply); /\p{sc=Arabic}\b/u.test(reply); /\b[\p{scx=Arab}]+/u.test(reply);`, errors: [...errors, ...errors, ...errors] },
    { name: "a block without letters at its ends", code: String.raw`/\b[\u0590-\u05FF]+/.test(reply); /\b[^\x00-\x7F]+/.test(reply);`, errors: [...errors, ...errors] },
    { name: "escaped letters", code: String.raw`/\b\u0646\u0639\u0645/.test(reply); /\b\u{646}/u.test(reply); /caf\xe9\b/.test(reply);`, errors: [...errors, ...errors, ...errors] },
    { name: "an accented letter", code: String.raw`/\bétage\b/iu.test(line);`, errors },
    { name: "past a negative lookahead", code: String.raw`/\b(?!لان)لا/u.test(reply);`, errors },
    { name: "a positive lookahead", code: String.raw`/\b(?=نعم)/u.test(reply);`, errors },
    { name: "a boundary in a later alternative", code: String.raw`/yes|(?:\bنعم)|no/u.test(reply);`, errors },
    { name: "a RegExp from a string", code: String.raw`new RegExp("\\bنعم\\b", "u"); RegExp(String.raw${"`"}نعم\b${"`"});`, errors: [...errors, ...errors] },
    { name: "a RegExp from a constant", code: String.raw`const YES = "\\b(?:yes|نعم)\\b"; new RegExp(YES);`, errors },
    { name: "a test", code: String.raw`expect(reply).not.toMatch(/\bنعم\b/u);`, filename: "src/replies.test.ts", errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-word-boundary-beside-non-ascii-letter"])).resolves.toBeGreaterThan(0);
});

it("describes what JavaScript does", () => {
  const word = "نعم";
  expect([new RegExp(`\\b${word}\\b`, "u").test(word), /\d\bريال/u.test("5ريال")]).toEqual([false, true]);
});

it("recommends edges that work for words with marks and for English words", () => {
  const edges = (word: string) => new RegExp(String.raw`(?<![\p{L}\p{N}_]\p{M}*)${word}(?!\p{M}*[\p{L}\p{N}_])`, "u");
  expect(["نعم", "نعمْ", "قال نعم."].map((text) => edges("نعم").test(text))).toEqual([true, true, true]);
  expect([edges("لم").test("لمَّا"), edges("لا").test("وَلا"), edges("yes").test("is_yes"), edges("yes").test("yes!")]).toEqual([false, false, false, true]);
});
