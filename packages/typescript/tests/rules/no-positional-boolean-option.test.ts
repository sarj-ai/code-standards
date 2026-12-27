import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-positional-boolean-option.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "noPositionalBooleanOption" } as const;
const CUT = "function cutQuill(stem: number, bevelTip = false): number { if (bevelTip) return stem - 2; return stem; }";
const CALL = "cutQuill(8, true);";
const EXAMPLE = `${CUT}\n${CALL}`;
const FIXED = "function cutQuill({ stem, bevelTip = false }: { stem: number; bevelTip?: boolean | undefined }): number { if (bevelTip) return stem - 2; return stem; }\nexport const nib = cutQuill({ stem: 8, bevelTip: true });\ncutQuill({ stem: 6, bevelTip: false });";

ruleTester().run("no-positional-boolean-option", rule, {
  valid: [
    FIXED,
    `${CUT} cutQuill(8); cutQuill(8, sharp);`,
    `${CUT} cutQuill(...segments, true);`,
    `${CUT} function draw(cutQuill: Cutter) { ${CALL} }`,
    `${EXAMPLE} registerCutter(cutQuill);`,
    `${EXAMPLE} cutQuill = fallbackCut;`,
    `function cutQuill(stem: number, bevelTip: boolean): number; ${EXAMPLE}`,
    `const cutQuill: Cutter = (stem, bevelTip = false) => bevelTip ? stem - 2 : stem; ${CALL}`,
    `function cutQuill(stem: number, bevelTip = false) { return { stem, bevelTip }; } ${CALL}`,
    `function cutQuill(stem: number, bevelTip = false) { return stem && !bevelTip; } ${CALL}`,
    `function cutQuill(stem: number, bevelTip = false) { return (bevelTip: boolean) => bevelTip ? stem : 0; } ${CALL}`,
    `function cutQuill(stem: number, bevelTip = false) { bevelTip = stem > 2; if (bevelTip) shave(); } ${CALL}`,
    `function cutQuill(stem: number, bevelTip = false) { if (!bevelTip) shave(); else polish(); } ${CALL}`,
    `const cutQuill = (stem: number, bevelTip = false) => bevelTip ? shave(stem) : polish(stem); ${CALL}`,
    `function cutQuill(stem: number, bevelTip: boolean) { if (bevelTip) shave(stem); } ${CALL}`,
    `function cutQuill(stem: number, bevelTip: string | boolean = false) { if (bevelTip) shave(stem); } ${CALL}`,
    `function cutQuill(stem: number, bevelTip = false, dyeTip?: boolean) { if (bevelTip) shave(stem); } ${CALL}`,
    "function cutQuill(bevelTip = false) { if (bevelTip) shave(); } cutQuill(true);",
    "function cutQuill(this: Quill, bevelTip = false) { if (bevelTip) shave(); } cutQuill(false);",
    "function cutQuill(stem: unknown, bevelTip = false): stem is string { return bevelTip && typeof stem === 'string'; } cutQuill(8, true);",
    "function cutQuill(stem: number, { bevelTip = false } = {}) { if (bevelTip) shave(stem); } cutQuill(8, { bevelTip: true });",
    { filename: "src/quill.test.ts", code: EXAMPLE },
    { filename: "src/generated/quill.ts", code: EXAMPLE },
    `// @generated\n${EXAMPLE}`,
  ],
  invalid: [
    {
      name: "reports the first literal once and updates every direct call",
      code: `${CUT}\nexport const nib = ${CALL}\ncutQuill(6, false);`,
      output: FIXED,
      errors: [{ ...ERROR, line: 2, column: 32 }],
    },
    {
      name: "recognizes an option inside a nested predicate",
      code: `export function cutQuill(stem: number, bevelTip = false) { return () => !bevelTip || stem > 2 ? stem : 0; } ${CALL}`,
      output: null,
      errors: [ERROR],
    },
    {
      code: "const tintNib = (stem: number, shade: string, gildEdge: boolean = true) => gildEdge ? shade : ''; tintNib(3, 'ink', false);",
      errors: [ERROR],
    },
    {
      code: `const cutQuill = function (stem: number, bevelTip = false) { if (stem && !bevelTip) shave(); }; ${CALL}`,
      errors: [ERROR],
    },
    {
      code: `function cutQuill(stem: number, bevelTip = false) { if (bevelTip) shave(stem); } ${CALL}`,
      errors: [ERROR],
    },
    {
      code: `function cutQuill(stem: number, bevelTip = false) { prepare(); if (bevelTip) shave(); else polish(); } ${CALL}`,
      errors: [ERROR],
    },
    {
      code: `const cutQuill = (stem: number, bevelTip = false) => !bevelTip && stem > 2 ? shave() : polish(); cutQuill(8, true as const);`,
      errors: [ERROR],
    },
    {
      name: "preserves a predicate inferred before a hoisted statement",
      code: "function isNib(stem: unknown, logInk = false) { if (logInk) markNib(); return typeof stem === 'string'; function markNib() {} } export const found = isNib('tip', true);",
      output: null,
      errors: [ERROR],
    },
    {
      name: "preserves parameter documentation on a declaration",
      code: `/** @param bevelTip Narrow the end. */\n${CUT} export const nib = ${CALL}`,
      output: null,
      errors: [ERROR],
    },
    {
      name: "preserves parameter documentation on a const arrow",
      code: `/** @param bevelTip Narrow the end. */\nconst cutQuill = (stem: number, bevelTip = false): number => bevelTip ? stem - 2 : stem; export const nib = ${CALL}`,
      output: null,
      errors: [ERROR],
    },
    {
      name: "keeps other defaults whose aliases may allow undefined",
      code: "type Ink = string | undefined; function refill(pigment: Ink = 'blue', empty = false): Ink { if (empty) pigment = undefined; return pigment; } export const shade = refill('red', true);",
      output: null,
      errors: [ERROR],
    },
    {
      name: "keeps the argument count when an escape hides the arguments object",
      code: "function cutQuill(stem: number, bevelTip = false): number { return bevelTip ? arg\\u0075ments.length : stem; } export const nib = cutQuill(8, true);",
      output: null,
      errors: [ERROR],
    },
    { code: `export ${EXAMPLE}`, output: null, errors: [ERROR] },
    { code: `${CUT} export const nib = cutQuill(8, /* bevelTip */ true);`, output: null, errors: [ERROR] },
    { code: `${CUT} export const nib = cutQuill(8, true); cutQuill(6);`, output: null, errors: [ERROR] },
    { code: `${CUT} export const nib = cutQuill(getStem(), true);`, output: null, errors: [ERROR] },
    { code: `${CUT} export const nib = cutQuill(8, true); eval('cutQuill(6)');`, output: null, errors: [ERROR] },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-positional-boolean-option"])).resolves.toBeGreaterThan(0);
});
