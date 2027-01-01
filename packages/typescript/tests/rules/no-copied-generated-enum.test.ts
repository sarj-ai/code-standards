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
writeFileSync(join(root, "node_modules/@acme/client/src/generated/types.gen.ts"), "export type Language = 'en' | 'ar' | 'ur';\nexport type Method = 'GET' | 'POST';\nexport type Order = {\n    direction: 'asc' | 'desc';\n};\n");
const at = join(root, "app/src/model.ts");

ruleTester({ cwd: root }).run("no-copied-generated-enum", rule, {
  valid: [
    { filename: at, code: "export const UI_LANGUAGES = ['en', 'ar'] as const;\nexport type Direction = 'asc' | 'desc';\n" },
    { filename: at, code: "import type { Language } from '@acme/client';\nexport const LANGUAGES = ['en', 'ar', 'ur'] as const satisfies readonly Language[];\n" },
    { filename: at, code: "export function pick(row: Pick<Row, 'ar' | 'en' | 'ur'>, cell: Row['ar' | 'en' | 'ur']) {}\n" },
    { filename: at, code: "type Known = Extract<Locale, 'ar' | 'en' | 'ur'>;\ntype Rest = Exclude<Locale, 'ar' | 'en' | 'ur'> | Omit<Row, 'ar' | 'en' | 'ur'>;\n" },
    { filename: at, code: "export interface Call {\n  method: 'GET' | 'POST';\n}\n" },
    { filename: at, code: "export interface Row {\n  language: 'ar' | 'en';\n  locale: 'ar' | 'en' | 'ur' | number;\n  region: 'ar' | 'en' | 'ur' | 'fa';\n}\n" },
    { filename: join(root, "app/src/model.test.ts"), code: "const row: { language: 'ar' | 'en' | 'ur' } = load();\n" },
  ],
  invalid: [
    { filename: at, code: "export interface Row {\n  language: 'ar' | 'en' | 'ur';\n  spoken?: 'ur' | 'en' | 'ar' | null;\n}\n", errors: [{ messageId: "copiedEnum", line: 2 }, { messageId: "copiedEnum", line: 3 }] },
    { filename: at, code: "export function greet(language: 'ar' | 'en' | 'ur' | undefined, others: ReadonlyArray<'ar' | 'en' | 'ur'>) {}\n", errors: [{ messageId: "copiedEnum" }, { messageId: "copiedEnum" }] },
    { filename: at, code: "type RouteMethod = 'GET' | 'POST';\n", errors: [{ messageId: "copiedEnum" }] },
    { filename: at, code: "type Picked = Pick<Record<'ar' | 'en' | 'ur', string>, 'ar'>;\n", errors: [{ messageId: "copiedEnum" }] },
    { filename: at, code: "export type Language =\n  | 'ar'\n  | 'en'\n  | 'ur'\n  | null;\n", errors: [{ messageId: "copiedEnum", line: 1 }] },
    { filename: at, code: "import { z } from 'zod';\nexport const LanguageSchema = z.enum(['ur', 'en', 'ar']);\n", errors: [{ messageId: "copiedEnum" }] },
    { filename: at, code: "export type Language = 'ar' | 'en' | 'ur';\nexport const NAMES: Readonly<Record<string, string>> = { ar: 'Arabic', en: 'English', ur: 'Urdu' };\n", errors: [{ messageId: "copiedEnum" }, { messageId: "copiedEnum" }] },
  ],
});
