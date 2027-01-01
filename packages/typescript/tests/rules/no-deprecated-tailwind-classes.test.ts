import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-deprecated-tailwind-classes.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const tempRoot = mkdtempSync(join(tmpdir(), "tw-deprecated-test-"));
const v3Dir = mkdtempSync(join(tempRoot, "v3-"));
const v40Dir = mkdtempSync(join(tempRoot, "v40-"));
const v43Dir = mkdtempSync(join(tempRoot, "v43-"));

writeFileSync(join(v3Dir, "package.json"), JSON.stringify({ devDependencies: { tailwindcss: "^3.4.17" } }));
writeFileSync(join(v40Dir, "package.json"), JSON.stringify({ devDependencies: { tailwindcss: "^4" } }));
writeFileSync(join(v43Dir, "package.json"), JSON.stringify({ devDependencies: { tailwindcss: "^4.3.5" } }));

afterAll(() => {
  rmSync(tempRoot, { recursive: true, force: true });
});

ruleTester({ lang: "tsx" }).run("no-deprecated-tailwind-classes", rule, {
  valid: [
    {
      name: "accepts modern utilities",
      filename: join(v43Dir, "card.tsx"),
      code: '<div className="shrink-0 grow text-ellipsis box-decoration-clone bg-linear-to-r wrap-break-word" />',
    },
    {
      name: "accepts bg-gradient-to-* and break-words on Tailwind v3",
      filename: join(v3Dir, "card.tsx"),
      code: '<div className="bg-gradient-to-b break-words shrink-0" />',
    },
    {
      name: "accepts break-words when only major ^4 is declared without installed v4.1+",
      filename: join(v40Dir, "card.tsx"),
      code: '<div className="bg-linear-to-b break-words" />',
    },
    {
      name: "skips tokens glued to template literal interpolations",
      filename: join(v43Dir, "card.tsx"),
      code: 'const cls = cn(`custom-${a}flex-shrink-0`, `break-words${b}`);',
    },
    {
      name: "ignores non-compositor string literals",
      filename: join(v43Dir, "card.tsx"),
      code: 'const note = "flex-shrink-0 bg-gradient-to-b break-words";',
    },
  ],
  invalid: [
    {
      name: "rewrites universal deprecated aliases in className",
      filename: join(v3Dir, "badge.tsx"),
      code: '<span className="flex-shrink-0 flex-grow overflow-ellipsis decoration-clone" />',
      output: '<span className="shrink-0 grow text-ellipsis box-decoration-clone" />',
      errors: [{ messageId: "deprecatedUtility" }],
    },
    {
      name: "rewrites arbitrary flex-shrink/flex-grow and preserves variants and important modifiers",
      filename: join(v3Dir, "badge.tsx"),
      code: 'const cls = cn("md:!flex-shrink-0 hover:flex-grow-[2] flex-shrink-[0]!");',
      output: 'const cls = cn("md:!shrink-0 hover:grow-[2] shrink-[0]!");',
      errors: [{ messageId: "deprecatedUtility" }],
    },
    {
      name: "drops redundant deprecated token when modern equivalent is already present",
      filename: join(v3Dir, "badge.tsx"),
      code: '<span className="flex flex-shrink-0 shrink-0 items-center" />',
      output: '<span className="flex shrink-0 items-center" />',
      errors: [{ messageId: "deprecatedUtility", data: { utility: "flex-shrink-0", replacement: "shrink-0" } }],
    },
    {
      name: "rewrites bg-gradient-to-* on Tailwind ^4",
      filename: join(v40Dir, "fade.tsx"),
      code: '<div className="bg-gradient-to-t dark:bg-gradient-to-br from-background" />',
      output: '<div className="bg-linear-to-t dark:bg-linear-to-br from-background" />',
      errors: [{ messageId: "deprecatedUtility" }],
    },
    {
      name: "rewrites bg-gradient-to-* and break-words on Tailwind ^4.3.5",
      filename: join(v43Dir, "fade.tsx"),
      code: '<div className="bg-gradient-to-b break-words md:break-words" />',
      output: '<div className="bg-linear-to-b wrap-break-word md:wrap-break-word" />',
      errors: [{ messageId: "deprecatedUtility" }],
    },
    {
      name: "rewrites inside template literal quasi while preserving whitespace",
      filename: join(v43Dir, "fade.tsx"),
      code: 'const el = <div className={`flex-shrink-0 break-words ${extra}`} />;',
      output: 'const el = <div className={`shrink-0 wrap-break-word ${extra}`} />;',
      errors: [{ messageId: "deprecatedUtility" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-deprecated-tailwind-classes"])).resolves.toBeGreaterThan(0);
});
