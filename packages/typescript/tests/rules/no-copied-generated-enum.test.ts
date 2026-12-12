import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import rule from "../../src/rules/no-copied-generated-enum.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-copied-generated-enum-"));
mkdirSync(join(root, "app/src"), { recursive: true });
mkdirSync(join(root, "node_modules/@acme/client/src/generated"), { recursive: true });
writeFileSync(join(root, "app/package.json"), JSON.stringify({ dependencies: { "@acme/client": "1.0.0" } }));
writeFileSync(join(root, "node_modules/@acme/client/package.json"), "{}");
writeFileSync(join(root, "node_modules/@acme/client/src/generated/types.gen.ts"), "export type Language = 'en' | 'ar' | 'ur';\nexport type Order = {\n    direction: 'asc' | 'desc';\n};\n");
const at = join(root, "app/src/model.ts");

ruleTester({ cwd: root }).run("no-copied-generated-enum", rule, {
  valid: [
    { filename: at, code: "export const UI_LANGUAGES = ['en', 'ar'] as const;\nexport type Direction = 'asc' | 'desc';\n" },
    { filename: at, code: "import type { Language } from '@acme/client';\nexport const LANGUAGES = ['en', 'ar', 'ur'] as const satisfies readonly Language[];\n" },
  ],
  invalid: [
    { filename: at, code: "import { z } from 'zod';\nexport const LanguageSchema = z.enum(['ur', 'en', 'ar']);\n", errors: [{ messageId: "copiedEnum" }] },
    { filename: at, code: "export type Language = 'ar' | 'en' | 'ur';\nexport const NAMES: Readonly<Record<string, string>> = { ar: 'Arabic', en: 'English', ur: 'Urdu' };\n", errors: [{ messageId: "copiedEnum" }, { messageId: "copiedEnum" }] },
  ],
});
