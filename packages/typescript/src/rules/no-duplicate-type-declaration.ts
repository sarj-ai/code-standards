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
import { forEachOwnAstChild } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { parseModuleSource } from "./_shadcn-project.js";

const NAME = "no-duplicate-type-declaration";
const SOURCE_FILE = /\.[cm]?tsx?$/u;
const DECLARATION_FILE = /\.d\.[cm]?tsx?$/u;
const SKIPPED_DIRECTORY = /^(?:node_modules|dist|build|coverage|out|tests?|__tests__|__mocks__|fixtures|__fixtures__|__testfixtures__|e2e|integration|generated|__generated__|openapi-gen|vendor|vendored|third[-_]?party|__pycache__|\.\w.*)$/u;
const TYPE_OR_INTERFACE_NAME = /\b(interface|type)(?:\s|\/\*[\s\S]*?\*\/|\/\/[^\r\n\u2028\u2029]*)+([A-Za-z_$][\w$]*)/gu;
const CONST_NAME = /\bconst(?:\s|\/\*[\s\S]*?\*\/|\/\/[^\r\n\u2028\u2029]*)+([A-Za-z_$][\w$]*)/gu;
const HAS_ZOD_SHAPE = /\bz(?:\s|\/\*[\s\S]*?\*\/|\/\/[^\r\n]*)*\.\s*(?:object|strictObject|looseObject|discriminatedUnion|union|enum|tuple)\b/u;
const COMMENT_RE = /\/\*[\s\S]*?\*\/|\/\/[^\r\n\u2028\u2029]*/gu;
const IDENTIFIER_TOKEN = /[A-Za-z_$][\w$]*/gu;
const ZOD_SHAPES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject", "discriminatedUnion", "union", "enum", "tuple"]);
const MAX_FILE_BYTES = 1_048_576;
const MIN_MEMBERS = 2;

interface BodyTokens {
  readonly identifiers: readonly string[];
  readonly strings: readonly string[];
}

interface Declaration {
  readonly path: string;
  readonly kind: string;
  readonly name: string;
  readonly key: string;
  readonly exported: boolean;
  readonly line: number;
  readonly node: ESTree.Node;
  readonly body: ESTree.Node;
}

interface DeclarationIndex {
  readonly pathsByKindName: ReadonlyMap<string, readonly string[]>;
  readonly textByPath: ReadonlyMap<string, string>;
  readonly parsed: Map<string, readonly Declaration[]>;
}

const indexes = new Map<string, DeclarationIndex>();

/** The module-level type, interface and Zod schema declarations of `program` that carry at least two members. */
function declarations(
  program: ESTree.Program,
  text: string,
  path: string,
  include?: (kind: string, name: string) => boolean,
): Declaration[] {
  let localExports: Set<string> | undefined;
  for (const statement of program.body) {
    if (statement.type !== "ExportNamedDeclaration" || statement.source !== null) continue;
    for (const specifier of statement.specifiers) {
      if (specifier.local.type === "Identifier") (localExports ??= new Set()).add(specifier.local.name);
    }
  }

  const found: Declaration[] = [];
  for (const statement of program.body) {
    const exported = statement.type === "ExportNamedDeclaration";
    const declaration = exported ? statement.declaration : statement;
    if (declaration === null) continue;
    for (const [name, kind, body, node] of shapes(declaration)) {
      if (include?.(kind, name) === false) continue;
      found.push({
        path,
        kind,
        name,
        key: JSON.stringify([kind, name, normalize(body, text)]),
        exported: exported || localExports?.has(name) === true,
        line: lineOf(text, node.start),
        node,
        body,
      });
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

/** Preserve literal boundaries and values while normalizing formatting in the gaps between them. */
function normalize(body: ESTree.Node, source: string) {
  const literals: { start: number; end: number; value: readonly (string | boolean)[] }[] = [];
  const pending: ESTree.Node[] = [body];
  for (let node = pending.pop(); node !== undefined; node = pending.pop()) {
    if (node.type === "Literal" && "regex" in node) {
      literals.push({ start: node.start, end: node.end, value: ["regexp", node.regex.pattern, node.regex.flags] });
    } else if (node.type === "Literal" && typeof node.value === "string") {
      literals.push({ start: node.start, end: node.end, value: ["string", node.value] });
    } else if (node.type === "TemplateElement") {
      literals.push({ start: node.start, end: node.end, value: ["template", node.value.raw, node.tail] });
    } else if (node.type === "JSXText") {
      literals.push({ start: node.start, end: node.end, value: ["jsx", node.raw ?? node.value] });
    } else {
      forEachOwnAstChild(node, (child) => { pending.push(child); });
    }
  }

  literals.sort((left, right) => left.start - right.start);
  let offset = body.start;
  const parts = literals.map(({ start, end, value }) => {
    const gap = normalizeFormatting(source.slice(offset, start));
    offset = end;
    return [gap, value];
  });
  const tail = source.slice(offset, body.end);
  return [parts, normalizeFormatting(body.type === "TSTypeAliasDeclaration" ? tail.replace(/;\s*$/u, "") : tail)];
}

function normalizeFormatting(text: string): string {
  return text
    .replaceAll(/\/\*[\s\S]*?\*\/|\/\/[^\r\n\u2028\u2029]*/gu, "")
    .replaceAll(/\s+/gu, "")
    .replaceAll(";", ",")
    .replaceAll(/,(?=[}\])>])/gu, "");
}

