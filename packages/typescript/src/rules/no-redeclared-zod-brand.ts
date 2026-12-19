/**
 * @fileoverview no-redeclared-zod-brand — one Zod brand name, one schema.
 *
 * Zod brands compare by name only, so `z.string().brand<"OrganizationId">()` in one file mints values that
 * satisfy every consumer of a stricter `z.uuid().brand<"OrganizationId">()` in another. The rule indexes
 * `.brand<"Name">()` declarations under the Oxlint working directory and reports a declaration whose schema differs
 * from another file's declaration of the same name.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "no-redeclared-zod-brand";
const SOURCE_FILE = /\.[cm]?tsx?$/u;
const SKIPPED_DIRECTORY = /^(?:node_modules|dist|build|coverage|out|\.\w.*)$/u;
const BRAND_CALL = /\.brand<\s*(["'])(\w+)\1\s*>\(\s*\)/gu;
const MAX_FILE_BYTES = 1_048_576;

export interface Declaration {
  readonly path: string;
  readonly name: string;
  readonly base: string;
  readonly exported: boolean;
  readonly binding: string | null;
  readonly start: number;
  readonly line: number;
}

export interface BrandIndex {
  readonly byBrand: ReadonlyMap<string, readonly Declaration[]>;
  /** Declarations reachable through an exported name, so a re-brand of an imported schema resolves to its source. */
  readonly byExport: ReadonlyMap<string, readonly Declaration[]>;
}

const indexes = new Map<string, BrandIndex>();
const IDENTIFIER = /^[A-Za-z_$][\w$]*$/u;
const EXPORT_LIST = /export\s*\{([^}]*)\}(?!\s*from)/gu;

export function declarations(text: string, path: string): Declaration[] {
  const found: Declaration[] = [];
  for (const match of text.matchAll(BRAND_CALL)) {
    const name = match[2];
    if (name === undefined) continue;
    const start = receiverStart(text, match.index);
    found.push({
      path,
      name,
      base: normalize(text.slice(start, match.index)),
      exported: text[start - 1] === "=" && isExportedConst(text, start),
      binding: text[start - 1] === "=" ? /const\s+([\w$]+)[^=]*$/u.exec(text.slice(text.lastIndexOf("const ", start), start - 1))?.[1] ?? null : null,
      start: match.index + 1,
      line: text.slice(0, match.index).split("\n").length,
    });
  }
  return found;
}

/** The start of the receiver before `.brand` at `end`: scan back over balanced brackets to `=`, `:`, `,`, `;` or an open bracket. */
function receiverStart(text: string, end: number): number {
  let depth = 0;
  let index = end - 1;
  for (; index >= 0; index -= 1) {
    const char = text[index];
    if (char === ")" || char === "]" || char === "}") depth += 1;
    else if (char === "(" || char === "[" || char === "{") {
      if (depth === 0) break;
      depth -= 1;
    } else if (depth === 0 && (char === "=" || char === ":" || char === "," || char === ";")) break;
  }
  return index + 1;
}

function normalize(text: string): string {
  return text.replaceAll(/\s+/gu, "").replace(/^return/u, "");
}

/** The `=` before `start` closes the declarator of a line-leading `export const`. */
function isExportedConst(text: string, start: number): boolean {
  const declaration = text.lastIndexOf("const ", start);
  const lineStart = text.lastIndexOf("\n", declaration) + 1;
  return declaration >= 0 && /^export\s+$/u.test(text.slice(lineStart, declaration));
}

/** The brand declarations under `root`, built once per process. */
export function brandIndex(root: string): BrandIndex {
  const index = indexes.get(root) ?? buildIndex(root);
  indexes.set(root, index);
  return index;
}

function buildIndex(root: string): BrandIndex {
  const byBrand = new Map<string, Declaration[]>();
  const byExport = new Map<string, Declaration[]>();
  for (const [path, text] of brandSources(root, root)) {
    const found = declarations(text, path);
    const exported = exportAliases(text);
    for (const declaration of found) {
      append(byBrand, declaration.name, declaration);
      const names = exported.filter(([, local]) => local === declaration.binding).map(([name]) => name);
      if (declaration.exported && declaration.binding !== null) names.push(declaration.binding);
      for (const name of names) append(byExport, name, declaration);
    }
  }
  return { byBrand, byExport };
}

