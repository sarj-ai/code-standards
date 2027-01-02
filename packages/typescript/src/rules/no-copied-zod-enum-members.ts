/**
 * @fileoverview no-copied-zod-enum-members — a `z.enum` that writes out a closed set already declared in this file or another module.
 *
 * The union, list or schema and the copied enum drift apart without a compile error, and then parsing refuses a value
 * that the rest of the program accepts. The text of the package's files gives the exported declarations that may hold
 * the same members, and only those files are parsed.
 */

import { dirname, relative, sep } from "node:path";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isConstAssertion, isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { IDENTIFIER_NAME } from "../utils/syntax-kinds.js";
import { isZodModule } from "../utils/zod.js";
import { declarationIndex, lineOf } from "./_declaration-index.js";
import { findPackageRoot, parseModuleSource } from "./_shadcn-project.js";
import { zodFactory } from "./_zod-schema.js";
import {
  collectConstrainedNames,
  isModuleLevelConst,
  isPreferZodInferModuleReshaper,
  isPreferZodInferTypeConstraintName,
  preferZodInferOwnsDefaultTwin,
} from "./prefer-zod-infer.js";

const NAME = "no-copied-zod-enum-members";
// Two members are mostly pairs such as `"ar" | "en"`, which nobody extends.
const MIN_MEMBERS = 3;
// Equal sets of this size are nearly always one domain, whatever they are called.
const MIN_UNNAMED_MEMBERS = 4;
const DECLARATION = /^[ \t]*export\s+(?:declare\s+)?(?:type|const)\s[^=\n]*=((?:[\s|,[\]()]|<const>|[$A-Za-z0-9_]+\.enum\(|"[^"\\\n]*"|'[^'\\\n]*'|`[^`\\$\n]*`)*)/gmu;
const LOCAL_DECLARATION = /^[ \t]*(?:export\s+)?(?:declare\s+)?(?:type|const)\s[^=\n]*=((?:[\s|,[\]()]|<const>|[$A-Za-z0-9_]+\.enum\(|"[^"\\\n]*"|'[^'\\\n]*'|`[^`\\$\n]*`)*)/gmu;
const NAMED_EXPORT = /(?:^|[;}\s])export(?:\s+type)?\s*\{[^}]*\}(?!\s*from\b)/mu;
// Unions anywhere in a file that may belong to a field; parsing tells which ones do.
const UNION = /(?:"[^"\\\n]*"|'[^'\\\n]*')(?:[\s()]*\|[\s()]*(?:"[^"\\\n]*"|'[^'\\\n]*'|null\b|undefined\b))+/gu;
const CHAR_NEWLINE = 10;
const CHAR_DQUOTE = 34;
const CHAR_DOLLAR = 36;
const CHAR_SQUOTE = 39;
const CHAR_STAR = 42;
const CHAR_PLUS = 43;
const CHAR_MINUS = 45;
const CHAR_SLASH = 47;
const CHAR_EQUALS = 61;
const CHAR_GT = 62;
const CHAR_LBRACKET = 91;
const CHAR_BACKSLASH = 92;
const CHAR_RBRACKET = 93;
const CHAR_BACKTICK = 96;
const CHAR_LBRACE = 123;
const CHAR_RBRACE = 125;
// ( , [ { ; : ? = ! & | ^ ~ * %
const REGEX_PREV_CHARS: ReadonlySet<number> = new Set([40, 44, 91, 123, 59, 58, 63, 61, 33, 38, 124, 94, 126, 42, 37]);
const REGEX_PREV_WORD = /^(?:return|case|default|in|of|typeof|void|delete|throw|new|yield|await|else|do|instanceof)$/u;

type Files = ReadonlyMap<string, string>;

interface ClosedSet {
  readonly kind: "union" | "list" | "schema" | "field";
  // For a field, the type that reads it, such as `Job["status"]`.
  readonly name: string;
  // The original declaration name when re-exported under an alias.
  readonly localName?: string;
  // The key of a field.
  readonly key?: string;
  // Owner and property names of a field, without type wrappers.
  readonly semantic?: string;
  readonly path: string;
  readonly start: number;
  readonly line: number;
  readonly members: readonly string[];
  // The module that a schema's `z` comes from.
  readonly zod?: string | undefined;
  readonly exported?: boolean;
  readonly inlineExport?: boolean;
  // Whether a union declaration is eligible for `prefer-zod-infer`'s enum-twin check.
  readonly exactTwin?: boolean;
  readonly declarator?: ESTree.VariableDeclarator;
  readonly ownerDeclaration?: ESTree.TSInterfaceDeclaration | ESTree.TSTypeAliasDeclaration;
}

interface NamedExports {
  readonly types: ReadonlyMap<string, string>;
  readonly values: ReadonlyMap<string, string>;
}

interface SharedCandidate {
  readonly node: ESTree.CallExpression;
  readonly named: boolean;
}

interface TwinContext {
  readonly constrainedTypeNames: ReadonlySet<string>;
  readonly reshapedSchemaNames: ReadonlySet<string>;
  readonly preferZodInferSchemas: readonly { readonly name: string; readonly key: string }[];
}

const candidates = new Map<string, ReadonlyMap<string, Files>>();
const closedSets = new Map<string, readonly ClosedSet[]>();

function keyOf(members: readonly string[]): string {
  return JSON.stringify([...new Set(members)].sort());
}

function findCopiedSet(input: {
  readonly node: ESTree.CallExpression;
  readonly members: readonly string[];
  readonly root: string | null;
  readonly filename: string;
  readonly source: SourceCode;
  readonly currentSets: readonly ClosedSet[];
  readonly zodNamespaces: ReadonlySet<string>;
  readonly inferredSchemaNames: ReadonlySet<string>;
  readonly getTwinContext: () => TwinContext;
}): ClosedSet | undefined {
  const { node, members, root, filename, source, currentSets, zodNamespaces, inferredSchemaNames, getTwinContext } = input;
  const distinct = new Set(members).size;
  const key = keyOf(members);
  const holder = holderName(node);
  const words = wordsOf(holder);
  const zod = zodModule(node.callee.type === "MemberExpression" ? node.callee.object : node.callee, source.ast);
  const declarator = topLevelConstDeclarator(node);
  const sameFileSets = currentSets.filter((set) => keyOf(set.members) === key);
  const isExported = declarator !== null && sameFileSets.some(({ name, kind, exported }) => exported === true && name === holder && kind === "schema");
  const deferredToPreferZodInfer = isDeferredToPreferZodInfer({ declarator, holder, key, node, sameFileSets, source, getTwinContext });
  const topLevelSchemaName = moduleLevelSchemaName(node, true);
  const hasInferredType = topLevelSchemaName !== null && inferredSchemaNames.has(topLevelSchemaName);
  const enclosingConst = enclosingModuleConstDeclarator(node);
  const eligibleSameFile = deferredToPreferZodInfer
    ? []
    : sameFileSets.filter((set) =>
      set.kind !== "schema" &&
      !(set.kind === "field" && (hasInferredType || isObjectTwinOwnedByPreferZodInfer({ set, enclosingConst, zodNamespaces, getTwinContext }))) &&
      (set.kind !== "list" || isVisibleList(set, node, source)));
  const otherSets = root === null
    ? []
    : [...candidatesIn(root).get(key) ?? []]
      .filter(([path]) => path !== filename)
      .flatMap(([path, text]) => closedSetsIn(path, text))
      .filter((set) => keyOf(set.members) === key);
  return [...eligibleSameFile, ...otherSets]
    .filter(({ name, key: field = name }) => distinct >= MIN_UNNAMED_MEMBERS || isNamedAlike(words, wordsOf(field)))
    // Of two exported schemas, one may stay. `no-duplicate-type-declaration` reports equal ones of one name.
    .filter((set) => set.kind !== "schema" || set.zod === zod && node.arguments.length === 1 && !(isExported && filename < set.path) &&
      !(declarator !== null && (set.localName ?? set.name) === holder && set.members.join("\n") === members.join("\n")))
    .sort(byCloseness(words, filename))[0];
}

// By their members, the files of the package at `root` with an exported declaration that may write them out.
function candidatesIn(root: string): ReadonlyMap<string, Files> {
  const cached = candidates.get(root);
  if (cached !== undefined) return cached;
  const found = new Map<string, Map<string, string>>();
  const { entries } = declarationIndex(root, { mayDeclare: null, eachDeclaration: () => undefined, nestedPackages: false });
  for (const { path, text } of entries ?? []) {
    const file = { filename: path, cwd: root };
    if (!text.includes("export") || isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, text)) continue;
    for (const key of candidateKeys(text)) {
      const files = found.get(key);
      if (files === undefined) found.set(key, new Map([[path, text]]));
      else files.set(path, text);
    }
  }
  candidates.set(root, found);
  return found;
}

function candidateKeys(text: string): readonly string[] {
  const clean = stripComments(text);
  if (!clean.includes("export")) return [];
  const hasNamedExport = NAMED_EXPORT.test(clean);
  const typePattern = hasNamedExport
    ? /^[ \t]*(?:export\s+)?(?:declare\s+)?(?:interface|type)\s/mu
    : /^[ \t]*export\s+(?:declare\s+)?(?:interface|type)\s/mu;
  const unions = typePattern.test(clean) ? Array.from(clean.matchAll(UNION), ([union]) => union) : [];
  const declarationPattern = hasNamedExport ? LOCAL_DECLARATION : DECLARATION;
  const keys: string[] = [];
  for (const written of [...Array.from(clean.matchAll(declarationPattern), ([, list = ""]) => list), ...unions]) {
    const members = Array.from(written.matchAll(/"[^"]*"|'[^']*'|`[^`]*`/gu), ([member]) => member.slice(1, -1));
    if (new Set(members).size >= MIN_MEMBERS) keys.push(keyOf(members));
  }
  return keys;
}

interface ScanState {
  index: number;
  chunkStart: number;
  regexAllowed: boolean;
}

// Replaces `//...` and `/*...*/` outside strings, nested templates and regexes while preserving line breaks.
function stripComments(text: string): string {
  if (!text.includes("//") && !text.includes("/*")) return text;
  const chunks: string[] = [];
  const templateDepths: number[] = [];
  const state: ScanState = { index: 0, chunkStart: 0, regexAllowed: true };
  while (state.index < text.length) {
    const ch = text.charCodeAt(state.index);
    const topDepth = templateDepths.at(-1);
    if (ch === CHAR_SQUOTE || ch === CHAR_DQUOTE) {
      state.index = scanQuoted(text, state.index, ch);
      state.regexAllowed = false;
    } else if (ch === CHAR_BACKTICK) {
      state.index += 1;
      scanTemplate(text, state, templateDepths);
    } else if ((ch === CHAR_LBRACE || ch === CHAR_RBRACE) && topDepth !== undefined) {
      scanTemplateBrace(text, state, ch, topDepth, templateDepths);
    } else if (ch === CHAR_SLASH) {
      scanSlash(text, state, chunks);
    } else {
      scanToken(text, state, ch);
    }
  }
  if (state.chunkStart === 0) return text;
  chunks.push(text.slice(state.chunkStart));
  return chunks.join("");
}

function scanQuoted(text: string, start: number, quote: number): number {
  let i = start + 1;
  while (i < text.length) {
    const ch = text.charCodeAt(i);
    if (ch === CHAR_BACKSLASH) i += 2;
    else if (ch === quote || ch === CHAR_NEWLINE) return i + 1;
    else i += 1;
  }
  return i;
}

function scanTemplate(text: string, state: ScanState, depths: number[]): void {
  let i = state.index;
  while (i < text.length) {
    const ch = text.charCodeAt(i);
    if (ch === CHAR_BACKSLASH) i += 2;
    else if (ch === CHAR_BACKTICK) {
      state.index = i + 1;
      state.regexAllowed = false;
      return;
    } else if (ch === CHAR_DOLLAR && text.charCodeAt(i + 1) === CHAR_LBRACE) {
      depths.push(0);
      state.index = i + 2;
      state.regexAllowed = true;
      return;
    } else i += 1;
  }
  state.index = i;
  state.regexAllowed = false;
}

function scanTemplateBrace(text: string, state: ScanState, ch: number, top: number, depths: number[]): void {
  if (ch === CHAR_LBRACE) {
    depths[depths.length - 1] = top + 1;
    state.index += 1;
    state.regexAllowed = true;
    return;
  }
  if (top > 0) {
    depths[depths.length - 1] = top - 1;
    state.index += 1;
    state.regexAllowed = false;
    return;
  }
  depths.pop();
  state.index += 1;
  scanTemplate(text, state, depths);
}

function scanSlash(text: string, state: ScanState, chunks: string[]): void {
  const { index } = state;
  const next = text.charCodeAt(index + 1);
  if (next === CHAR_SLASH) {
    chunks.push(text.slice(state.chunkStart, index), " ");
    const end = text.indexOf("\n", index + 2);
    const nextIndex = end === -1 ? text.length : end;
    state.index = nextIndex;
    state.chunkStart = nextIndex;
    return;
  }
  if (next === CHAR_STAR) {
    const close = text.indexOf("*/", index + 2);
    if (close === -1) {
      state.index = index + 2;
      return;
    }
    chunks.push(text.slice(state.chunkStart, index));
    const end = close + 2;
    let newlines = 0;
    for (let pos = text.indexOf("\n", index + 2); pos !== -1 && pos < end; pos = text.indexOf("\n", pos + 1)) {
      newlines += 1;
    }
    chunks.push(newlines > 0 ? "\n".repeat(newlines) : " ");
    state.index = end;
    state.chunkStart = end;
    return;
  }
  if (state.regexAllowed) {
    const after = scanRegex(text, index + 1);
    state.index = after;
    state.regexAllowed = after === index + 1;
  } else {
    state.index = index + 1;
    state.regexAllowed = true;
  }
}

function scanRegex(text: string, start: number): number {
  let i = start;
  let inClass = false;
  while (i < text.length) {
    const ch = text.charCodeAt(i);
    if (ch === CHAR_NEWLINE) return start;
    if (ch === CHAR_BACKSLASH) {
      if (text.charCodeAt(i + 1) === CHAR_NEWLINE) return start;
      i += 2;
    } else if (ch === CHAR_LBRACKET) {
      inClass = true;
      i += 1;
    } else if (ch === CHAR_RBRACKET) {
      inClass = false;
      i += 1;
    } else if (ch === CHAR_SLASH && !inClass) {
      return i + 1;
    } else {
      i += 1;
    }
  }
  return start;
}

function scanToken(text: string, state: ScanState, ch: number): void {
  if (ch === 32 || ch === 9 || ch === 10 || ch === 13 || ch === 12 || ch === 11) {
    state.index += 1;
    return;
  }
  if (isIdentStart(ch)) {
    let end = state.index + 1;
    while (end < text.length && isIdentPart(text.charCodeAt(end))) end += 1;
    state.regexAllowed = REGEX_PREV_WORD.test(text.slice(state.index, end));
    state.index = end;
    return;
  }
  if (ch === CHAR_EQUALS && text.charCodeAt(state.index + 1) === CHAR_GT) {
    state.index += 2;
    state.regexAllowed = true;
    return;
  }
  if (ch === CHAR_PLUS || ch === CHAR_MINUS) {
    const doubled = text.charCodeAt(state.index + 1) === ch;
    state.index += doubled ? 2 : 1;
    state.regexAllowed = !doubled;
    return;
  }
  state.regexAllowed = REGEX_PREV_CHARS.has(ch);
  state.index += 1;
}

function isIdentStart(ch: number): boolean {
  return (ch >= 65 && ch <= 90) || (ch >= 97 && ch <= 122) || ch === 95 || ch === 36;
}

function isIdentPart(ch: number): boolean {
  return isIdentStart(ch) || (ch >= 48 && ch <= 57);
}

function closedSetsIn(path: string, text: string): readonly ClosedSet[] {
  const cached = closedSets.get(path);
  if (cached !== undefined) return cached;
  const program = parseModuleSource({ path, source: text, options: { lang: path.endsWith("x") ? "tsx" : "ts" } });
  const sets = extractClosedSets(program, path, text, false);
  closedSets.set(path, sets);
  return sets;
}

function extractClosedSets(program: ESTree.Program | null, path: string, text: string, includePrivate: boolean): readonly ClosedSet[] {
  if (program === null) return [];
  const namedExports = collectNamedExports(program);
  return program.body.flatMap((statement) =>
    setsOfStatement(statement, { namedExports, program, includePrivate })
      .map(({ start = statement.start, ...set }) => ({ ...set, path, start, line: lineOf(text, start) })));
}

function collectNamedExports(program: ESTree.Program): NamedExports {
  const types = new Map<string, string>();
  const values = new Map<string, string>();
  for (const statement of program.body) {
    if (statement.type !== "ExportNamedDeclaration" || statement.source !== null || statement.declaration !== null) continue;
    for (const specifier of statement.specifiers) {
      if (specifier.local.type !== "Identifier" || specifier.exported.type !== "Identifier") continue;
      const local = specifier.local.name;
      const exported = specifier.exported.name;
      if (!types.has(local) || exported === local) types.set(local, exported);
      if (statement.exportKind !== "type" && specifier.exportKind !== "type" && (!values.has(local) || exported === local)) {
        values.set(local, exported);
      }
    }
  }
  return { types, values };
}

function setsOfStatement(
  statement: ESTree.Statement,
  options: { readonly namedExports: NamedExports; readonly program: ESTree.Program; readonly includePrivate: boolean },
): readonly WrittenSet[] {
  const inlineExport = statement.type === "ExportNamedDeclaration";
  const declaration = inlineExport ? statement.declaration : statement;
  if (declaration === null) return [];
  const { namedExports, program, includePrivate } = options;
  if (declaration.type === "VariableDeclaration") {
    return declaration.kind === "const"
      ? setsOfVariables(declaration.declarations, { inlineExport, namedExports, program, includePrivate })
      : [];
  }
  if (declaration.type !== "TSTypeAliasDeclaration" && declaration.type !== "TSInterfaceDeclaration") return [];
  const exportedName = inlineExport ? declaration.id.name : namedExports.types.get(declaration.id.name);
  const name = includePrivate ? declaration.id.name : exportedName;
  if (name === undefined) return [];
  const union = declaration.type === "TSTypeAliasDeclaration" ? writtenUnion(declaration, name, inlineExport) : null;
  return [...(union === null ? [] : [union]), ...writtenFields(declaration, name)];
}

function setsOfVariables(
  declarations: readonly ESTree.VariableDeclarator[],
  options: {
    readonly inlineExport: boolean;
    readonly namedExports: NamedExports;
    readonly program: ESTree.Program;
    readonly includePrivate: boolean;
  },
): readonly WrittenSet[] {
  const { inlineExport, namedExports, program, includePrivate } = options;
  const found: WrittenSet[] = [];
  for (const constant of declarations) {
    if (constant.id.type !== "Identifier") continue;
    const exportedName = inlineExport ? constant.id.name : namedExports.values.get(constant.id.name);
    const name = includePrivate ? constant.id.name : exportedName;
    if (name === undefined) continue;
    const set = writtenConstant(constant, program, name, exportedName !== undefined);
    if (set !== null) found.push(set);
  }
  return found;
}

type WrittenSet = Omit<ClosedSet, "path" | "line" | "start"> & { readonly start?: number };

function writtenUnion(declaration: ESTree.TSTypeAliasDeclaration, name: string, inlineExport: boolean): WrittenSet | null {
  if (declaration.typeParameters != null) return null;
  const { types, hasNullish } = flattenUnion(declaration.typeAnnotation);
  if (hasNullish || types.length < 2) return null;
  const members = literals(types);
  if (members === null) return null;
  const exactTwin = declaration.typeAnnotation.type === "TSUnionType" &&
    exactStringSet(declaration.typeAnnotation.types.map((type) => type.type === "TSLiteralType" ? stringLiteralText(type.literal) : null)) !== null;
  return { kind: "union", name, localName: declaration.id.name, members, inlineExport, exactTwin };
}

function literals(types: readonly ESTree.TSType[]): readonly string[] | null {
  return texts(types.map((type) => type.type === "TSLiteralType" ? type.literal : null));
}

type FieldOwner = { readonly name: string; readonly plain: string; readonly semantic: string; readonly usePlain: boolean; readonly blocked?: ((key: string) => boolean) | undefined };
type FieldPlace = FieldOwner & Required<Pick<WrittenSet, "key" | "start">> & { readonly isOptional: boolean; readonly allowLiteral: boolean };

// The unions of texts inside a type. A reader can't paste the path of a generic one without its arguments.
function writtenFields(declaration: ESTree.Declaration, name: string): readonly WrittenSet[] {
  if (declaration.type !== "TSInterfaceDeclaration" && declaration.type !== "TSTypeAliasDeclaration" || declaration.typeParameters !== null) return [];
  const fields = declaration.type === "TSInterfaceDeclaration"
    ? fieldsOfMembers(declaration.body.body, { name, plain: name, semantic: name, usePlain: false })
    : fieldsOfType(declaration.typeAnnotation, { name, plain: name, key: name, semantic: name, start: declaration.start, isOptional: false, allowLiteral: true, usePlain: false }).filter((f) => f.name !== name);
  return fields.map((field) => ({ ...field, ownerDeclaration: declaration }));
}

function fieldsOfMembers(members: readonly ESTree.TSSignature[], owner: FieldOwner): readonly WrittenSet[] {
  return members.flatMap((member) => {
    if (member.type !== "TSPropertySignature" || member.computed || member.typeAnnotation === null) return [];
    const key = memberKey(member);
    if (key === null || owner.blocked?.(key) === true) return [];
    const quoted = JSON.stringify(key);
    return fieldsOfType(member.typeAnnotation.typeAnnotation, {
      name: `${owner.name}[${quoted}]`, plain: memberPath(owner.plain, key, quoted), key, semantic: `${owner.semantic} ${key}`, start: member.start, isOptional: member.optional, allowLiteral: true, usePlain: owner.usePlain,
    });
  });
}

// Each field is named by a type that reads it, such as `NonNullable<Job["last"]>["state"]`, or a dot path inside unions and intersections.
function fieldsOfType(type: ESTree.TSType, place: FieldPlace): readonly WrittenSet[] {
  const { types, hasNullish } = flattenUnion(type);
  const { key, semantic, start, allowLiteral, plain } = place;
  const members = allowLiteral ? literals(types) : null;
  if (members !== null) return [{ kind: "field", name: place.usePlain ? plain : place.name, key, semantic, start, members }];
  const usePlain = place.usePlain || types.length > 1;
  const name = !usePlain && (place.isOptional || hasNullish) ? `NonNullable<${place.name}>` : place.name;
  return types.flatMap((part) => {
    if (part.type === "TSTypeOperator" && part.operator === "readonly") return fieldsOfType(part.typeAnnotation, { ...place, isOptional: place.isOptional || hasNullish, usePlain });
    if (part.type === "TSTypeLiteral") return fieldsOfMembers(part.members, { name, plain, semantic, usePlain, blocked: place.blocked });
    if (part.type === "TSArrayType" && allowLiteral) return fieldsOfType(part.elementType, { name: `${name}[number]`, plain: `${plain}[]`, key, semantic, start, isOptional: false, allowLiteral, usePlain });
    if (part.type === "TSIntersectionType") return fieldsOfIntersection(part, { name, plain, key, semantic, start, isOptional: false, allowLiteral: false, usePlain: true, blocked: place.blocked });
    return [];
  });
}

function fieldsOfIntersection(type: ESTree.TSIntersectionType, place: FieldPlace): readonly WrittenSet[] {
  const halves = flattenIntersection(type);
  return halves.flatMap((half) => {
    const others = halves.filter((other) => other !== half);
    const blocked = (k: string): boolean => place.blocked?.(k) === true || others.some((other) => conflictsKey(other, k));
    return fieldsOfType(half, { ...place, blocked });
  });
}

function conflictsKey(type: ESTree.TSType, key: string): boolean {
  return flattenUnion(type).types.some((part) => {
    if (part.type === "TSIntersectionType") return flattenIntersection(part).some((half) => conflictsKey(half, key));
    if (part.type === "TSMappedType") return true;
    if (part.type !== "TSTypeLiteral") return false;
    return part.members.some((m) => m.type === "TSIndexSignature" ||
      (m.type === "TSPropertySignature" || m.type === "TSMethodSignature") && (memberKey(m) === key || m.computed && staticString(m.key) === null));
  });
}

function flattenUnion(type: ESTree.TSType): { readonly types: readonly ESTree.TSType[]; readonly hasNullish: boolean } {
  const current = unwrapParens(type);
  if (current.type === "TSNullKeyword" || current.type === "TSUndefinedKeyword") return { types: [], hasNullish: true };
  if (current.type !== "TSUnionType") return { types: [current], hasNullish: false };
  const parts = current.types.map(flattenUnion);
  return { types: parts.flatMap((part) => part.types), hasNullish: parts.some((part) => part.hasNullish) };
}

function flattenIntersection(type: ESTree.TSType): readonly ESTree.TSType[] {
  const current = unwrapParens(type);
  return current.type === "TSIntersectionType" ? current.types.flatMap(flattenIntersection) : [current];
}

const unwrapParens = (type: ESTree.TSType): ESTree.TSType => type.type === "TSParenthesizedType" ? unwrapParens(type.typeAnnotation) : type;

function memberKey(member: ESTree.TSSignature): string | null {
  if (member.type !== "TSPropertySignature" && member.type !== "TSMethodSignature") return null;
  return !member.computed && member.key.type === "Identifier" ? member.key.name : staticString(member.key);
}

const memberPath = (owner: string, key: string, quoted: string): string => IDENTIFIER_NAME.test(key) ? `${owner}.${key}` : `${owner}[${quoted}]`;

// `[...] as const` or a plain `z.enum([...])`. With an annotation or widening `as` cast, their type can be wider than their members.
function writtenConstant(
  declarator: ESTree.VariableDeclarator,
  program: ESTree.Program,
  name: string,
  exported: boolean,
): WrittenSet | null {
  const { id, init } = declarator;
  if (init === null || id.type !== "Identifier" || id.typeAnnotation != null) return null;
  const value = unwrapSafe(init);
  if ((value.type === "TSAsExpression" || value.type === "TSTypeAssertion") && isConstAssertion(value)) {
    const inner = unwrapSafe(value.expression);
    const members = inner.type === "ArrayExpression" ? texts(inner.elements) : null;
    return members === null ? null : { kind: "list", name, localName: id.name, start: declarator.start, members, exported, declarator };
  }
  if (value.type !== "CallExpression" || value.arguments.length !== 1 || value.callee.type !== "MemberExpression" ||
    getPropertyName(value.callee) !== "enum") return null;
  const zod = zodModule(value.callee.object, program);
  const list = value.arguments[0] === undefined ? null : unwrapExpression(value.arguments[0]);
  const members = zod !== undefined && list?.type === "ArrayExpression" ? texts(list.elements) : null;
  return members === null ? null : { kind: "schema", name, localName: id.name, start: declarator.start, members, zod, exported, declarator };
}

// `oxc-parser` emits `ParenthesizedExpression` in cross-file parses; never unwrap widening `as` casts.
function unwrapSafe(node: Node): Node {
  let current = node;
  while (current.type === "ParenthesizedExpression" || current.type === "TSSatisfiesExpression") {
    current = current.expression;
  }
  return current;
}

// The Zod module that `z` is imported from: `zod` and `zod/v3` make schemas that don't mix.
function zodModule(z: Node, program: ESTree.Program): string | undefined {
  const declaration = program.body.find((statement) => statement.type === "ImportDeclaration" && isZodModule(statement.source.value) &&
    statement.specifiers.some(({ local }) => z.type === "Identifier" && local.name === z.name));
  return declaration?.type === "ImportDeclaration" ? declaration.source.value : undefined;
}

function texts(nodes: readonly (Node | null)[]): readonly string[] | null {
  const found = nodes.map((node) => node === null ? null : staticString(node)).filter((text) => text !== null);
  return found.length === nodes.length ? found : null;
}

function stringLiteralText(node: Node): string | null {
  return node.type === "Literal" && typeof node.value === "string" ? node.value : null;
}

function exactStringSet(values: readonly (string | null)[]): readonly string[] | null {
  const unique = new Set<string>();
  for (const value of values) {
    if (value === null || unique.has(value)) return null;
    unique.add(value);
  }
  return unique.size >= 2 ? [...unique] : null;
}

// Matches `prefer-shared-zod-enum`'s exact ordered domain so duplicate same-file enums are not double-reported.
function sharedEnumDomain(node: ESTree.CallExpression): readonly string[] | null {
  const [first, extra] = node.arguments;
  if (first === undefined || extra !== undefined) return null;
  const argument = unwrapExpression(first);
  if (argument.type !== "ArrayExpression" || argument.elements.length < 2) return null;
  return texts(argument.elements);
}

function moduleLevelSchemaName(node: ESTree.CallExpression, constOnly: boolean): string | null {
  let current: Node = node;
  for (let parent = parentOf(current); parent?.type === "MemberExpression" && parent.object === current; parent = parentOf(current)) {
    current = parent;
    const call = parentOf(current);
    if (call?.type === "CallExpression" && call.callee === current) current = call;
  }
  const declarator = parentOf(current);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== current || declarator.id.type !== "Identifier") return null;
  if (constOnly) return isModuleLevelConst(declarator) ? declarator.id.name : null;
  const declaration = parentOf(declarator);
  if (declaration?.type !== "VariableDeclaration") return null;
  const outer = parentOf(declaration);
  return outer?.type === "Program" || (outer?.type === "ExportNamedDeclaration" && parentOf(outer)?.type === "Program") ? declarator.id.name : null;
}

function enclosingModuleConstDeclarator(call: ESTree.CallExpression): ESTree.VariableDeclarator | null {
  for (let current: Node | null = parentOf(call); current !== null; current = parentOf(current)) {
    if (isFunction(current)) return null;
    if (current.type === "VariableDeclarator" && isModuleLevelConst(current) && current.id.type === "Identifier" && current.init !== null) {
      return current;
    }
  }
  return null;
}

function isObjectTwinOwnedByPreferZodInfer(input: {
  readonly set: ClosedSet;
  readonly enclosingConst: ESTree.VariableDeclarator | null;
  readonly zodNamespaces: ReadonlySet<string>;
  readonly getTwinContext: () => TwinContext;
}): boolean {
  const { set, enclosingConst, zodNamespaces, getTwinContext } = input;
  const owner = set.ownerDeclaration;
  if (owner === undefined || enclosingConst === null || enclosingConst.id.type !== "Identifier" || enclosingConst.init === null) return false;
  const schemaName = enclosingConst.id.name;
  const typeName = owner.id.name;
  if (normalizeSchemaName(schemaName) !== normalizeTypeName(typeName)) return false;
  const { constrainedTypeNames, reshapedSchemaNames } = getTwinContext();
  return preferZodInferOwnsDefaultTwin({
    constrained: constrainedTypeNames.has(typeName),
    declaration: owner,
    initializer: enclosingConst.init,
    reshaped: reshapedSchemaNames.has(schemaName),
    schemaName,
    typeName,
    zodNamespaces,
  });
}

function preferSharedOwnedNodes(groups: ReadonlyMap<string, readonly SharedCandidate[]>): ReadonlySet<ESTree.CallExpression> {
  const owned = new Set<ESTree.CallExpression>();
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    const canonical = group.find((candidate) => candidate.named);
    for (const candidate of group) {
      if (candidate !== canonical) owned.add(candidate.node);
    }
  }
  return owned;
}

