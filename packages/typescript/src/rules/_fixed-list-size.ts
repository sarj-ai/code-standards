/** @fileoverview _fixed-list-size — whether a list stays short, by its declaration in another module or by the type of its elements. */

import type { Node as TsNode, VariableDeclaration } from "tsrs/ast";
import type { TypeReference } from "tsrs/sync";

import type { Node } from "../types.js";
import { declarationNode, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { unassertedValue } from "../utils/native-const-value.js";
import { isZodModule } from "../utils/zod.js";

const NON_EXPANDING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "filter", "map", "slice", "toSorted", "toReversed", "sort", "reverse", "with",
]);
const ZOD_REEXPORT = "@hono/zod-openapi";
const ZOD_ENUM_TYPE_NAMES: ReadonlySet<string> = new Set(["ZodEnum", "ZodMiniEnum", "$ZodEnum"]);
const DECLARATION_FILE = /\.d\.[cm]?ts$/u;
const MAX_DERIVATION_DEPTH = 6;

interface ResolvedConstDeclaration {
  readonly declaration: VariableDeclaration;
  readonly isAlias: boolean;
  readonly name: string;
}

/** Whether another module declares this name as a constant array (or non-expanding derivation of one) with at most `limit` elements written out. */
export function isShortImportedList(node: Node, limit: number, native: NativeTypes): boolean {
  const name = native.node(node);
  return name !== undefined && resolvesToShortImportedList(name, limit, native, new Set(), 0, false);
}

/** Whether each element is one of at most `limit` literals, so that a list without repeats stays short. */
export function hasFewPossibleElements(node: Node, limit: number, native: NativeTypes): boolean {
  const name = native.node(node);
  return name !== undefined && hasFewLiteralElements(name, limit, native);
}

function resolvesToShortImportedList(
  expr: TsNode,
  limit: number,
  native: NativeTypes,
  seen: Set<number>,
  depth: number,
  crossedImport: boolean,
): boolean {
  if (depth > MAX_DERIVATION_DEPTH) return false;
  const { ast } = native;
  const value = unwrapNonExpanding(expr, ast);
  if (ast.isArrayLiteralExpression(value)) {
    return crossedImport && value.elements.length > 0 && value.elements.length <= limit &&
      !value.elements.some(ast.isSpreadElement);
  }
  if (ast.isPropertyAccessExpression(value) && value.questionDotToken === undefined && value.name.text === "options") {
    return resolvesToShortZodEnum(value.expression, value, limit, native, seen, depth);
  }
  if (!ast.isIdentifier(value) || growsIn(value.getSourceFile().text, value.getText())) return false;
  const resolved = resolveConstDeclaration(value, native, seen);
  if (resolved === null || resolved.declaration.initializer === undefined ||
    growsIn(resolved.declaration.getSourceFile().text, resolved.name)) return false;
  return resolvesToShortImportedList(
    resolved.declaration.initializer,
    limit,
    native,
    seen,
    depth + 1,
    crossedImport || resolved.isAlias,
  );
}

// Resolves `<schema>.options` when `<schema>` is a Zod enum of at most `limit` values, locally or across imports.
function resolvesToShortZodEnum(
  schemaExpr: TsNode,
  optionsExpr: TsNode,
  limit: number,
  native: NativeTypes,
  seen: Set<number>,
  depth: number,
): boolean {
  if (depth > MAX_DERIVATION_DEPTH) return false;
  const { ast } = native;
  const value = unassertedValue(ast, schemaExpr);
  if (ast.isCallExpression(value) && isZodEnumCall(value, native)) {
    const [first] = value.arguments;
    return first !== undefined && !ast.isSpreadElement(first) &&
      resolvesToShortImportedList(first, limit, native, seen, depth, true);
  }
  if (ast.isIdentifier(value)) {
    const resolved = resolveConstDeclaration(value, native, seen);
    if (resolved === null) return false;
    if (resolved.declaration.initializer !== undefined) {
      return resolvesToShortZodEnum(resolved.declaration.initializer, optionsExpr, limit, native, seen, depth + 1);
    }
    return isShortZodEnumType(schemaExpr, optionsExpr, limit, native);
  }
  return isShortZodEnumType(schemaExpr, optionsExpr, limit, native);
}

function isZodEnumCall(call: TsNode, native: NativeTypes): boolean {
  const { ast } = native;
  if (!ast.isCallExpression(call) || call.questionDotToken !== undefined) return false;
  const callee = unassertedValue(ast, call.expression);
  if (ast.isIdentifier(callee)) return zodImportName(callee, native) === "enum";
  if (!ast.isPropertyAccessExpression(callee) || callee.questionDotToken !== undefined || callee.name.text !== "enum") {
    return false;
  }
  const owner = unassertedValue(ast, callee.expression);
  return ast.isIdentifier(owner) && zodImportName(owner, native) === "z";
}

