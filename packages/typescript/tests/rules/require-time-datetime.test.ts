import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-time-datetime.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("require-time-datetime", rule, {
  valid: [
    {
      name: "accepts <time> with dynamic dateTime",
      code: `<time dateTime={createdAt}>{formatDate(createdAt)}</time>`,
    },
    {
      name: "accepts <time> with static dateTime",
      code: `<time dateTime="2027-01-02">January 2, 2027</time>`,
    },
    {
      name: "accepts <time> with lowercase datetime",
      code: `<time datetime="2027-01-02">Jan 2</time>`,
    },
    {
      name: "accepts <time> with valid ISO date text",
      code: `<time>2027-01-02</time>`,
    },
    {
      name: "accepts <time> with valid year-month text",
      code: `<time>2027-01</time>`,
    },
    {
      name: "accepts <time> with valid 4-digit year text",
      code: `<time>2027</time>`,
    },
    {
      name: "accepts <time> with valid 24-hour time text",
      code: `<time>14:30:00</time>`,
    },
    {
      name: "accepts <time> with valid global datetime text",
      code: `<time>2027-01-02T14:30:00Z</time>`,
    },
    {
      name: "accepts <time> with valid ISO duration text",
      code: `<time>PT2H30M</time>`,
    },
    {
      name: "accepts <time> with valid static string expression child",
      code: `<time>{"2027-01-02"}</time>`,
    },
    {
      name: "skips <time> with JSX prop spread",
      code: `<time {...props}>{label}</time>`,
    },
    {
      name: "skips custom PascalCase <Time> component",
      code: `<Time>{label}</Time>`,
    },
    {
      name: "accepts Framer Motion <motion.time> with dateTime",
      code: `<motion.time dateTime={iso}>{label}</motion.time>`,
    },
  ],
  invalid: [
    {
      name: "reports <time> with dynamic expression child and no dateTime",
      code: `<time>{formatDate(createdAt)}</time>`,
      errors: [{ messageId: "missingDateTime" }],
    },
    {
      name: "reports <time> with identifier child and no dateTime",
      code: `<time className="tabular-nums">{time}</time>`,
      errors: [{ messageId: "missingDateTime" }],
    },
    {
      name: "reports <time> with human-readable literal text",
      code: `<time>January 2, 2027</time>`,
      errors: [{ messageId: "missingDateTime" }],
    },
    {
      name: "reports <time> with 12-hour clock literal text",
      code: `<time>2:30 PM</time>`,
      errors: [{ messageId: "missingDateTime" }],
    },
    {
      name: "reports <time> with invalid year 0000",
      code: `<time>0000</time>`,
      errors: [{ messageId: "missingDateTime" }],
    },
    {
      name: "reports empty <time /> without dateTime",
      code: `<time />`,
      errors: [{ messageId: "missingDateTime" }],
    },
    {
      name: "reports <time> with empty static dateTime",
      code: `<time dateTime="">{label}</time>`,
      errors: [{ messageId: "emptyDateTime" }],
    },
    {
      name: "reports <time> with whitespace-only dateTime",
      code: `<time dateTime="   ">{label}</time>`,
      errors: [{ messageId: "emptyDateTime" }],
    },
    {
      name: "reports Framer Motion <motion.time> without dateTime",
      code: `<motion.time>{label}</motion.time>`,
      errors: [{ messageId: "missingDateTime" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-time-datetime"])).resolves.toBeGreaterThan(0);
});
