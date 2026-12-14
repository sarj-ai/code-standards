/**
 * @fileoverview no-duplicate-type-declaration — one named type shape, one declaration.
 *
 * A module that copies another module's interface, object type, literal union or Zod schema under the same name
 * keeps two definitions of one domain shape, and the copies drift apart when only one is edited. The rule indexes
 * module-level declarations under the Oxlint working directory and reports a declaration whose name and body repeat
 * one in another production module, unless it is the one exported declaration among the copies.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { parsedProjectModule } from "./_shadcn-project.js";

const NAME = "no-duplicate-type-declaration";
const SOURCE_FILE = /\.[cm]?tsx?$/u;
const DECLARATION_FILE = /\.d\.[cm]?tsx?$/u;
const SKIPPED_DIRECTORY = /^(?:node_modules|dist|build|coverage|out|\.\w.*)$/u;
const DECLARED_NAME = /\b(?:interface|type|const)\s+([A-Z][\w$]*)/gu;
const ZOD_SHAPES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject", "discriminatedUnion", "union", "enum", "tuple"]);
const MAX_FILE_BYTES = 1_048_576;
const MIN_MEMBERS = 2;

interface Declaration {
  readonly path: string;
  readonly key: string;
  readonly exported: boolean;
  readonly line: number;
  readonly node: ESTree.Node;
}

interface DeclarationIndex {
  readonly pathsByName: ReadonlyMap<string, readonly string[]>;
  readonly parsed: Map<string, readonly Declaration[]>;
}

const indexes = new Map<string, DeclarationIndex>();

/** The module-level type, interface and Zod schema declarations of `program` that carry at least two members. */
function declarations(program: ESTree.Program, text: string, path: string): Declaration[] {
  const found: Declaration[] = [];
  for (const statement of program.body) {
    const exported = statement.type === "ExportNamedDeclaration";
    const declaration = exported ? statement.declaration : statement;
    if (declaration === null) continue;
    for (const [name, kind, body, node] of shapes(declaration)) {
      found.push({ path, key: `${kind}:${name}:${normalize(text.slice(body.start, body.end))}`, exported, line: lineOf(text, node.start), node });
    }
  }
  return found;
}

/** `[name, kind, body, name node]` of each shape declared by a module-level statement. */
function shapes(statement: ESTree.Node): [string, string, ESTree.Node, ESTree.Node][] {
  if (statement.type === "TSInterfaceDeclaration") {
    return statement.body.body.length >= MIN_MEMBERS ? [[statement.id.name, "interface", statement, statement.id]] : [];
  }
  if (statement.type === "TSTypeAliasDeclaration") {
    return isTypeShape(statement.typeAnnotation) ? [[statement.id.name, "type", statement, statement.id]] : [];
  }
  if (statement.type !== "VariableDeclaration" || statement.kind !== "const") return [];
  return statement.declarations.flatMap((item): [string, string, ESTree.Node, ESTree.Node][] =>
    item.id.type === "Identifier" && item.init !== null && isZodShape(item.init) ? [[item.id.name, "schema", item.init, item.id]] : []
  );
}

function isTypeShape(type: ESTree.TSType): boolean {
  if (type.type === "TSTypeLiteral") return type.members.length >= MIN_MEMBERS;
  return type.type === "TSUnionType" && type.types.length >= MIN_MEMBERS && type.types.every((member) => member.type === "TSLiteralType");
}

/** `z.object({...})`, `z.enum([...])` and the other compound Zod factories, optionally followed by method calls. */
function isZodShape(expression: ESTree.Expression): boolean {
  let current: ESTree.Node = expression;
  while (current.type === "CallExpression" && current.callee.type === "MemberExpression") {
    const object: ESTree.Node = current.callee.object;
    const property: ESTree.Node = current.callee.property;
    if (object.type === "Identifier" && object.name === "z" && property.type === "Identifier") {
      return ZOD_SHAPES.has(property.name) && current.arguments.some(hasMembers);
    }
    current = object;
  }
  return false;
}