function lineOf(text: string, offset: number): number {
  return text.slice(0, offset).split("\n").length;
}

/** The declaration index for `root`, built once per process; candidate files are parsed on first use. */
function declarationIndex(root: string): DeclarationIndex {
  const cached = indexes.get(root);
  if (cached !== undefined) return cached;
  const { pathsByKindName, textByPath } = namedSources(root);
  const index: DeclarationIndex = { pathsByKindName, textByPath, parsed: new Map() };
  indexes.set(root, index);
  return index;
}

function namedSources(root: string): { readonly pathsByKindName: Map<string, string[]>; readonly textByPath: Map<string, string> } {
  const pathsByKindName = new Map<string, string[]>();
  const allTexts = new Map<string, string>();
  const files: string[] = [];
  collectSourceFiles(root, root, files);
  for (const path of files) {
    const text = readSmallFile(path);
    if (text === null || isGeneratedFile({ filename: path, cwd: root }, text)) continue;
    if (indexFileDeclarations(pathsByKindName, { path, text })) allTexts.set(path, text);
  }
  // Retain source text only for files that share a `kind:name` with at least one other file.
  const textByPath = new Map<string, string>();
  for (const paths of pathsByKindName.values()) {
    if (paths.length < 2) continue;
    for (const path of paths) {
      if (!textByPath.has(path)) {
        const text = allTexts.get(path);
        if (text !== undefined) textByPath.set(path, text);
      }
    }
  }
  return { pathsByKindName, textByPath };
}

function indexFileDeclarations(
  pathsByKindName: Map<string, string[]>,
  file: { readonly path: string; readonly text: string },
): boolean {
  let recorded = false;
  if (file.text.includes("interface") || file.text.includes("type")) {
    for (const match of file.text.matchAll(TYPE_OR_INTERFACE_NAME)) {
      const kind = match[1];
      const name = match[2];
      if (kind !== undefined && name !== undefined) {
        recordNamedPath(pathsByKindName, { key: `${kind}:${name}`, path: file.path });
        recorded = true;
      }
    }
  }
  if (file.text.includes("const") && HAS_ZOD_SHAPE.test(file.text)) {
    for (const match of file.text.matchAll(CONST_NAME)) {
      const name = match[1];
      if (name !== undefined) {
        recordNamedPath(pathsByKindName, { key: `schema:${name}`, path: file.path });
        recorded = true;
      }
    }
  }
  return recorded;
}

function recordNamedPath(pathsByKindName: Map<string, string[]>, entry: { readonly key: string; readonly path: string }): void {
  const paths = pathsByKindName.get(entry.key);
  if (paths === undefined) pathsByKindName.set(entry.key, [entry.path]);
  else if (paths.at(-1) !== entry.path) paths.push(entry.path);
}

/** Non-test, non-declaration TypeScript files under `directory`. */
function collectSourceFiles(root: string, directory: string, files: string[]): void {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) {
      if (!SKIPPED_DIRECTORY.test(entry.name)) collectSourceFiles(root, path, files);
    } else if (entry.isFile() && SOURCE_FILE.test(entry.name) && !DECLARATION_FILE.test(entry.name) && !isTestFile({ filename: path, cwd: root })) {
      files.push(path);
    }
  }
}

function readSmallFile(path: string): string | null {
  try {
    return statSync(path).size > MAX_FILE_BYTES ? null : readFileSync(path, "utf8");
  } catch {
    return null;
  }
}