function collectZodNamespaces(program: ESTree.Program): ReadonlySet<string> {
  const zodNamespaces = new Set<string>();
  for (const statement of program.body) {
    if (statement.type !== "ImportDeclaration" || !isZodModule(statement.source.value)) continue;
    for (const specifier of statement.specifiers) {
      if (
        specifier.type === "ImportNamespaceSpecifier" ||
        specifier.type === "ImportDefaultSpecifier" ||
        (specifier.type === "ImportSpecifier" && importSpecifierName(specifier) === "z")
      ) {
        zodNamespaces.add(specifier.local.name);
      }
    }
  }
  return zodNamespaces;
}

// Top-level schema names already paired with `type Foo = z.infer<typeof Schema>` / `z.output` / `z.input`.
function collectInferredSchemaNames(program: ESTree.Program, zodNamespaces: ReadonlySet<string>): ReadonlySet<string> {
  const names = new Set<string>();
  for (const statement of program.body) {
    const declaration = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
    if (declaration?.type !== "TSTypeAliasDeclaration") continue;
    const schemaName = inferredSchemaName(declaration.typeAnnotation, zodNamespaces);
    if (schemaName !== null) names.add(schemaName);
  }
  return names;
}

function inferredSchemaName(annotation: ESTree.TSType, zodNamespaces: ReadonlySet<string>): string | null {
  if (
    annotation.type !== "TSTypeReference" ||
    annotation.typeName.type !== "TSQualifiedName" ||
    annotation.typeName.left.type !== "Identifier" ||
    !zodNamespaces.has(annotation.typeName.left.name)
  ) return null;
  const right = annotation.typeName.right.name;
  if (right !== "infer" && right !== "output" && right !== "input") return null;
  const params = annotation.typeArguments?.params ?? [];
  const [arg] = params;
  return params.length === 1 && arg?.type === "TSTypeQuery" && arg.exprName.type === "Identifier" ? arg.exprName.name : null;
}