function zodImportName(identifier: TsNode, native: NativeTypes): string | null {
  const { ast, checker } = native;
  const symbol = checker.getSymbolAtLocation(identifier);
  if (!symbol || symbol.declarations.length !== 1) return null;
  const [handle] = symbol.declarations;
  const decl = handle && declarationNode(native, handle);
  if (!decl) return null;
  let importDecl: TsNode | undefined;
  let exportedName: string | null = null;
  if (ast.isImportClause(decl)) {
    importDecl = decl.parent;
    exportedName = "z";
  } else if (ast.isNamespaceImport(decl)) {
    importDecl = decl.parent?.parent;
    exportedName = "z";
  } else if (ast.isImportSpecifier(decl)) {
    if (decl.isTypeOnly) return null;
    importDecl = decl.parent?.parent?.parent;
    exportedName = (decl.propertyName ?? decl.name).text;
  }
  if (!importDecl || !ast.isImportDeclaration(importDecl) || !ast.isStringLiteral(importDecl.moduleSpecifier)) {
    return null;
  }
  const source = importDecl.moduleSpecifier.text;
  if (source === ZOD_REEXPORT) return exportedName === "z" ? "z" : null;
  return isZodModule(source) ? exportedName : null;
}

function isShortZodEnumType(schemaExpr: TsNode, optionsExpr: TsNode, limit: number, native: NativeTypes): boolean {
  const { checker } = native;
  const schemaType = checker.getNonNullableType(checker.getTypeAtLocation(schemaExpr));
  const symbol = schemaType.getSymbol() ?? schemaType.getAliasSymbol();
  return (
    symbol !== undefined &&
    ZOD_ENUM_TYPE_NAMES.has(symbol.name) &&
    isInstalledZodDeclaration(symbol.declarations) &&
    hasFewLiteralElements(optionsExpr, limit, native)
  );
}

function isInstalledZodDeclaration(declarations: readonly { readonly path: string }[]): boolean {
  return (
    declarations.length > 0 &&
    declarations.every(({ path }) => {
      const normalized = path.replaceAll("\\", "/");
      return (
        DECLARATION_FILE.test(normalized) &&
        (normalized.includes("/node_modules/zod/") || normalized.includes("/node_modules/@hono/zod-openapi/"))
      );
    })
  );
}

function hasFewLiteralElements(node: TsNode, limit: number, native: NativeTypes): boolean {
  const { checker } = native;
  const type = checker.getNonNullableType(checker.getTypeAtLocation(node));
  if (!checker.isArrayType(type)) return false;
  const [element] = checker.getTypeArguments(type as TypeReference);
  const members = element ? unionMembers(element) : [];
  return members.length > 0 && members.length <= limit && members.every((member) => member.isStringLiteralType() || member.isNumberLiteralType());
}

function resolveConstDeclaration(
  identifier: TsNode,
  native: NativeTypes,
  seen: Set<number>,
): ResolvedConstDeclaration | null {
  const { ast, checker, sync } = native;
  const symbol = checker.getSymbolAtLocation(identifier);
  if (!symbol || seen.has(symbol.id)) return null;
  seen.add(symbol.id);
  const isAlias = (symbol.flags & sync.SymbolFlags.Alias) !== 0;
  const target = isAlias ? checker.getAliasedSymbol(symbol) : symbol;
  if (target.id !== symbol.id && seen.has(target.id)) return null;
  seen.add(target.id);
  if (target.declarations.length !== 1) return null;
  const [handle] = target.declarations;
  const declaration = handle && declarationNode(native, handle);
  if (!declaration || !ast.isVariableDeclaration(declaration) || (declaration.parent.flags & ast.NodeFlags.Const) === 0 ||
    !ast.isIdentifier(declaration.name)) return null;
  return { declaration, isAlias, name: declaration.name.getText() };
}

// Unwraps erased wrappers and non-expanding array method chains (such as `PRIORITIES.map(...)`).
function unwrapNonExpanding(node: TsNode, ast: NativeTypes["ast"]): TsNode {
  let current = unassertedValue(ast, node);
  for (let steps = 0; steps < MAX_DERIVATION_DEPTH; steps += 1) {
    if (!ast.isCallExpression(current) || current.questionDotToken !== undefined) break;
    const callee = unassertedValue(ast, current.expression);
    if (!ast.isPropertyAccessExpression(callee) || callee.questionDotToken !== undefined ||
      !NON_EXPANDING_ARRAY_METHODS.has(callee.name.text)) break;
    current = unassertedValue(ast, callee.expression);
  }
  return current;
}

function growsIn(text: string, name: string): boolean {
  return [...text.matchAll(/([\w$]+)\s*\.\s*(?:push|splice|unshift)\b/gu)].some(([, list]) => list === name);
}
