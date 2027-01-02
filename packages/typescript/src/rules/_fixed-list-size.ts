/** @fileoverview _fixed-list-size — whether a list stays short, by its declaration in another module or by the type of its elements. */

import type { Node as TsNode } from "tsrs/ast";
import type { TypeReference } from "tsrs/sync";

import type { Node } from "../types.js";
import { declarationNode, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { unassertedValue } from "../utils/native-const-value.js";

const NON_EXPANDING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "filter", "map", "slice", "toSorted", "toReversed", "sort", "reverse", "with",
]);
const MAX_DERIVATION_DEPTH = 4;

/** Whether another module declares this name as a constant array (or non-expanding derivation of one) with at most `limit` elements written out. */
export function isShortImportedList(node: Node, limit: number, native: NativeTypes): boolean {
  const name = native.node(node);
  return name !== undefined && resolvesToShortImportedList(name, limit, native, new Set(), 0, false);
}

/** Whether each element is one of at most `limit` literals, so that a list without repeats stays short. */
export function hasFewPossibleElements(node: Node, limit: number, native: NativeTypes): boolean {
  const { checker } = native;
  const name = native.node(node);
  const type = name && checker.getNonNullableType(checker.getTypeAtLocation(name));
  if (!type || !checker.isArrayType(type)) return false;
  const [element] = checker.getTypeArguments(type as TypeReference);
  const members = element ? unionMembers(element) : [];
  return members.length > 0 && members.length <= limit && members.every((member) => member.isStringLiteralType() || member.isNumberLiteralType());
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
  const { ast, checker, sync } = native;
  const value = unwrapNonExpanding(expr, ast);
  if (ast.isArrayLiteralExpression(value)) {
    return crossedImport && value.elements.length > 0 && value.elements.length <= limit &&
      !value.elements.some(ast.isSpreadElement);
  }
  if (!ast.isIdentifier(value) || growsIn(value.getSourceFile().text, value.getText())) return false;
  const symbol = checker.getSymbolAtLocation(value);
  if (!symbol || seen.has(symbol.id)) return false;
  seen.add(symbol.id);
  const isAlias = (symbol.flags & sync.SymbolFlags.Alias) !== 0;
  const target = isAlias ? checker.getAliasedSymbol(symbol) : symbol;
  if (target.id !== symbol.id && seen.has(target.id)) return false;
  seen.add(target.id);
  if (target.declarations.length !== 1) return false;
  const [handle] = target.declarations;
  const declaration = handle && declarationNode(native, handle);
  if (!declaration || !ast.isVariableDeclaration(declaration) || (declaration.parent.flags & ast.NodeFlags.Const) === 0 ||
    !ast.isIdentifier(declaration.name) || declaration.initializer === undefined ||
    growsIn(declaration.getSourceFile().text, declaration.name.getText())) return false;
  return resolvesToShortImportedList(declaration.initializer, limit, native, seen, depth + 1, crossedImport || isAlias);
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
