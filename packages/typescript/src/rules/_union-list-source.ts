/**
 * @fileoverview _union-list-source — what type information says about a list of all members of a union: whether the
 * union's module can hold the list, or has it already.
 */

import { isBuiltin } from "node:module";

import type { IndexedAccessTypeNode, PropertySignatureDeclaration, SourceFile, StringLiteral, TypeAliasDeclaration, TypeNode, VariableDeclaration } from "tsrs/ast";
import type { Symbol as TsSymbol } from "tsrs/sync";

import { declarationNode, type NativeAst, type NativeTypes, type TsNode, unionMembers } from "../utils/checked-native-source.js";
import { isGeneratedFile } from "../utils/paths.js";

const TEXT = /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/gu;
const ZOD_OUTPUT = /^(?:\w+\.)?(?:infer|output|TypeOf)$/u;

export interface Advice {
  readonly messageId: "derive" | "field" | "share" | "reuse";
  readonly union: string;
  /** The list or the options that hold the members already. */
  readonly source?: string;
}

export interface Union {
  /** `View`, or `Claim["benefit"]` for a field. */
  readonly name: string;
  readonly type: TypeNode;
  readonly declaration: PropertySignatureDeclaration | TypeAliasDeclaration;
}

interface TypedList {
  readonly entries: ReadonlySet<string | null>;
  /** Comments may say why the list is written again. */
  readonly hasComment: boolean;
}

/** How to replace a list of a union of another module, of a field, or of one that is derived, when it holds all members. */
export function typedAdvice({ entries, hasComment }: TypedList, union: Union | undefined, native: NativeTypes, cwd: string): Advice | null {
  const { ast, checker } = native;
  if (!union) return null;
  const { name, declaration } = union;
  const type = unwrapTsType(union.type, ast);
  const file = declaration.getSourceFile();
  const owner = ast.findAncestor(declaration, (node) => ast.isTypeAliasDeclaration(node) || ast.isInterfaceDeclaration(node));
  if (owner?.parent !== file || owner.typeParameters || !canShare(file, native, cwd)) return null;
  const members = unionMembers(checker.getTypeAtLocation(type)).map((member) => member.isStringLiteralType() ? member.value : null);
  if (!isSame(entries, new Set(members))) return null;
  const isWritten = ast.isUnionTypeNode(type);
  const origin = originOf(type, native);
  if (isWritten ? !isLiteralUnion(type, ast) : !origin) return null;
  const sources = [...origin ? [origin] : [], ...file === native.source ? [] : listsIn(file, type, native)]
    .map((source) => ({ ...source, texts: writtenTexts(source.declaration.initializer, native) }))
    .filter(({ texts }) => texts.length === entries.size && isSame(entries, new Set(texts)));
  if (isWritten && sources.length === 0) {
    const messageId = declaration !== owner ? "field" : file === native.source ? "derive" : "share";
    return hasMemberComment(file.text, declaration.name.end, declaration.end) ? null : { messageId, union: name };
  }
  // In another order, the list may be a ranking, which no source can replace.
  const same = sources.find(({ texts }) => texts.join("\n") === [...entries].join("\n"));
  return !same || hasComment || !canShare(same.declaration.getSourceFile(), native, cwd) ? null : { messageId: "reuse", union: name, source: same.name };
}

interface Source {
  readonly name: string;
  readonly declaration: VariableDeclaration;
}

function originOf(type: TypeNode, native: NativeTypes): Source | null {
  const { ast, checker } = native;
  const isZod = ast.isTypeReferenceNode(type) && ZOD_OUTPUT.test(type.typeName.getText());
  let query = isZod ? type.typeArguments?.[0] : undefined;
  if (ast.isIndexedAccessTypeNode(type) && unwrapTsType(type.indexType, ast).kind === ast.SyntaxKind.NumberKeyword) query = type.objectType;
  while (query && ast.isParenthesizedTypeNode(query)) query = query.type;
  if (!query || !ast.isTypeQueryNode(query) || !ast.isIdentifier(query.exprName)) return null;
  const name = query.exprName;
  const declaration = declarationsOf(name, native).find(ast.isVariableDeclaration);
  if (!declaration || isZod && !checker.getTypeAtLocation(name).getProperty("options")) return null;
  const sourceName = ast.isIdentifier(declaration.name) ? declaration.name.text : name.text;
  return { name: isZod ? `${sourceName}.options` : sourceName, declaration };
}

function listsIn(file: SourceFile, target: TypeNode, native: NativeTypes): readonly Source[] {
  const { ast } = native;
  return file.statements
    .flatMap((statement) => ast.isVariableStatement(statement) && (statement.declarationList.flags & ast.NodeFlags.Const) !== 0
      ? [...statement.declarationList.declarations] : [])
    .flatMap((declaration) => {
      if (!ast.isIdentifier(declaration.name)) return [];
      const element = listElementOf(declaration, native);
      return element && unionOf(element, native)?.type === target ? [{ name: declaration.name.text, declaration }] : [];
    });
}