function collectTwinContext(source: SourceCode): TwinContext {
  const constrainedTypeNames = new Set<string>();
  const reshapedSchemaNames = new Set<string>();
  const visit = (node: Node): void => {
    if (node.type === "MemberExpression" && node.object.type === "Identifier") {
      const name = getPropertyName(node);
      if (name !== null && isPreferZodInferModuleReshaper(name)) reshapedSchemaNames.add(node.object.name);
    } else if (node.type === "TSTypeReference") {
      recordConstrainedReference(node, constrainedTypeNames);
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(source.ast);
  return {
    constrainedTypeNames,
    reshapedSchemaNames,
    preferZodInferSchemas: collectPreferZodInferSchemas(source.ast, source),
  };
}

function recordConstrainedReference(node: ESTree.TSTypeReference, constrainedTypeNames: Set<string>): void {
  const { typeName } = node;
  const referenced = typeName.type === "Identifier"
    ? typeName.name
    : typeName.type === "TSQualifiedName" && typeName.right.type === "Identifier" ? typeName.right.name : null;
  if (referenced === null || !isPreferZodInferTypeConstraintName(referenced)) return;
  for (const argument of node.typeArguments?.params ?? []) collectConstrainedNames(argument, constrainedTypeNames);
}

function collectPreferZodInferSchemas(program: ESTree.Program, source: SourceCode): readonly { readonly name: string; readonly key: string }[] {
  const schemas: { readonly name: string; readonly key: string }[] = [];
  for (const statement of program.body) {
    const declaration = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
    if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") continue;
    for (const constant of declaration.declarations) {
      if (constant.id.type !== "Identifier" || constant.id.typeAnnotation != null || constant.init?.type !== "CallExpression") continue;
      const members = preferZodInferEnumMembers(constant.init, source);
      if (members !== null) schemas.push({ name: constant.id.name, key: keyOf(members) });
    }
  }
  return schemas;
}

// Matches `prefer-zod-infer`'s `enumSchemaDomain` so same-file enum twins are not double-reported.
function preferZodInferEnumMembers(call: ESTree.CallExpression, source: SourceCode): readonly string[] | null {
  if (
    call.typeArguments != null || call.callee.type !== "MemberExpression" ||
    getPropertyName(call.callee) !== "enum" || call.callee.object.type !== "Identifier" ||
    zodFactory(call.callee, source) !== "enum"
  ) return null;
  const [first] = call.arguments;
  if (first === undefined || first.type === "SpreadElement") return null;
  const arg = constUnwrap(first);
  if (arg?.type === "ArrayExpression") {
    return exactStringSet(arg.elements.map((element) => {
      if (element === null || element.type === "SpreadElement") return null;
      const unwrapped = constUnwrap(element);
      return unwrapped === null ? null : stringLiteralText(unwrapped);
    }));
  }
  if (arg?.type === "ObjectExpression") {
    return exactStringSet(arg.properties.map((property) =>
      property.type !== "Property" || property.computed || property.kind !== "init" || property.method || property.shorthand
        ? null
        : stringLiteralText(property.value)));
  }
  return null;
}

// Unwraps only `as const`, matching `prefer-zod-infer`'s `enumLiteralExpression`.
function constUnwrap(node: Node): Node | null {
  if (node.type === "TSAsExpression") {
    const { typeAnnotation } = node;
    if (typeAnnotation.type !== "TSTypeReference" || typeAnnotation.typeName.type !== "Identifier" || typeAnnotation.typeName.name !== "const") return null;
    return constUnwrap(node.expression);
  }
  if (node.type === "TSSatisfiesExpression" || node.type === "TSTypeAssertion") return null;
  return node;
}

function isDeferredToPreferZodInfer(input: {
  readonly declarator: ESTree.VariableDeclarator | null;
  readonly holder: string;
  readonly key: string;
  readonly node: ESTree.CallExpression;
  readonly sameFileSets: readonly ClosedSet[];
  readonly source: SourceCode;
  readonly getTwinContext: () => TwinContext;
}): boolean {
  const { declarator, holder, key, node, sameFileSets, source, getTwinContext } = input;
  if (declarator === null || declarator.id.type !== "Identifier" || declarator.id.typeAnnotation != null) return false;
  const schemaKey = normalizeSchemaName(holder);
  const matchingUnions = sameFileSets.filter((set) =>
    set.kind === "union" && set.exactTwin === true && normalizeTypeName(set.name) === schemaKey);
  if (matchingUnions.length === 0 || preferZodInferEnumMembers(node, source) === null) return false;
  const { constrainedTypeNames, reshapedSchemaNames, preferZodInferSchemas } = getTwinContext();
  if (reshapedSchemaNames.has(holder)) return false;
  return matchingUnions.some((set) => {
    if (constrainedTypeNames.has(set.name)) return false;
    const matching = preferZodInferSchemas.filter((schema) =>
      schema.key === key && normalizeSchemaName(schema.name) === schemaKey && !reshapedSchemaNames.has(schema.name));
    return matching.length === 1;
  });
}

function normalizeSchemaName(name: string): string {
  return name.replace(/Schema$/iu, "").replace(/^Z(?=[A-Z])/u, "").toLowerCase();
}

function normalizeTypeName(name: string): string {
  return name.replace(/Type$/u, "").toLowerCase();
}

function topLevelConstDeclarator(call: ESTree.CallExpression): ESTree.VariableDeclarator | null {
  const parent = parentOf(call);
  return parent?.type === "VariableDeclarator" && parent.init === call && isModuleLevelConst(parent) ? parent : null;
}

function isVisibleList(set: ClosedSet, node: ESTree.CallExpression, source: SourceCode): boolean {
  const binding = findVariable(source.getScope(node), set.name);
  return binding?.defs.length === 1 && binding.defs[0]?.node === set.declarator;
}

// The literal members of `z.enum([...])`, unless a comment explains them.
function writtenMembers(call: ESTree.CallExpression, source: SourceCode): readonly string[] | null {
  const first = call.arguments[0];
  const list = first === undefined ? null : unwrapExpression(first);
  if (list?.type !== "ArrayExpression" || source.getCommentsInside(list).length > 0) return null;
  return texts(list.elements);
}

// The property or constant that holds the enum, such as `status` in `{ status: z.enum([...]).optional() }`.
function holderName(call: ESTree.CallExpression): string {
  for (let node: Node | null = call; node !== null; node = parentOf(node)) {
    if (node.type === "Property") return getPropertyName(node) ?? "";
    if (node.type === "VariableDeclarator") return node.id.type === "Identifier" ? node.id.name : "";
    if (/Function|Statement/u.test(node.type)) return "";
  }
  return "";
}

// `RfpSlotStates` holds `rfp`, `slot` and `state`; the words for the kind of declaration say nothing.
function wordsOf(name: string): ReadonlySet<string> {
  const words = name.replaceAll(/(?<=[a-z\d])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/gu, " ").toLowerCase().split(/[^a-z\d]+/u);
  return new Set(words.map((word) => word.replace(/ies$/u, "y").replace(/(?<=us|ss|x|ch|sh)es$|(?<![ius])s$/u, "")).filter((word) => !/^(?:|z|schema|enum)$/u.test(word)));
}

// `status` and `JobStatus` may be one domain; `OrderStatus` and `AccountStatus` say that they are two.
function isNamedAlike(left: ReadonlySet<string>, right: ReadonlySet<string>): boolean {
  return left.size > 0 && right.size > 0 && (left.isSubsetOf(right) || right.isSubsetOf(left));
}

// The set to recommend first: no field, then more words in common, then same file, then a nearer folder, then one that needs no new list.
function byCloseness(words: ReadonlySet<string>, filename: string): (left: ClosedSet, right: ClosedSet) => number {
  const dir = dirname(filename);
  const rank = ({ name, semantic = name, path, kind }: ClosedSet) => {
    const rel = relative(dir, dirname(path));
    return [Number(kind === "field"), -wordsOf(semantic).intersection(words).size, Number(path !== filename), rel === "" ? 0 : rel.split(sep).length, Number(kind === "union")];
  };
  return (left, right) => {
    const other = rank(right);
    return rank(left).map((value, index) => value - (other[index] ?? 0)).find((difference) => difference !== 0) ?? 0;
  };
}

function sameFileReport(
  kind: "union" | "list" | "field",
  copied: ClosedSet,
  node: ESTree.CallExpression,
): { readonly messageId: "sameFileUnion" | "sameFileList" | "sameFileListAfter" | "sameFileField"; readonly data: Readonly<Record<string, string>> } {
  const line = String(copied.line);
  switch (kind) {
    case "union":
      return { messageId: "sameFileUnion", data: { name: copied.name, line, exportPrefix: copied.inlineExport === true ? "export " : "" } };
    case "list":
      return {
        messageId: copied.start > node.start ? "sameFileListAfter" : "sameFileList",
        data: { name: copied.name, line },
      };
    case "field":
      return { messageId: "sameFileField", data: { name: copied.name, line } };
  }
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Build a `z.enum` from a closed set that the file or another module of the package already declares, instead of writing its members again.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      union:
        "This enum writes out the members of `{{name}}` ({{place}}) again: a member that is added only there is refused here. " +
        "Write the members once, `export const LIST = [...] as const; export type {{name}} = (typeof LIST)[number];`, in a module that both files can import, and use `z.enum(LIST)` here. If the sets are equal by chance, say so in a comment between the brackets.",
      list:
        "This enum writes out the members of `{{name}}` ({{place}}) again: a member that is added only there is refused here. " +
        "Use `z.enum({{name}})`; if importing that module makes a cycle or crosses from client to server, move the list to one that both can import. If the sets are equal by chance, say so in a comment between the brackets.",
      schema:
        "This enum writes out the members of `{{name}}` ({{place}}) again: a member that is added only there is refused here. " +
        "Use `{{name}}`; if importing that module makes a cycle or crosses from client to server, move the schema to one that both can import. If the sets are equal by chance, say so in a comment between the brackets.",
      field:
        "This enum writes out the members of `{{name}}` ({{place}}) again: a member that is added only there is refused here. " +
        "Write the members once, `export const LIST = [...] as const;`, in a module that both files can import, replace the written union there with `(typeof LIST)[number]`, and use `z.enum(LIST)` here. If the sets are equal by chance, say so in a comment between the brackets.",
      sameFileUnion:
        "This enum writes out the members of `{{name}}` (line {{line}}) again: a member that is added only there is refused here. " +
        "Write the members once, `const LIST = [...] as const; {{exportPrefix}}type {{name}} = (typeof LIST)[number];`, and use `z.enum(LIST)` here. If the sets are equal by chance, say so in a comment between the brackets.",
      sameFileList:
        "This enum writes out the members of `{{name}}` (line {{line}}) again: a member that is added only there is refused here. " +
        "Use `z.enum({{name}})` here. If the sets are equal by chance, say so in a comment between the brackets.",
      sameFileListAfter:
        "This enum writes out the members of `{{name}}` (line {{line}}) again: a member that is added only there is refused here. " +
        "Move `{{name}}` above this schema and use `z.enum({{name}})` here. If the sets are equal by chance, say so in a comment between the brackets.",
      sameFileField:
        "This enum writes out the members of `{{name}}` (line {{line}}) again: a member that is added only there is refused here. " +
        "Write the members once, `const LIST = [...] as const;`, replace the written union there with `(typeof LIST)[number]`, and use `z.enum(LIST)` here. If the sets are equal by chance, say so in a comment between the brackets.",
    },
  },
  createOnce(context) {
    let root: string | null = null;
    let enumCalls: { readonly node: ESTree.CallExpression; readonly members: readonly string[] }[] = [];
    let sharedCandidates = new Map<string, SharedCandidate[]>();
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        if (!/\benum\b/u.test(text) || isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, text)) return false;
        root = findPackageRoot(dirname(context.filename));
        enumCalls = [];
        sharedCandidates = new Map();
        return true;
      },
      CallExpression(node) {
        if (node.optional || zodFactory(node.callee, context.sourceCode) !== "enum") return;
        const domain = sharedEnumDomain(node);
        if (domain !== null) {
          const domainKey = JSON.stringify(domain);
          const group = sharedCandidates.get(domainKey) ?? [];
          group.push({ node, named: moduleLevelSchemaName(node, false) !== null });
          sharedCandidates.set(domainKey, group);
        }
        const members = writtenMembers(node, context.sourceCode);
        if (members === null || new Set(members).size < MIN_MEMBERS) return;
        enumCalls.push({ node, members });
      },
      "Program:exit"() {
        if (enumCalls.length === 0) return;
        const sharedOwned = preferSharedOwnedNodes(sharedCandidates);
        const currentSets = extractClosedSets(context.sourceCode.ast, context.filename, context.sourceCode.text, true);
        const zodNamespaces = collectZodNamespaces(context.sourceCode.ast);
        const inferredSchemaNames = collectInferredSchemaNames(context.sourceCode.ast, zodNamespaces);
        let twinContext: TwinContext | null = null;
        const getTwinContext = (): TwinContext => {
          twinContext ??= collectTwinContext(context.sourceCode);
          return twinContext;
        };
        for (const { node, members } of enumCalls) {
          if (sharedOwned.has(node)) continue;
          const copied = findCopiedSet({
            node,
            members,
            root,
            filename: context.filename,
            source: context.sourceCode,
            currentSets,
            zodNamespaces,
            inferredSchemaNames,
            getTwinContext,
          });
          if (copied === undefined) continue;
          if (copied.path === context.filename && copied.kind !== "schema") {
            const report = sameFileReport(copied.kind, copied, node);
            context.report({ node, messageId: report.messageId, data: report.data });
          } else {
            const place = `${relative(context.cwd, copied.path)}:${copied.line}`;
            context.report({ node, messageId: copied.kind, data: { name: copied.name, place } });
          }
        }
      },
    };
  },
});