/** Other files' declarations with the same name and body, unless `own` is the one exported copy. */
function copies(own: Declaration, ownSource: string, index: DeclarationIndex): Declaration[] {
  const otherPaths = (index.pathsByKindName.get(`${own.kind}:${own.name}`) ?? []).filter((path) => path !== own.path);
  if (otherPaths.length === 0) return [];
  const tokens = bodyTokens(own.body, ownSource);
  const others = otherPaths.flatMap((path) => matchingDeclarationsInFile(own, tokens, path, index));
  return own.exported && others.every((other) => !other.exported) ? [] : others;
}

function matchingDeclarationsInFile(own: Declaration, tokens: BodyTokens, path: string, index: DeclarationIndex): Declaration[] {
  const cached = index.parsed.get(path);
  if (cached !== undefined) return cached.filter((other) => other.key === own.key);
  const text = index.textByPath.get(path) ?? readSmallFile(path);
  if (text === null || !mayContainBody(text, tokens)) return [];
  return parsedDeclarations(index, path, text).filter((other) => other.key === own.key);
}

function parsedDeclarations(index: DeclarationIndex, path: string, knownText: string): readonly Declaration[] {
  const cached = index.parsed.get(path);
  if (cached !== undefined) return cached;
  const program = parseModuleSource({ path, source: knownText });
  const found = program === null ? [] : declarations(program, knownText, path);
  index.parsed.set(path, found);
  return found;
}

/** Required identifier and string tokens of `body` that any structurally identical declaration must contain. */
function bodyTokens(body: ESTree.Node, source: string): BodyTokens {
  const literals: { readonly start: number; readonly end: number; readonly stringValue: string | null }[] = [];
  const pending: ESTree.Node[] = [body];
  for (let node = pending.pop(); node !== undefined; node = pending.pop()) {
    if (node.type === "Literal" && "regex" in node) {
      literals.push({ start: node.start, end: node.end, stringValue: null });
    } else if (node.type === "Literal" && typeof node.value === "string") {
      literals.push({ start: node.start, end: node.end, stringValue: node.value });
    } else if (node.type === "TemplateElement" || node.type === "JSXText") {
      literals.push({ start: node.start, end: node.end, stringValue: null });
    } else {
      forEachOwnAstChild(node, (child) => { pending.push(child); });
    }
  }
  literals.sort((left, right) => left.start - right.start);
  const identifiers = new Set<string>();
  const strings = new Set<string>();
  const addGapIdentifiers = (raw: string): void => {
    const cleaned = raw.replaceAll(COMMENT_RE, " ");
    for (const match of cleaned.matchAll(IDENTIFIER_TOKEN)) {
      identifiers.add(match[0]);
    }
  };
  let offset = body.start;
  for (const { start, end, stringValue } of literals) {
    addGapIdentifiers(source.slice(offset, start));
    if (stringValue !== null && stringValue.length > 0) strings.add(stringValue);
    offset = end;
  }
  addGapIdentifiers(source.slice(offset, body.end));
  // Check longest/rarest tokens first so mismatches fail on the first check.
  const sortLongest = (left: string, right: string): number => right.length - left.length;
  return {
    identifiers: [...identifiers].sort(sortLongest),
    strings: [...strings].sort(sortLongest),
  };
}

function mayContainBody(text: string, tokens: BodyTokens): boolean {
  if (!text.includes("\\u") && tokens.identifiers.some((identifier) => !text.includes(identifier))) return false;
  return text.includes("\\") || tokens.strings.every((value) => text.includes(value));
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
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if (relative(context.cwd, context.filename).startsWith("..") || !SOURCE_FILE.test(context.filename) ||
          DECLARATION_FILE.test(context.filename) || isTestFile(file) || isGeneratedFile(file, text) ||
          (!text.includes("interface") && !text.includes("type") && !text.includes("const"))) return false;
        return undefined;
      },
      Program(program: ESTree.Program) {
        const text = context.sourceCode.text;
        const own = declarations(program, text, context.filename, (kind, name) => {
          const paths = declarationIndex(context.cwd).pathsByKindName.get(`${kind}:${name}`);
          return paths !== undefined && (paths.length > 1 || paths[0] !== context.filename);
        });
        if (own.length === 0) return;
        const index = declarationIndex(context.cwd);
        for (const declaration of own) {
          const others = copies(declaration, text, index);
          const other = others.find((item) => item.exported) ?? others[0];
          if (other === undefined) continue;
          context.report({ node: declaration.node, messageId: "duplicateType", data: { name: declaration.name, other: `${relative(context.cwd, other.path)}:${other.line}` } });
        }
      },
    };
  },
});