function hasMembers(argument: ESTree.Node): boolean {
  if (argument.type === "ObjectExpression") return argument.properties.length >= MIN_MEMBERS;
  return argument.type === "ArrayExpression" && argument.elements.length >= MIN_MEMBERS;
}

/** Declaration text without comments, whitespace, quote style or separator style, so formatting does not matter. */
function normalize(text: string): string {
  return text
    .replaceAll(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/gu, "")
    .replaceAll(/\s+/gu, "")
    .replaceAll("'", "\"")
    .replaceAll(";", ",")
    .replaceAll(/,(?=[}\])>])/gu, "");
}

function lineOf(text: string, offset: number): number {
  return text.slice(0, offset).split("\n").length;
}

/** The declaration index for `root`, built once per process; candidate files are parsed on first use. */
function declarationIndex(root: string): DeclarationIndex {
  const index = indexes.get(root) ?? { pathsByName: namedSources(root), parsed: new Map<string, readonly Declaration[]>() };
  indexes.set(root, index);
  return index;
}

function namedSources(root: string): Map<string, string[]> {
  const pathsByName = new Map<string, string[]>();
  for (const path of sourceFiles(root, root)) {
    const text = readSmallFile(path);
    if (text === null || isGeneratedFile({ filename: path, cwd: root }, text)) continue;
    for (const name of new Set(Array.from(text.matchAll(DECLARED_NAME), (match) => match[1] ?? ""))) {
      pathsByName.set(name, [...(pathsByName.get(name) ?? []), path]);
    }
  }
  return pathsByName;
}

/** Non-test, non-declaration TypeScript files under `directory`. */
function sourceFiles(root: string, directory: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory() && !SKIPPED_DIRECTORY.test(entry.name)) files.push(...sourceFiles(root, path));
    if (entry.isFile() && SOURCE_FILE.test(entry.name) && !DECLARATION_FILE.test(entry.name) && !isTestFile({ filename: path, cwd: root })) files.push(path);
  }
  return files;
}

function readSmallFile(path: string): string | null {
  try {
    return statSync(path).size > MAX_FILE_BYTES ? null : readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

function parsedDeclarations(index: DeclarationIndex, path: string): readonly Declaration[] {
  const cached = index.parsed.get(path);
  if (cached !== undefined) return cached;
  const text = readSmallFile(path);
  const program = text === null ? null : parsedProjectModule(path);
  const found = program === null || text === null ? [] : declarations(program, text, path);
  index.parsed.set(path, found);
  return found;
}

/** Other files' declarations with the same name and body, unless `own` is the one exported copy. */
function copies(own: Declaration, name: string, index: DeclarationIndex): Declaration[] {
  const others = (index.pathsByName.get(name) ?? [])
    .filter((path) => path !== own.path)
    .flatMap((path) => parsedDeclarations(index, path).filter((other) => other.key === own.key));
  return own.exported && others.every((other) => !other.exported) ? [] : others;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Declare each named type shape once and import it, instead of copying it into another module.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      duplicateType: "`{{name}}` repeats the declaration in {{other}}. Import that declaration (export it if needed) instead of keeping a copy that can drift.",
    },
  },
  createOnce(context) {
    return {
      Program(program: ESTree.Program) {
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if (relative(context.cwd, context.filename).startsWith("..") || !SOURCE_FILE.test(context.filename) || DECLARATION_FILE.test(context.filename) || isTestFile(file) || isGeneratedFile(file, text)) return;
        const own = declarations(program, text, context.filename);
        if (own.length === 0) return;
        const index = declarationIndex(context.cwd);
        for (const declaration of own) {
          const name = declaration.node.type === "Identifier" ? declaration.node.name : "";
          const others = copies(declaration, name, index);
          const other = others.find((item) => item.exported) ?? others[0];
          if (other === undefined) continue;
          context.report({ node: declaration.node, messageId: "duplicateType", data: { name, other: `${relative(context.cwd, other.path)}:${other.line}` } });
        }
      },
    };
  },
});
