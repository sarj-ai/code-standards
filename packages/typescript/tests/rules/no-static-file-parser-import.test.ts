import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-static-file-parser-import.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noStaticFileParserImport" }];

ruleTester().run("no-static-file-parser-import", rule, {
  valid: [
    { name: "dynamic import of papaparse", code: "export async function parse(file: File) { const { default: Papa } = await import('papaparse'); return Papa.parse(await file.text()); }" },
    { name: "dynamic import of read-excel-file subpath", code: "export async function parse(file: File) { const mod = await import('read-excel-file/browser'); return mod.default(file); }" },
    { name: "type-only import declaration", code: "import type { ParseError } from 'papaparse'; export type CsvError = ParseError;" },
    { name: "inline type-only named specifiers", code: "import { type ParseError, type ParseResult } from 'papaparse'; export type Result = ParseResult<ParseError>;" },
    { name: "type-only re-export", code: "export type { ParseError } from 'papaparse';" },
    { name: "use server module", code: "'use server'; import Papa from 'papaparse'; export async function parseServer(text: string) { return Papa.parse(text); }" },
    { name: "server-only module", code: "import 'server-only'; import ExcelJS from 'exceljs'; export function buildWorkbook() { return new ExcelJS.Workbook(); }" },
    { name: "test file", filename: "src/app/batch-calls/parse-preview.test.ts", code: "import Papa from 'papaparse'; export const parse = Papa.parse;" },
    { name: "script file", filename: "scripts/import-csv.ts", code: "import Papa from 'papaparse'; export const parse = Papa.parse;" },
    { name: "shadowed require call", code: "function load(require: (s: string) => unknown) { return require('papaparse'); } export const x = load;" },
    { name: "unrelated package", code: "import { z } from 'zod'; export const schema = z.string();" },
  ],
  invalid: [
    { name: "static default import of papaparse", code: "import Papa from 'papaparse'; export const parse = Papa.parse;", errors: flagged },
    { name: "mixed value and type import of papaparse", code: "import Papa, { type ParseError } from 'papaparse'; export type E = ParseError; export const parse = Papa.parse;", errors: flagged },
    { name: "static subpath import of read-excel-file", code: "import readXlsxFile from 'read-excel-file/browser'; export const parse = readXlsxFile;", errors: flagged },
    { name: "static namespace import of xlsx", code: "import * as XLSX from 'xlsx'; export const read = XLSX.read;", errors: flagged },
    { name: "static default import of jszip", code: "import JSZip from 'jszip'; export const zip = new JSZip();", errors: flagged },
    { name: "static subpath import of pdfjs-dist", code: "import { getDocument } from 'pdfjs-dist/legacy/build/pdf.mjs'; export const load = getDocument;", errors: flagged },
    { name: "side-effect import of papaparse", code: "import 'papaparse';", errors: flagged },
    { name: "value re-export from papaparse", code: "export { parse } from 'papaparse';", errors: flagged },
    { name: "wildcard value re-export from xlsx", code: "export * from 'xlsx';", errors: flagged },
    { name: "static import of mammoth", code: "import mammoth from 'mammoth'; export const extract = mammoth.extractRawText;", errors: flagged },
    { name: "static import of pdf-lib", code: "import { PDFDocument } from 'pdf-lib'; export const create = PDFDocument.create;", errors: flagged },
    { name: "CommonJS require of papaparse", code: "const Papa = require('papaparse'); export const parse = Papa.parse;", errors: flagged },
    { name: "type-asserted CommonJS require of papaparse", code: "const Papa = (require as NodeRequire)('papaparse'); export const parse = Papa.parse;", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-static-file-parser-import"])).resolves.toBeGreaterThan(0);
});
