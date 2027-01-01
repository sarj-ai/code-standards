/**
 * @fileoverview no-copied-zod-enum-members — a `z.enum` that writes out a closed set of another module.
 *
 * The union, list or schema and the copied enum drift apart without a compile error, and then parsing refuses a value
 * that the rest of the program accepts. The text of the package's files gives the exported declarations that may hold
 * the same members, and only those files are parsed.
 */

import { dirname, relative, sep } from "node:path";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import { isZodModule } from "../utils/zod.js";
import { declarationIndex, lineOf } from "./_declaration-index.js";
import { findPackageRoot, parseModuleSource } from "./_shadcn-project.js";
import { zodFactory } from "./_zod-schema.js";

const NAME = "no-copied-zod-enum-members";
/** Two members are mostly pairs such as `"ar" | "en"`, which nobody extends. */
const MIN_MEMBERS = 3;
/** Equal sets of this size are nearly always one domain, whatever they are called. */
const MIN_UNNAMED_MEMBERS = 4;
const DECLARATION = /^[ \t]*export\s+(?:declare\s+)?(?:type|const)\s[^=\n]*=((?:[\s|,[]|\w+\.enum\(|"[^"\\\n]*"|'[^'\\\n]*')*)/gmu;
/** Unions anywhere in a file that may belong to a field; parsing tells which ones do. */
const UNION = /(?:"[^"\\\n]*"|'[^'\\\n]*')(?:\s*\|\s*(?:"[^"\\\n]*"|'[^'\\\n]*'|null\b|undefined\b))+/gu;
const IDENTIFIER = /^[A-Za-z_$][\w$]*$/u;

type Files = ReadonlyMap<string, string>;

interface ClosedSet {
  readonly kind: "union" | "list" | "schema" | "field";
  /** For a field, the type that reads it, such as `Job["status"]`. */
  readonly name: string;
  /** The key of a field. */
  readonly key?: string;
  /** Owner and property names of a field, without type wrappers. */
  readonly semantic?: string;
  readonly path: string;
  readonly line: number;
  readonly members: readonly string[];
  /** The module that a schema's `z` comes from. */
  readonly zod?: string | undefined;
}

const candidates = new Map<string, ReadonlyMap<string, Files>>();
const closedSets = new Map<string, readonly ClosedSet[]>();

function keyOf(members: readonly string[]): string {
  return JSON.stringify([...new Set(members)].sort());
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
    const unions = /^[ \t]*export\s+(?:declare\s+)?(?:interface|type)\s/mu.test(text) ? Array.from(text.matchAll(UNION), ([union]) => union) : [];
    for (const written of [...Array.from(text.matchAll(DECLARATION), ([, list = ""]) => list), ...unions]) {
      const members = Array.from(written.matchAll(/"[^"]*"|'[^']*'/gu), ([member]) => member.slice(1, -1));
      if (new Set(members).size < MIN_MEMBERS) continue;
      const key = keyOf(members);
      const files = found.get(key);
      if (files === undefined) found.set(key, new Map([[path, text]]));
      else files.set(path, text);
    }
  }
  candidates.set(root, found);
  return found;
}

function closedSetsIn(path: string, text: string): readonly ClosedSet[] {
  const cached = closedSets.get(path);
  if (cached !== undefined) return cached;
  const program = parseModuleSource({ path, source: text, options: { lang: path.endsWith("x") ? "tsx" : "ts" } });
  const sets = (program?.body ?? []).flatMap((statement) => {
    const declaration = statement.type === "ExportNamedDeclaration" ? statement.declaration : null;
    const constants = declaration?.type === "VariableDeclaration" ? declaration.declarations : [];
    const found = constants.map((constant) => writtenConstant(constant, text, program));
    if (declaration?.type === "TSTypeAliasDeclaration") found.push(writtenUnion(declaration));
    if (declaration !== null) found.push(...writtenFields(declaration));
    return found.filter((set) => set !== null).map(({ start = statement.start, ...set }) => ({ ...set, path, line: lineOf(text, start) }));
  });
  closedSets.set(path, sets);
  return sets;
}

type WrittenSet = Omit<ClosedSet, "path" | "line"> & { readonly start?: number };

function writtenUnion({ id, typeAnnotation }: ESTree.TSTypeAliasDeclaration): WrittenSet | null {
  const members = typeAnnotation.type === "TSUnionType" ? literals(typeAnnotation.types) : null;
  return members === null ? null : { kind: "union", name: id.name, members };
}

function literals(types: readonly ESTree.TSType[]): readonly string[] | null {
  return texts(types.map((type) => type.type === "TSLiteralType" ? type.literal : null));
}

type FieldOwner = { readonly name: string; readonly plain: string; readonly semantic: string; readonly usePlain: boolean; readonly blocked?: ((key: string) => boolean) | undefined };
type FieldPlace = FieldOwner & Required<Pick<WrittenSet, "key" | "start">> & { readonly isOptional: boolean; readonly allowLiteral: boolean };

// The unions of texts inside an exported type. A reader can't paste the path of a generic one without its arguments.
function writtenFields(declaration: ESTree.Declaration): readonly WrittenSet[] {
  if (declaration.type !== "TSInterfaceDeclaration" && declaration.type !== "TSTypeAliasDeclaration" || declaration.typeParameters !== null) return [];
  const { name } = declaration.id;
  return declaration.type === "TSInterfaceDeclaration" ? fieldsOfMembers(declaration.body.body, { name, plain: name, semantic: name, usePlain: false })
    : fieldsOfType(declaration.typeAnnotation, { name, plain: name, key: name, semantic: name, start: declaration.start, isOptional: false, allowLiteral: true, usePlain: false }).filter((f) => f.name !== name);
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

const memberPath = (owner: string, key: string, quoted: string): string => IDENTIFIER.test(key) ? `${owner}.${key}` : `${owner}[${quoted}]`;

// `[...] as const` or a plain `z.enum([...])`. With an annotation, their type can be wider than their members.
function writtenConstant({ id, init }: ESTree.VariableDeclarator, text: string, program: ESTree.Program | null): WrittenSet | null {
  if (init === null || id.type !== "Identifier" || id.typeAnnotation != null) return null;
  const value = unwrapExpression(init);
  if (value.type === "ArrayExpression") {
    const members = /^\s*as\s+const\b/u.test(text.slice(value.end, value.end + 200)) ? texts(value.elements) : null;
    return members === null ? null : { kind: "list", name: id.name, members };
  }
  if (value.type !== "CallExpression" || value.arguments.length !== 1 || value.callee.type !== "MemberExpression" ||
    getPropertyName(value.callee) !== "enum") return null;
  const zod = zodModule(value.callee.object, program);
  const list = value.arguments[0] === undefined ? null : unwrapExpression(value.arguments[0]);
  const members = zod !== undefined && list?.type === "ArrayExpression" ? texts(list.elements) : null;
  return members === null ? null : { kind: "schema", name: id.name, members, zod };
}

// The Zod module that `z` is imported from: `zod` and `zod/v3` make schemas that don't mix.
function zodModule(z: Node, program: ESTree.Program | null): string | undefined {
  const declaration = program?.body.find((statement) => statement.type === "ImportDeclaration" && isZodModule(statement.source.value) &&
    statement.specifiers.some(({ local }) => z.type === "Identifier" && local.name === z.name));
  return declaration?.type === "ImportDeclaration" ? declaration.source.value : undefined;
}

function texts(nodes: readonly (Node | null)[]): readonly string[] | null {
  const found = nodes.map((node) => node === null ? null : staticString(node)).filter((text) => text !== null);
  return found.length === nodes.length ? found : null;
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

// The set to recommend first: no field, then more words in common, then a nearer folder, then one that needs no new list.
function byCloseness(words: ReadonlySet<string>, filename: string): (left: ClosedSet, right: ClosedSet) => number {
  const dir = dirname(filename);
  const rank = ({ name, semantic = name, path, kind }: ClosedSet) => {
    const rel = relative(dir, dirname(path));
    return [Number(kind === "field"), -wordsOf(semantic).intersection(words).size, rel === "" ? 0 : rel.split(sep).length, Number(kind === "union")];
  };
  return (left, right) => {
    const other = rank(right);
    return rank(left).map((value, index) => value - (other[index] ?? 0)).find((difference) => difference !== 0) ?? 0;
  };
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Build a `z.enum` from the closed set that another module of the package already exports, instead of writing its members again.", url: docsUrl(NAME) },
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
    },
  },
  createOnce(context) {
    let root: string | null = null;
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        if (!/\benum\b/u.test(text) || isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, text)) return false;
        root = findPackageRoot(dirname(context.filename));
        return root !== null;
      },
      CallExpression(node) {
        if (root === null || node.optional || zodFactory(node.callee, context.sourceCode) !== "enum") return;
        const members = writtenMembers(node, context.sourceCode);
        if (members === null) return;
        const distinct = new Set(members).size;
        if (distinct < MIN_MEMBERS) return;
        const key = keyOf(members);
        const holder = holderName(node);
        const words = wordsOf(holder);
        const zod = node.callee.type === "MemberExpression" ? zodModule(node.callee.object, context.sourceCode.ast) : undefined;
        const all = [...candidatesIn(root).get(key) ?? []].flatMap(([path, text]) => closedSetsIn(path, text)).filter((set) => keyOf(set.members) === key);
        const isExported = all.some(({ path, name, kind }) => path === context.filename && name === holder && kind === "schema");
        const copied = all
          .filter(({ path, name, key: field = name }) => path !== context.filename && (distinct >= MIN_UNNAMED_MEMBERS || isNamedAlike(words, wordsOf(field))))
          // Of two exported schemas, one may stay. `no-duplicate-type-declaration` reports equal ones of one name.
          .filter((set) => set.kind !== "schema" || set.zod === zod && node.arguments.length === 1 && !(isExported && context.filename < set.path) &&
            !(set.name === holder && set.members.join("\n") === members.join("\n")))
          .sort(byCloseness(words, context.filename))[0];
        if (copied === undefined) return;
        const place = `${relative(context.cwd, copied.path)}:${copied.line}`;
        context.report({ node, messageId: copied.kind, data: { name: copied.name, place } });
      },
    };
  },
});
