// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/require-motion-button-type.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("require-motion-button-type", rule, {
  valid: [
    'import { motion } from "framer-motion"; export const A = () => <motion.button type="button">Close</motion.button>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.button type="submit">Save</motion.button>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.button type="reset">Clear</motion.button>;',
    'import { m } from "motion/react"; export const A = () => <m.button type="button">Run</m.button>;',
    'import { m } from "motion/react-m"; export const A = () => <m.button type="button">Run</m.button>;',
    'import { motion } from "framer-motion"; export const A = ({ type }: { type?: "button" | "submit" }) => <motion.button type={type}>Go</motion.button>;',
    'import { motion } from "framer-motion"; export const A = ({ submit }: { submit: boolean }) => <motion.button type={submit ? "submit" : "button"}>Go</motion.button>;',
    'import { motion } from "framer-motion"; const kind = "button"; export const A = () => <motion.button type={kind}>Go</motion.button>;',
    'import { motion } from "framer-motion"; export const A = (props: Record<string, unknown>) => <motion.button {...props}>Go</motion.button>;',
    'import { motion } from "framer-motion"; export const A = (props: Record<string, unknown>) => <motion.button type="invalid" {...props}>Go</motion.button>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={() => undefined} />;',
    'export const A = () => <button>Plain button is owned by react/button-has-type</button>;',
    'import { m } from "./messages"; export const A = () => <m.button>Unrelated import</m.button>;',
    'const motion = { button: (props: { children: string }) => <div {...props} /> }; export const A = () => <motion.button>Local binding</motion.button>;',
    {
      filename: "generated/view.tsx",
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.button>Generated</motion.button>;',
    },
  ],
  invalid: [
    {
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.button>Close</motion.button>;',
      errors: [{ messageId: "missingType" }],
    },
    {
      code: 'import { m } from "motion/react"; export const A = () => <m.button onClick={() => undefined}>Run</m.button>;',
      errors: [{ messageId: "missingType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.button type="action">Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.button type="">Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.button type>Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.button type={undefined}>Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.button type={null as never}>Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = (props: Record<string, unknown>) => <motion.button {...props} type="bogus">Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; const kind = "bogus"; export const A = () => <motion.button type={kind}>Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = ({ ok }: { ok: boolean }) => <motion.button type={ok ? "button" : "bogus"}>Run</motion.button>;',
      errors: [{ messageId: "invalidType" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["require-motion-button-type"])).resolves.toBeGreaterThan(0);
});