function listElementOf(declaration: VariableDeclaration, native: NativeTypes): TypeNode | null {
  const { ast } = native;
  if (!declaration.initializer) return null;
  const init = unwrapTsExpr(declaration.initializer, ast);
  if (!hasArrayInitializer(init, native)) return null;
  if (declaration.type) {
    if (!isTsReadonlyType(declaration.type, native)) return null;
    const element = tsElementOf(declaration.type, native);
    return element && isFieldOrName(element, ast) ? element : null;
  }
  const frozen = frozenArgument(init, native);
  const candidate = frozen ? unwrapTsExpr(frozen, ast) : init;
  if (!ast.isSatisfiesExpression(candidate)) return null;
  const isReadonly = frozen !== null || isTsReadonlyType(candidate.type, native) &&
    (isTsConstAssertion(candidate.expression, ast) || frozenArgument(candidate.expression, native) !== null);
  if (!isReadonly) return null;
  const element = tsElementOf(candidate.type, native);
  return element && isFieldOrName(element, ast) ? element : null;
}

function unwrapTsExpr(node: TsNode, ast: NativeAst): TsNode {
  let current = node;
  while (ast.isParenthesizedExpression(current)) current = current.expression;
  return current;
}

function frozenArgument(node: TsNode, native: NativeTypes): TsNode | null {
  const { ast } = native;
  const current = unwrapTsExpr(node, ast);
  return ast.isCallExpression(current) && ast.isPropertyAccessExpression(current.expression) &&
    isGlobalType(current.expression.expression, "Object", native) &&
    current.expression.name.text === "freeze" && current.arguments[0] !== undefined
    ? current.arguments[0] : null;
}

function isTsConstAssertion(node: TsNode, ast: NativeAst): boolean {
  const current = unwrapTsExpr(node, ast);
  return (ast.isAsExpression(current) || ast.isTypeAssertion(current)) && ast.isConstTypeReference(current.type);
}

function hasArrayInitializer(node: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  let current: TsNode | undefined = node;
  while (current) {
    if (ast.isAsExpression(current) || ast.isSatisfiesExpression(current) ||
      ast.isParenthesizedExpression(current) || ast.isTypeAssertion(current)) {
      current = current.expression;
      continue;
    }
    const frozen = frozenArgument(current, native);
    if (frozen) {
      current = frozen;
      continue;
    }
    return ast.isArrayLiteralExpression(current);
  }
  return false;
}

function isGlobalType(name: TsNode, expected: string, native: NativeTypes): boolean {
  const { ast, program } = native;
  return ast.isIdentifier(name) && name.text === expected &&
    declarationsOf(name, native).some((decl) => program.isSourceFileDefaultLibrary(decl.getSourceFile()));
}

function isTsReadonlyType(type: TypeNode, native: NativeTypes): boolean {
  const { ast } = native;
  const node = unwrapTsType(type, ast);
  if (ast.isTypeOperatorNode(node)) return node.operator === ast.SyntaxKind.ReadonlyKeyword;
  return ast.isTypeReferenceNode(node) &&
    (isGlobalType(node.typeName, "Readonly", native) || isGlobalType(node.typeName, "ReadonlyArray", native));
}

function tsElementOf(type: TypeNode, native: NativeTypes): TypeNode | null {
  const { ast } = native;
  const node = unwrapTsType(type, ast);
  if (ast.isArrayTypeNode(node)) return unwrapTsType(node.elementType, ast);
  if (ast.isTypeOperatorNode(node)) return node.operator === ast.SyntaxKind.ReadonlyKeyword ? tsElementOf(node.type, native) : null;
  const argument = ast.isTypeReferenceNode(node) ? node.typeArguments?.[0] : undefined;
  if (!ast.isTypeReferenceNode(node) || !argument) return null;
  if (isGlobalType(node.typeName, "Readonly", native)) return tsElementOf(argument, native);
  return isGlobalType(node.typeName, "Array", native) || isGlobalType(node.typeName, "ReadonlyArray", native)
    ? unwrapTsType(argument, ast) : null;
}

function unwrapTsType(type: TypeNode, ast: NativeAst): TypeNode {
  let current = type;
  while (ast.isParenthesizedTypeNode(current)) current = current.type;
  return current;
}

function isLiteralUnion(type: TypeNode, ast: NativeAst): boolean {
  const node = unwrapTsType(type, ast);
  if (ast.isUnionTypeNode(node)) return node.types.every((member) => isLiteralUnion(member, ast));
  return ast.isLiteralTypeNode(node) && ast.isStringLiteral(node.literal);
}

