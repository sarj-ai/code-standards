/**
 * @fileoverview no-duplicate-type-declaration — one named type shape, one declaration.
 *
 * A module that copies another module's interface, object type, literal union or Zod schema under the same name
 * keeps two definitions of one domain shape, and the copies drift apart when only one is edited. The rule indexes
 * module-level declarations under the Oxlint working directory and reports a declaration whose name and body repeat
 * one in another production module, unless it is the one exported declaration among the copies.
 */

import { relative } from "node:path";

import { defineRule, type ESTree } from "../types.js";
import { forEachOwnAstChild } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { canImport } from "./_can-import.js";
import {
  candidatePaths,
  DECLARATION_FILE,
  type DeclarationIndex,
  declarationIndex,
  lineOf,
  parsedCandidate,
  SOURCE_FILE,
} from "./_declaration-index.js";
import { parseModuleSource } from "./_shadcn-project.js";

const NAME = "no-duplicate-type-declaration";
const TYPE_OR_INTERFACE_NAME = /\b(interface|type)(?:\s|\/\*(?:[^*]|\*(?!\/))*\*\/|\/\/[^\r\n\u2028\u2029]*(?![^\r\n\u2028\u2029]))+([A-Za-z_$][\w$]*)/gu;
const CONST_NAME = /\bconst(?:\s|\/\*(?:[^*]|\*(?!\/))*\*\/|\/\/[^\r\n\u2028\u2029]*(?![^\r\n\u2028\u2029]))+([A-Za-z_$][\w$]*)/gu;
const HAS_ZOD_SHAPE = /\bz(?:\s|\/\*(?:[^*]|\*(?!\/))*\*\/|\/\/[^\r\n]*(?![^\r\n]))*\.\s*(?:object|strictObject|looseObject|discriminatedUnion|union|enum|tuple)\b|\bbrand\b/u;
const COMMENT_RE = /\/\*[\s\S]*?\*\/|\/\/[^\r\n\u2028\u2029]*/gu;
const IDENTIFIER_TOKEN = /[A-Za-z_$][\w$]*/gu;
const ZOD_SHAPES: ReadonlySet<string> = new Set(["object", "strictObject", "looseObject", "discriminatedUnion", "union", "enum", "tuple"]);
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

type TypeIndex = DeclarationIndex<readonly Declaration[]>;

const indexes = new Map<string, TypeIndex>();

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
  if (type.type !== "TSUnionType" || type.types.length < MIN_MEMBERS) return false;
  return isLiteralUnion(type) || type.types.some((member) => member.type === "TSTypeLiteral" && member.members.length >= MIN_MEMBERS);
}

/** `z.object({...})`, `z.enum([...])` and the other compound Zod factories, optionally followed by method calls, or any schema with a named brand. */
function isZodShape(expression: ESTree.Expression): boolean {
  let current: ESTree.Node = expression;
  let branded = false;
  while (current.type === "CallExpression" && current.callee.type === "MemberExpression") {
    const object: ESTree.Node = current.callee.object;
    const property: ESTree.Node = current.callee.property;
    if (object.type === "Identifier" && object.name === "z" && property.type === "Identifier") {
      return branded || ZOD_SHAPES.has(property.name) && current.arguments.some(hasMembers);
    }
    branded ||= property.type === "Identifier" && property.name === "brand" && current.typeArguments?.params[0]?.type === "TSLiteralType";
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
  if (body.type === "TSTypeAliasDeclaration" && body.typeAnnotation.type === "TSUnionType" && isLiteralUnion(body.typeAnnotation)) {
    return normalizeLiteralUnion(body, body.typeAnnotation, source);
  }
  return normalizeSource(body, source);
}

// Whether every arm of a union type is a literal type.
function isLiteralUnion(type: ESTree.TSUnionType): boolean {
  return type.types.every((member) => member.type === "TSLiteralType");
}

// Canonicalize literal union aliases independently of member order and duplicates while keeping header identity.
function normalizeLiteralUnion(
  declaration: ESTree.TSTypeAliasDeclaration,
  union: ESTree.TSUnionType,
  source: string,
) {
  const parameters = declaration.typeParameters === null ? null : normalizeSource(declaration.typeParameters, source);
  const members = [...new Set(union.types.map((member) => JSON.stringify(normalizeSource(member, source))))].sort();
  return [declaration.declare, parameters, members];
}

function normalizeSource(body: ESTree.Node, source: string) {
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
    .replaceAll("=|", "=")
    .replaceAll(";", ",")
    .replaceAll(/,(?=[}\])>])/gu, "");
}

/** Other files' declarations with the same name and body, unless `own` is the one exported copy. */
function copies(own: Declaration, ownSource: string, index: TypeIndex): Declaration[] {
  const otherPaths = candidatePaths(index, own.kind, own.name).filter((path) => path !== own.path && canImport({ from: own.path, to: path }));
  if (otherPaths.length === 0) return [];
  const tokens = bodyTokens(own.body, ownSource);
  const others = otherPaths.flatMap((path) => matchingDeclarationsInFile(own, tokens, path, index));
  return own.exported && others.every((other) => !other.exported) ? [] : others;
}

function typeIndex(root: string): TypeIndex {
  let index = indexes.get(root);
  if (index === undefined) {
    index = declarationIndex(root, { mayDeclare, eachDeclaration, nestedPackages: true });
    indexes.set(root, index);
  }
  return index;
}

function mayDeclare(text: string, kind: string): boolean {
  return kind === "schema" ? text.includes("const") && HAS_ZOD_SHAPE.test(text) : text.includes(kind);
}

function eachDeclaration(text: string, record: (kind: string, name: string) => void): void {
  if (text.includes("interface") || text.includes("type")) {
    for (const [, kind, name] of text.matchAll(TYPE_OR_INTERFACE_NAME)) {
      if (kind !== undefined && name !== undefined) record(kind, name);
    }
  }
  if (text.includes("const") && HAS_ZOD_SHAPE.test(text)) {
    for (const [, name] of text.matchAll(CONST_NAME)) {
      if (name !== undefined) record("schema", name);
    }
  }
}

function matchingDeclarationsInFile(own: Declaration, tokens: BodyTokens, path: string, index: TypeIndex): readonly Declaration[] {
  const parsed = parsedCandidate(index, path, (text) => mayContainBody(text, tokens), (file, text) => {
    const program = parseModuleSource({ path: file, source: text });
    return program === null ? [] : declarations(program, text, file);
  });
  return parsed?.filter((other) => other.key === own.key) ?? [];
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
        let index: TypeIndex | undefined;
        const own = declarations(program, text, context.filename, (kind, name) => {
          index ??= typeIndex(context.cwd);
          const paths = candidatePaths(index, kind, name);
          return paths.length > 1 || (paths.length === 1 && paths[0] !== context.filename);
        });
        if (own.length === 0 || index === undefined) return;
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
