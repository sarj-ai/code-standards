/**
 * @fileoverview _union-list-source — what type information says about a list of all members of a union: whether the
 * union's module can hold the list, or has it already.
 */

import { isBuiltin } from "node:module";

import type { SourceFile, StringLiteral, TypeAliasDeclaration, VariableDeclaration } from "tsrs/ast";

import { declarationNode, type NativeTypes, type TsNode, unionMembers } from "../utils/checked-native-source.js";
import { isGeneratedFile } from "../utils/paths.js";

const TEXT = /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/gu;
const ZOD_OUTPUT = /^(?:\w+\.)?(?:infer|output|TypeOf)$/u;

export interface Advice {
  readonly messageId: "derive" | "share" | "reuse";
  readonly union: string;
  /** The list or the options that hold the members already. */
  readonly source?: string;
}

interface TypedList {
  readonly entries: ReadonlySet<string | null>;
  /** Comments may say why the list is written again. */
  readonly hasComment: boolean;
}

/** How to replace a list of a union of another module, or of one that is already derived, when it holds all members. */
export function typedAdvice({ entries, hasComment }: TypedList, alias: TypeAliasDeclaration | undefined, native: NativeTypes, cwd: string): Advice | null {
  const { ast, checker } = native;
  const file = alias?.getSourceFile();
  if (!file || alias?.parent !== file || alias.typeParameters || !canShare(file, native, cwd)) return null;
  const members = unionMembers(checker.getTypeAtLocation(alias.type)).map((type) => type.isStringLiteralType() ? type.value : null);
  if (!isSame(entries, new Set(members))) return null;
  const isWritten = ast.isUnionTypeNode(alias.type);
  const origin = originOf(alias, native);
  if (isWritten ? !alias.type.types.every((type) => ast.isLiteralTypeNode(type) && ast.isStringLiteral(type.literal)) : !origin) return null;
  const sources = [...origin ? [origin] : [], ...file === native.source ? [] : listsIn(file, alias, native)]
    .map((source) => ({ ...source, texts: writtenTexts(source.declaration.initializer, native) })).filter(({ texts }) => isSame(entries, new Set(texts)));
  const union = alias.name.text;
  if (isWritten && sources.length === 0) {
    return hasMemberComment(file.text, alias.name.end, alias.end) ? null : { messageId: file === native.source ? "derive" : "share", union };
  }
  // In another order, the list may be a ranking, which no source can replace.
  const same = sources.find(({ texts }) => texts.join("\n") === [...entries].join("\n"));
  return !same || hasComment || !canShare(same.declaration.getSourceFile(), native, cwd) ? null : { messageId: "reuse", union, source: same.name };
}

interface Source {
  readonly name: string;
  readonly declaration: VariableDeclaration;
}

/** `LIST` in `(typeof LIST)[number]`, and `Schema.options` in `z.infer<typeof Schema>`. */
function originOf({ type }: TypeAliasDeclaration, native: NativeTypes): Source | null {
  const { ast, checker } = native;
  const isZod = ast.isTypeReferenceNode(type) && ZOD_OUTPUT.test(type.typeName.getText());
  let query = isZod ? type.typeArguments?.[0] : undefined;
  if (ast.isIndexedAccessTypeNode(type) && type.indexType.kind === ast.SyntaxKind.NumberKeyword) query = type.objectType;
  while (query && ast.isParenthesizedTypeNode(query)) query = query.type;
  if (!query || !ast.isTypeQueryNode(query) || !ast.isIdentifier(query.exprName)) return null;
  const name = query.exprName;
  const declaration = declarationsOf(name, native).find(ast.isVariableDeclaration);
  if (!declaration || isZod && !checker.getTypeAtLocation(name).getProperty("options")) return null;
  return { name: isZod ? `${name.text}.options` : name.text, declaration };
}

