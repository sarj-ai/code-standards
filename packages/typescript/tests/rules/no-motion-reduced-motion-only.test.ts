import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-motion-reduced-motion-only.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noMotionReducedMotionOnly" }];

ruleTester().run("no-motion-reduced-motion-only", rule, {
  valid: [
    {
      name: "uses motion alongside useReducedMotion",
      code: "import { motion, useReducedMotion } from 'motion/react'; export const x = [motion, useReducedMotion];",
    },
    {
      name: "uses AnimatePresence in a separate import statement",
      code: "import { AnimatePresence } from 'motion/react'; import { useReducedMotion } from 'motion/react'; export const x = [AnimatePresence, useReducedMotion];",
    },
    {
      name: "uses custom local hook instead of motion",
      code: "import { useReducedMotion } from '@/hooks/use-reduced-motion'; export const x = useReducedMotion;",
    },
    {
      name: "type-only import from motion/react",
      code: "import type { Transition } from 'motion/react'; export type T = Transition;",
    },
    {
      name: "inline type-only specifier from motion/react",
      code: "import { type Transition } from 'motion/react'; export type T = Transition;",
    },
    {
      name: "namespace import from motion/react",
      code: "import * as Motion from 'motion/react'; export const x = Motion;",
    },
    {
      name: "test file importing only useReducedMotion",
      filename: "src/app/dashboard/period-selector.test.tsx",
      code: "import { useReducedMotion } from 'motion/react'; export const x = useReducedMotion;",
    },
    {
      name: "re-exports motion alongside useReducedMotion",
      code: "export { motion, useReducedMotion } from 'motion/react';",
    },
  ],
  invalid: [
    {
      name: "sole useReducedMotion import from motion/react",
      code: "import { useReducedMotion } from 'motion/react'; export const x = useReducedMotion;",
      errors: flagged,
    },
    {
      name: "sole useReducedMotion import from framer-motion",
      code: "import { useReducedMotion } from 'framer-motion'; export const x = useReducedMotion;",
      errors: flagged,
    },
    {
      name: "aliased useReducedMotion import from motion",
      code: "import { useReducedMotion as useRM } from 'motion'; export const x = useRM;",
      errors: flagged,
    },
    {
      name: "useReducedMotion alongside type-only specifier",
      code: "import { useReducedMotion, type Transition } from 'motion/react'; export type T = Transition; export const x = useReducedMotion;",
      errors: flagged,
    },
    {
      name: "sole useReducedMotion import from motion/react-m",
      code: "import { useReducedMotion } from 'motion/react-m'; export const x = useReducedMotion;",
      errors: flagged,
    },
    {
      name: "sole useReducedMotion re-export from motion/react",
      code: "export { useReducedMotion } from 'motion/react';",
      errors: flagged,
    },
    {
      name: "aliased sole useReducedMotion re-export from framer-motion",
      code: "export { useReducedMotion as usePrefersReducedMotion } from 'framer-motion';",
      errors: flagged,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-motion-reduced-motion-only"])).resolves.toBeGreaterThan(0);
});
