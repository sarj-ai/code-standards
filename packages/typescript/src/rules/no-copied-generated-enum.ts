/** @fileoverview no-copied-generated-enum — import a generated enum instead of re-spelling its members. */

import { existsSync, lstatSync, readdirSync, readFileSync, realpathSync, statSync } from "node:fs";
import { dirname, join } from "node:path";

import type { ESTree, Node } from "../types.js";
import { defineRule } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { zodSchemaChain } from "./_zod-schema.js";

const NAME = "no-copied-generated-enum";
const MAX_GENERATED_BYTES = 8_388_608;
const GENERATED_FILE = /\.gen\.ts$/u;
const GENERATED_SUBDIR = /^(?:generated|__generated__|openapi-gen)$/iu;
const LOCAL_DEP_SPEC = /^(?:workspace|file|link|portal):/u;
// A named enum: `export type Language = 'en' | 'ar';` (hey-api) or a schema `Language: "en" | "ar";` (openapi-typescript).
const GENERATED_ENUM = /^(?:export type ([A-Z]\w*) =|\s+([A-Z]\w*):) *((?:['"][^'"\n]+['"](?: \| )?){2,});$/gmu;
const KEY_SELECTORS: ReadonlySet<string> = new Set(["Exclude", "Extract", "Omit", "Pick"]);
/** HTTP defines these, so equal members do not show that a module copied the backend's enum. */
const HTTP_METHODS: ReadonlySet<string> = new Set(["CONNECT", "DELETE", "GET", "HEAD", "OPTIONS", "PATCH", "POST", "PUT", "TRACE"]);
const ENUMS = new Map<string, ReadonlyMap<string, string>>();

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
        for (const [, exportedName, schemaName, memberList] of text.matchAll(GENERATED_ENUM)) {
          const members = [...(memberList ?? "").matchAll(/['"]([^'"]+)['"]/gu)].map((member) => member[1] ?? "");
          const name = exportedName ?? schemaName ?? "";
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
  return (text.includes("' | '") || text.includes('" | "') || text.includes("' | \"") || text.includes('" | \'') ||
    text.includes("''") || text.includes('""') || text.includes("'\"") || text.includes("\"'")) &&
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
  collectDependencyGeneratedFiles(root, files);
  PACKAGE_FILES.set(root, files);
  return files;
}

function collectDependencyGeneratedFiles(root: string, files: string[]): void {
  try {
    const manifest: unknown = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
    const dependencies = typeof manifest === "object" && manifest !== null && "dependencies" in manifest &&
      typeof manifest.dependencies === "object" && manifest.dependencies !== null
      ? Object.entries(manifest.dependencies as Record<string, unknown>)
      : [];
    if (dependencies.length === 0) return;
    const scope = packageScope(manifest);
    const nodeModulesDirs = ancestorNodeModules(root);
    for (const [name, spec] of dependencies) {
      const installed = installedPackageSrc(nodeModulesDirs, name);
      if (installed === null) continue;
      const isFirstParty = installed.isSymlink ||
        (typeof spec === "string" && LOCAL_DEP_SPEC.test(spec)) ||
        (scope !== null && name.startsWith(scope));
      if (isFirstParty) collectGeneratedFilesUnder(installed.srcDir, 3, files);
      else collectThirdPartyGeneratedFiles(installed.srcDir, files);
    }
  } catch {
    // An unreadable manifest adds no dependency files.
  }
}

function packageScope(manifest: unknown): string | null {
  if (typeof manifest !== "object" || manifest === null || !("name" in manifest) || typeof manifest.name !== "string") {
    return null;
  }
  const slash = manifest.name.indexOf("/");
  return manifest.name.startsWith("@") && slash > 1 ? manifest.name.slice(0, slash + 1) : null;
}