function isFieldOrName(type: TypeNode, ast: NativeAst): boolean {
  const node = unwrapTsType(type, ast);
  if (ast.isTypeReferenceNode(node)) return ast.isIdentifier(node.typeName) && !node.typeArguments;
  if (!ast.isIndexedAccessTypeNode(node)) return false;
  const index = unwrapTsType(node.indexType, ast);
  return ast.isLiteralTypeNode(index) && ast.isStringLiteral(index.literal) && isFieldOrName(node.objectType, ast);
}

function writtenTexts(value: TsNode | undefined, native: NativeTypes, hops = 1): readonly string[] {
  const { ast } = native;
  let node = value;
  while (node && (ast.isAsExpression(node) || ast.isSatisfiesExpression(node) || ast.isParenthesizedExpression(node) || ast.isTypeAssertion(node))) node = node.expression;
  if (!node) return [];
  if (ast.isArrayLiteralExpression(node)) return node.elements.map((element) => ast.isStringLiteral(element) ? element.text : "");
  if (ast.isCallExpression(node)) return writtenTexts(node.arguments[0], native, hops);
  if (hops === 0 || !ast.isIdentifier(node)) return [];
  return writtenTexts(declarationsOf(node, native).find(ast.isVariableDeclaration)?.initializer, native, hops - 1);
}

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

/** The alias or the field that writes or derives a union, behind imports, `type Tab = View` and `benefit: Benefit`. */
export function unionOf(node: TsNode, native: NativeTypes, seen: ReadonlySet<TsNode> = new Set()): Union | undefined {
  const { ast, checker } = native;
  let name = node;
  while (ast.isParenthesizedTypeNode(name)) name = name.type;
  const declaration = ast.isIndexedAccessTypeNode(name) ? fieldOf(name, native)
    : ast.isTypeReferenceNode(name) ? declarationsOf(name.typeName, native).find(ast.isTypeAliasDeclaration) : undefined;
  const raw = declaration?.type;
  if (!raw || seen.has(declaration)) return undefined;
  const type = unwrapTsType(raw, ast);
  if (isFieldOrName(type, ast) && checker.getTypeAtLocation(type).isUnionType()) {
    return unionOf(type, native, new Set([...seen, declaration]));
  }
  const canonical = ast.isTypeAliasDeclaration(declaration) ? declaration.name.text : fieldPathOf(declaration, native);
  return canonical === null ? undefined : { name: canonical, type, declaration };
}

function fieldOf(access: IndexedAccessTypeNode, native: NativeTypes): PropertySignatureDeclaration | undefined {
  const { ast, checker } = native;
  const index = unwrapTsType(access.indexType, ast);
  if (!ast.isLiteralTypeNode(index) || !ast.isStringLiteral(index.literal)) return undefined;
  const [field, second] = nodesOf(checker.getTypeAtLocation(access.objectType).getProperty(index.literal.text), native);
  // The type differs when the field is optional, or when a mapped type changes it.
  return field && !second && ast.isPropertySignatureDeclaration(field) && !field.postfixToken && field.type &&
    checker.getTypeAtLocation(field.type) === checker.getTypeAtLocation(access) ? field : undefined;
}

function fieldPathOf(declaration: PropertySignatureDeclaration, native: NativeTypes): string | null {
  const { ast } = native;
  const keys: string[] = [];
  let current: TsNode | undefined = declaration;
  while (current) {
    if (ast.isInterfaceDeclaration(current) || ast.isTypeAliasDeclaration(current)) {
      return `${current.name.text}${keys.reverse().map((key) => `[${JSON.stringify(key)}]`).join("")}`;
    }
    if (ast.isPropertySignatureDeclaration(current)) {
      if (current.postfixToken) return null;
      const key = propertyKeyOf(current.name, ast);
      if (key === null) return null;
      keys.push(key);
    } else if (!isTransparentFieldParent(current, native)) {
      return null;
    }
    current = current.parent;
  }
  return null;
}

function isTransparentFieldParent(node: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  if (ast.isTypeLiteralNode(node) || ast.isParenthesizedTypeNode(node) || ast.isIntersectionTypeNode(node)) return true;
  return ast.isTypeReferenceNode(node) && isGlobalType(node.typeName, "Readonly", native);
}

function propertyKeyOf(name: TsNode, ast: NativeAst): string | null {
  return ast.isIdentifier(name) || ast.isStringLiteral(name) || ast.isNoSubstitutionTemplateLiteral(name) ? name.text : null;
}

function declarationsOf(name: TsNode, native: NativeTypes): readonly TsNode[] {
  const { checker, sync } = native;
  const symbol = checker.getSymbolAtLocation(name);
  return nodesOf(symbol && (symbol.flags & sync.SymbolFlags.Alias) !== 0 ? checker.getAliasedSymbol(symbol) : symbol, native);
}

function nodesOf(symbol: TsSymbol | undefined, native: NativeTypes): readonly TsNode[] {
  return symbol?.declarations.map((handle) => declarationNode(native, handle)).filter((node) => node !== undefined) ?? [];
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
