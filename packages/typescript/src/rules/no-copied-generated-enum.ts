/** @fileoverview no-copied-generated-enum — import a generated enum instead of re-spelling its members. */

import { existsSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { dirname, join } from "node:path";

import type { Node } from "../types.js";
import { defineRule } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { zodSchemaChain } from "./_zod-schema.js";

const NAME = "no-copied-generated-enum";
const MAX_GENERATED_BYTES = 8_388_608;
const GENERATED_FILE = /\.gen\.ts$/u;
// A named enum: `export type Language = 'en' | 'ar';` (hey-api) or a schema `Language: "en" | "ar";` (openapi-typescript).
const GENERATED_ENUM = /^(?:export type ([A-Z]\w*) =|\s+([A-Z]\w*):) *((?:['"][^'"\n]+['"](?: \| )?){2,});$/gmu;
const ENUMS = new Map<string, ReadonlyMap<string, string>>();

/** Member set key: sorted and joined so order does not matter. */
function memberKey(members: readonly string[]): string {
  return [...new Set(members)].sort().join("\u0000");
}

const MERGED_ENUMS = new Map<string, ReadonlyMap<string, string>>();

function packageGeneratedEnums(filename: string): ReadonlyMap<string, string> {
  const files = packageGeneratedFiles(filename);
  const key = files.join("\u0000");
  const cached = MERGED_ENUMS.get(key);
  if (cached !== undefined) return cached;
  const merged = new Map<string, string>();
  for (const file of files) {
    for (const [enumKey, name] of generatedEnums(file)) {
      if (!merged.has(enumKey)) merged.set(enumKey, name);
    }
  }
  MERGED_ENUMS.set(key, merged);
  return merged;
}

function generatedEnums(file: string): ReadonlyMap<string, string> {
  const cached = ENUMS.get(file);
  if (cached !== undefined) return cached;
  const enums = new Map<string, string>();
  try {
    if (statSync(file).size <= MAX_GENERATED_BYTES) {
      const text = readFileSync(file, "utf8");
      if (mayContainGeneratedEnum(text)) {
        for (const match of text.matchAll(GENERATED_ENUM)) {
          const members = [...(match[3] ?? "").matchAll(/['"]([^'"]+)['"]/gu)].map((member) => member[1] ?? "");
          const name = match[1] ?? match[2] ?? "";
          if (!enums.has(memberKey(members))) enums.set(memberKey(members), name);
        }
      }
    }
  } catch {
    // An unreadable generated file contributes no enums.
  }
  ENUMS.set(file, enums);
  return enums;
}

function mayContainGeneratedEnum(text: string): boolean {
  return (text.includes(" | ") || text.includes("''") || text.includes('""') || text.includes("'\"") || text.includes("\"'")) &&
    (text.includes("export type ") || text.includes(":"));
}

const PACKAGE_FILES = new Map<string, readonly string[]>();

/** The `*.gen.ts` files of the module's own package and of the installed packages it depends on. */
export function packageGeneratedFiles(filename: string): readonly string[] {
  let root = dirname(filename);
  while (!existsSync(join(root, "package.json"))) {
    if (dirname(root) === root) return [];
    root = dirname(root);
  }
  const cached = PACKAGE_FILES.get(root);
  if (cached !== undefined) return cached;
  const files: string[] = [];
  collectGeneratedFilesUnder(join(root, "src"), 4, files);
  try {
    const manifest: unknown = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
    const dependencies = typeof manifest === "object" && manifest !== null && "dependencies" in manifest &&
      typeof manifest.dependencies === "object" && manifest.dependencies !== null ? Object.keys(manifest.dependencies) : [];
    if (dependencies.length > 0) {
      const nodeModulesDirs = ancestorNodeModules(root);
      for (const name of dependencies) {
        const installed = installedPackageWithSrc(nodeModulesDirs, name);
        if (installed !== null) collectGeneratedFilesUnder(join(installed, "src"), 3, files);
      }
    }
  } catch {
    // An unreadable manifest adds no dependency files.
  }
  PACKAGE_FILES.set(root, files);
  return files;
}

function collectGeneratedFilesUnder(directory: string, depth: number, out: string[]): void {
  let entries;
  try {
    entries = readdirSync(directory, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    const path = join(directory, entry.name);
    if (entry.isFile()) {
      if (GENERATED_FILE.test(entry.name)) out.push(path);
    } else if (depth > 0 && entry.isDirectory() && entry.name !== "node_modules" && !entry.name.startsWith(".")) {
      collectGeneratedFilesUnder(path, depth - 1, out);
    }
  }
}

function ancestorNodeModules(from: string): string[] {
  const dirs: string[] = [];
  for (let directory = from; ; directory = dirname(directory)) {
    const candidate = join(directory, "node_modules");
    if (existsSync(candidate)) dirs.push(candidate);
    if (dirname(directory) === directory) break;
  }
  return dirs;
}

function installedPackageWithSrc(nodeModulesDirs: readonly string[], name: string): string | null {
  for (const nodeModules of nodeModulesDirs) {
    const installed = join(nodeModules, name);
    if (!existsSync(join(installed, "package.json"))) continue;
    return existsSync(join(installed, "src")) ? realpathSync(installed) : null;
  }
  return null;
}

function stringMembers(elements: readonly (Node | null)[]): string[] | null {
  const members = elements.map((element) => {
    const value = element === null ? null : unwrapExpression(element);
    return value?.type === "Literal" && typeof value.value === "string" ? value.value : null;
  });
  return members.every((member) => member !== null) ? members : null;
}

/** `Record<string, V>`, optionally inside `Readonly<…>` or `Partial<…>`: keys a closed set as any string. */
function isStringRecord(type: Node | undefined): boolean {
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return false;
  const [first, second] = type.typeArguments?.params ?? [];
  if (type.typeName.name === "Readonly" || type.typeName.name === "Partial") return isStringRecord(first);
  return type.typeName.name === "Record" && first?.type === "TSStringKeyword" && second !== undefined;
}

/** Whether the literal set is checked against a declared type (`satisfies`, an annotation, `as const satisfies`). */
function isTied(node: Node): boolean {
  const parent = parentOf(node);
  if (parent?.type === "TSSatisfiesExpression") return true;
  return parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" && parent.id.typeAnnotation !== undefined && parent.id.typeAnnotation !== null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Import an enum the generated API client already exports instead of re-spelling its members.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      copiedEnum: "These members equal the generated `{{generated}}` this module's client exports; import it (or its schema) so a new backend member reaches this code.",
    },
  },
  createOnce(context) {
    const candidates: { node: Node; members: string[] }[] = [];
    return {
      before() {
        candidates.length = 0;
        return !isTestFile(context) && !isGeneratedFile(context, context.sourceCode.text);
      },
      CallExpression(node) {
        const [values] = node.arguments;
        if (values?.type !== "ArrayExpression") return;
        const chain = zodSchemaChain(node, context.sourceCode);
        if (chain?.base !== node || chain.factory !== "enum") return;
        const members = stringMembers(values.elements);
        if (members !== null) candidates.push({ node, members });
      },
      TSAsExpression(node) {
        const array = unwrapExpression(node.expression);
        if (node.typeAnnotation.type !== "TSTypeReference" || node.typeAnnotation.typeName.type !== "Identifier" ||
          node.typeAnnotation.typeName.name !== "const" || array.type !== "ArrayExpression" || isTied(node)) return;
        const members = stringMembers(array.elements);
        if (members !== null && parentOf(node)?.type === "VariableDeclarator") candidates.push({ node, members });
      },
      VariableDeclarator(node) {
        const init = node.init === null || node.init === undefined ? null : unwrapExpression(node.init);
        if (node.id.type !== "Identifier" || init?.type !== "ObjectExpression" || !isStringRecord(node.id.typeAnnotation?.typeAnnotation)) return;
        const keys = init.properties.map((property) => property.type === "Property" && !property.computed
          ? property.key.type === "Identifier" ? property.key.name : property.key.type === "Literal" && typeof property.key.value === "string" ? property.key.value : null
          : null);
        if (keys.every((key) => key !== null)) candidates.push({ node, members: keys });
      },
      TSTypeAliasDeclaration(node) {
        const union = node.typeAnnotation;
        if (union.type !== "TSUnionType") return;
        const members = union.types.map((type) => type.type === "TSLiteralType" && type.literal.type === "Literal" && typeof type.literal.value === "string" ? type.literal.value : null);
        if (members.every((member) => member !== null)) candidates.push({ node, members });
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const enums = packageGeneratedEnums(context.filename);
        if (enums.size === 0) return;
        for (const { node, members } of candidates) {
          const name = enums.get(memberKey(members));
          if (name !== undefined) context.report({ node, messageId: "copiedEnum", data: { generated: name } });
        }
      },
    };
  },
});