function collectThirdPartyGeneratedFiles(srcDir: string, out: string[]): void {
  let entries;
  try {
    entries = readdirSync(srcDir, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    const name = entry.name;
    if (entry.isFile()) {
      if (name.endsWith(".gen.ts") && GENERATED_FILE.test(name)) out.push(join(srcDir, name));
    } else if (entry.isDirectory() && GENERATED_SUBDIR.test(name)) {
      collectGeneratedFilesUnder(join(srcDir, name), 2, out);
    }
  }
}

function collectGeneratedFilesUnder(directory: string, depth: number, out: string[]): void {
  let entries;
  try {
    entries = readdirSync(directory, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    const name = entry.name;
    if (entry.isFile()) {
      if (name.endsWith(".gen.ts") && GENERATED_FILE.test(name)) out.push(join(directory, name));
    } else if (depth > 0 && entry.isDirectory() && name !== "node_modules" && !name.startsWith(".")) {
      collectGeneratedFilesUnder(join(directory, name), depth - 1, out);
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

function installedPackageSrc(
  nodeModulesDirs: readonly string[],
  name: string,
): { readonly srcDir: string; readonly isSymlink: boolean } | null {
  for (const nodeModules of nodeModulesDirs) {
    const installed = join(nodeModules, name);
    if (!existsSync(join(installed, "package.json"))) continue;
    const srcDir = join(installed, "src");
    if (!existsSync(srcDir)) return null;
    const isSymlink = lstatSync(installed).isSymbolicLink();
    return { srcDir: isSymlink ? join(realpathSync(installed), "src") : srcDir, isSymlink };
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

function unionMembers(union: ESTree.TSUnionType): string[] | null {
  const members: string[] = [];
  for (const type of union.types) {
    if (type.type === "TSNullKeyword" || type.type === "TSUndefinedKeyword") continue;
    if (type.type !== "TSLiteralType" || type.literal.type !== "Literal" || typeof type.literal.value !== "string") return null;
    members.push(type.literal.value);
  }
  return members;
}

function selectsKeys(union: Node): boolean {
  const parent = parentOf(union);
  if (parent?.type === "TSIndexedAccessType") return parent.indexType === union;
  if (parent?.type !== "TSTypeParameterInstantiation") return false;
  const reference = parentOf(parent);
  return reference?.type === "TSTypeReference" && reference.typeName.type === "Identifier" &&
    KEY_SELECTORS.has(reference.typeName.name) && parent.params[1] === union;
}

function isStringRecord(type: Node | undefined): boolean {
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return false;
  const [first, second] = type.typeArguments?.params ?? [];
  if (type.typeName.name === "Readonly" || type.typeName.name === "Partial") return isStringRecord(first);
  return type.typeName.name === "Record" && first?.type === "TSStringKeyword" && second !== undefined;
}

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
        if (values?.type !== "ArrayExpression" || node.callee.type !== "MemberExpression") return;
        const chain = zodSchemaChain(node, context.sourceCode);
        if (chain?.base !== node || chain.factory !== "enum") return;
        const members = stringMembers(values.elements);
        if (members !== null && members.length > 0) candidates.push({ node, members });
      },
      TSAsExpression(node) {
        const array = unwrapExpression(node.expression);
        if (node.typeAnnotation.type !== "TSTypeReference" || node.typeAnnotation.typeName.type !== "Identifier" ||
          node.typeAnnotation.typeName.name !== "const" || array.type !== "ArrayExpression" || isTied(node)) return;
        const members = stringMembers(array.elements);
        if (members !== null && members.length > 0 && parentOf(node)?.type === "VariableDeclarator") candidates.push({ node, members });
      },
      VariableDeclarator(node) {
        const init = node.init === null || node.init === undefined ? null : unwrapExpression(node.init);
        if (node.id.type !== "Identifier" || init?.type !== "ObjectExpression" || init.properties.length === 0 ||
          !isStringRecord(node.id.typeAnnotation?.typeAnnotation)) return;
        const keys = init.properties.map((property) => property.type === "Property" && !property.computed
          ? property.key.type === "Identifier" ? property.key.name : property.key.type === "Literal" && typeof property.key.value === "string" ? property.key.value : null
          : null);
        if (keys.every((key) => key !== null)) candidates.push({ node, members: keys });
      },
      TSUnionType(node) {
        const members = unionMembers(node);
        if (members === null || members.length < 2 || selectsKeys(node)) return;
        const parent = parentOf(node);
        if (parent?.type === "TSTypeAliasDeclaration") candidates.push({ node: parent, members });
        else if (!members.every((member) => HTTP_METHODS.has(member))) candidates.push({ node, members });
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