/** The constant arrays of a module whose type or `satisfies` names the union. Equal texts alone can be a coincidence. */
function listsIn(file: SourceFile, { name }: TypeAliasDeclaration, { ast }: NativeTypes): readonly Source[] {
  return file.statements.flatMap((statement) => ast.isVariableStatement(statement) && (statement.declarationList.flags & ast.NodeFlags.Const) !== 0 ? [...statement.declarationList.declarations] : [])
    .filter((declaration) => {
      const text = file.text.slice(declaration.name.end, declaration.end).replace(TEXT, "");
      return /=\s*\[/u.test(text) && /\breadonly\b|\bas const\b/iu.test(text) && text.split(/[^\w$]+/u).includes(name.text);
    })
    .map((declaration) => ({ name: declaration.name.getText(file), declaration }));
}

/** The texts of a list, of `z.enum([...])` or of a constant that is one of these, in the order of the source. */
function writtenTexts(value: TsNode | undefined, native: NativeTypes, hops = 1): readonly string[] {
  const { ast } = native;
  let node = value;
  while (node && (ast.isAsExpression(node) || ast.isSatisfiesExpression(node) || ast.isParenthesizedExpression(node))) node = node.expression;
  if (!node) return [];
  if (ast.isArrayLiteralExpression(node)) return node.elements.map((element) => ast.isStringLiteral(element) ? element.text : "");
  if (ast.isCallExpression(node)) return writtenTexts(node.arguments[0], native, hops);
  if (hops === 0 || !ast.isIdentifier(node)) return [];
  return writtenTexts(declarationsOf(node, native).find(ast.isVariableDeclaration)?.initializer, native, hops - 1);
}

/** Whether the list's file can import a constant from this file. */
function canShare(file: SourceFile, native: NativeTypes, cwd: string): boolean {
  const { ast } = native;
  if (file === native.source) return true;
  const has = ({ statements }: SourceFile, directive: string) =>
    statements.some((statement) => ast.isExpressionStatement(statement) && ast.isStringLiteral(statement.expression) && statement.expression.text === directive);
  const isBrowser = has(native.source, "use client");
  if (/[\\/]node_modules[\\/]/u.test(file.fileName) || isGeneratedFile({ filename: file.fileName, cwd }, file.text) ||
    has(file, "use server") || !isBrowser && has(file, "use client")) return false;
  return !file.statements.some((statement) => {
    const specifier = runtimeImport(statement, native);
    return specifier && (/^(?:client|server)-only$/u.test(specifier.text) || isBrowser && isBuiltin(specifier.text) ||
      declarationsOf(specifier, native).includes(native.source));
  });
}

/** The module that a statement loads at run time. */
function runtimeImport(statement: TsNode, { ast }: NativeTypes): StringLiteral | null {
  if (!ast.isImportDeclaration(statement) && !ast.isExportDeclaration(statement)) return null;
  const { moduleSpecifier } = statement;
  if (!moduleSpecifier || !ast.isStringLiteral(moduleSpecifier)) return null;
  if (ast.isExportDeclaration(statement)) return statement.isTypeOnly ? null : moduleSpecifier;
  const { name, namedBindings, phaseModifier } = statement.importClause ?? {};
  const isType = phaseModifier === ast.SyntaxKind.TypeKeyword ||
    !name && namedBindings && ast.isNamedImports(namedBindings) && namedBindings.elements.every((element) => element.isTypeOnly);
  return isType ? null : moduleSpecifier;
}

/** The alias that writes or derives a union, behind imports and `type Tab = View`. */
export function unionAlias(name: TsNode, native: NativeTypes): TypeAliasDeclaration | undefined {
  const { ast, checker } = native;
  const alias = declarationsOf(name, native).find(ast.isTypeAliasDeclaration);
  const type = alias?.type;
  const isSecondName = type && ast.isTypeReferenceNode(type) && ast.isIdentifier(type.typeName) && !type.typeArguments && checker.getTypeAtLocation(type).isUnionType();
  return isSecondName ? unionAlias(type.typeName, native) : alias;
}

/** The declarations a name leads to through imports and re-exports. */
function declarationsOf(name: TsNode, native: NativeTypes): readonly TsNode[] {
  const { checker, sync } = native;
  const symbol = checker.getSymbolAtLocation(name);
  const origin = symbol && (symbol.flags & sync.SymbolFlags.Alias) !== 0 ? checker.getAliasedSymbol(symbol) : symbol;
  return origin?.declarations.map((handle) => declarationNode(native, handle)).filter((node) => node !== undefined) ?? [];
}

/** Whether a member of the union at this range has a comment, which has no place left when the union is derived. */
export function hasMemberComment(text: string, start: number, end: number): boolean {
  const union = text.slice(start, end);
  const tail = union.includes("\n") ? /^.*/u.exec(text.slice(end))?.[0] : "";
  return /\/[/*]/u.test(`${union}${tail}`.replace(TEXT, ""));
}

export function isSame(left: ReadonlySet<unknown>, right: ReadonlySet<unknown>): boolean {
  return left.size === right.size && left.isSubsetOf(right);
}
