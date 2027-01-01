// vitest: shared-module-graph
import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-static-motion-click-handler.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-static-motion-click-handler", rule, {
  valid: [
    'import { motion } from "framer-motion"; export const A = () => <motion.button onClick={() => undefined} type="button">Go</motion.button>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.a href="/next" onClick={() => undefined}>Go</motion.a>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={() => undefined} onKeyDown={() => undefined} role="button" tabIndex={0}>Card</motion.div>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={() => undefined} onKeyUp={() => undefined}>Card</motion.div>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div aria-hidden="true" onClick={() => undefined} />;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div aria-hidden onClick={() => undefined} />;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={() => undefined} role="presentation">Backdrop</motion.div>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={() => undefined} role="none">Backdrop</motion.div>;',
    'import { motion } from "framer-motion"; export const A = () => <div aria-hidden="true"><motion.div onClick={() => undefined}>Decorative</motion.div></div>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={(e) => e.stopPropagation()}>Dialog</motion.div>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={(e) => { e.stopPropagation(); }}>Dialog</motion.div>;',
    'import { motion } from "framer-motion"; export const A = ({ onClose }: { onClose: () => void }) => <motion.div onClick={onClose}><motion.div onClick={(e) => e.stopPropagation()}>Body</motion.div></motion.div>;',
    'import { motion } from "framer-motion"; export const A = ({ onClose }: { onClose: () => void }) => <motion.div onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>Body</motion.div>;',
    'import { motion } from "framer-motion"; export const A = ({ onClose }: { onClose: () => void }) => <motion.div onClick={(e) => { if (e.target !== e.currentTarget) return; onClose(); }}>Body</motion.div>;',
    'import { motion } from "framer-motion"; export const A = ({ onClose }: { onClose: () => void }) => <motion.div onClick={(e) => e.target === e.currentTarget && onClose()}>Body</motion.div>;',
    'import { motion } from "framer-motion"; export const A = (props: Record<string, unknown>) => <motion.div onClick={() => undefined} {...props}>Card</motion.div>;',
    'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={undefined}>Static</motion.div>;',
    'import { m } from "./messages"; export const A = () => <m.div onClick={() => undefined}>Unrelated import</m.div>;',
    'const motion = { div: (props: { onClick: () => void; children: string }) => <button type="button" {...props} /> }; export const A = () => <motion.div onClick={() => undefined}>Local</motion.div>;',
    'export const A = () => <div onClick={() => undefined}>Plain div owned by jsx-a11y</div>;',
    {
      filename: "generated/view.tsx",
      code: 'import { motion } from "framer-motion"; export const A = () => <motion.div onClick={() => undefined}>Generated</motion.div>;',
    },
  ],
  invalid: [
    {
      code: 'import { motion } from "framer-motion"; export const A = ({ onSelect }: { onSelect: () => void }) => <motion.div onClick={onSelect}>Card</motion.div>;',
      errors: [{ messageId: "clickableStatic" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = ({ onSelect }: { onSelect: () => void }) => <motion.tr onClick={onSelect}><td>Row</td></motion.tr>;',
      errors: [{ messageId: "clickableStatic" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = ({ onSelect }: { onSelect: () => void }) => <motion.li onClick={onSelect}>Item</motion.li>;',
      errors: [{ messageId: "clickableStatic" }],
    },
    {
      code: 'import { m } from "motion/react"; export const A = ({ onSelect }: { onSelect: () => void }) => <m.div onClick={onSelect} role="button">Missing key handler</m.div>;',
      errors: [{ messageId: "clickableStatic" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = ({ onClose }: { onClose: () => void }) => <motion.div className="fixed inset-0" onClick={onClose} />;',
      errors: [{ messageId: "emptyBackdrop" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = ({ onClose }: { onClose: () => void }) => <motion.div className="fixed inset-0" onClick={onClose}>   </motion.div>;',
      errors: [{ messageId: "emptyBackdrop" }],
    },
    {
      code: 'import { motion } from "framer-motion"; export const A = ({ onSelect }: { onSelect: () => void }) => <motion.div aria-hidden="false" onClick={onSelect}>Visible</motion.div>;',
      errors: [{ messageId: "clickableStatic" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-static-motion-click-handler"])).resolves.toBeGreaterThan(0);
});