function append<T>(groups: Map<string, T[]>, key: string, value: T): void {
  const bucket = groups.get(key);
  if (bucket === undefined) groups.set(key, [value]);
  else bucket.push(value);
}

/** Path and text of every non-test, non-generated TypeScript file under `directory` that mentions `.brand<`. */
function brandSources(root: string, directory: string): [string, string][] {
  const sources: [string, string][] = [];
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory() && !SKIPPED_DIRECTORY.test(entry.name)) sources.push(...brandSources(root, path));
    if (!entry.isFile() || !SOURCE_FILE.test(entry.name) || isTestFile({ filename: path, cwd: root }) || isGeneratedFile({ filename: path, cwd: root })) continue;
    const text = readSmallFile(path);
    if (text?.includes(".brand<") === true) sources.push([path, text]);
  }
  return sources;
}

function readSmallFile(path: string): string | null {
  try {
    return statSync(path).size > MAX_FILE_BYTES ? null : readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

/** `export { local as exported, name }` pairs of a module, without re-exports from other modules. */
function exportAliases(text: string): [string, string][] {
  const aliases: [string, string][] = [];
  for (const match of text.matchAll(EXPORT_LIST)) {
    for (const item of (match[1] ?? "").split(",")) {
      const [local, exported = local] = item.trim().replace(/^type\s+/u, "").split(/\s+as\s+/u);
      if (local !== undefined && exported !== undefined && IDENTIFIER.test(local) && IDENTIFIER.test(exported)) aliases.push([exported, local]);
    }
  }
  return aliases;
}

/** Another file's declaration of the same brand over a different schema, unless `own` is the one exported declaration among them. */
function conflict(own: Declaration, index: BrandIndex): Declaration | null {
  const base = resolvedBase(own, index);
  const others = (index.byBrand.get(own.name) ?? []).filter((declaration) => declaration.path !== own.path && resolvedBase(declaration, index) !== base);
  if (others.length === 0 || (own.exported && others.every((declaration) => !declaration.exported))) return null;
  return others.find((declaration) => declaration.exported) ?? others[0] ?? null;
}

/** `Imported.brand<"X">()` over an exported schema that already carries brand X is that schema; compare its base instead. */
function resolvedBase(declaration: Declaration, index: BrandIndex): string {
  if (!IDENTIFIER.test(declaration.base)) return declaration.base;
  const [source, extra] = (index.byExport.get(declaration.base) ?? []).filter((item) => item.name === declaration.name);
  return source !== undefined && extra === undefined ? source.base : declaration.base;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Declare each Zod brand name once, so every value of the brand passed the same schema.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      redeclaredBrand: "Brand \"{{name}}\" is also declared in {{other}} over a different schema, and Zod brands compare by name, so the weaker schema mints values the stricter one rejects. Export one `{{name}}Schema` and import it here.",
    },
  },
  createOnce(context) {
    const pending = new Map<number, { readonly own: Declaration; readonly other: Declaration }>();
    let root = "";
    return {
      before() {
        pending.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        root = context.cwd;
        if (!text.includes(".brand<") || relative(root, context.filename).startsWith("..") || isTestFile(file) || isGeneratedFile(file, text)) return false;
        const index = brandIndex(root);
        for (const own of declarations(text, context.filename)) {
          const other = conflict(own, index);
          if (other !== null) pending.set(own.start, { own, other });
        }
        return pending.size > 0;
      },
      CallExpression(node: ESTree.CallExpression) {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const conflictAt = pending.get(callee.property.range[0]);
        if (conflictAt === undefined) return;
        const { own, other } = conflictAt;
        context.report({ node: callee.property, messageId: "redeclaredBrand", data: { name: own.name, other: `${relative(root, other.path)}:${other.line}` } });
      },
    };
  },
});
