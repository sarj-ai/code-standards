/** @fileoverview _fixed-list-size — whether a list stays short, by its declaration in another module or by the type of its elements. */

import type { TypeReference } from "tsrs/sync";

import type { Node } from "../types.js";
import { declarationNode, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";

/** Whether another module declares this name as a constant array with at most `limit` elements written out. */
export function isShortImportedList(node: Node, limit: number, native: NativeTypes): boolean {
  const { ast, checker, sync, source } = native;
  const name = native.node(node);
  const symbol = name && checker.getSymbolAtLocation(name);
  if (!symbol || (symbol.flags & sync.SymbolFlags.Alias) === 0) return false;
  const [handle] = checker.getAliasedSymbol(symbol).declarations;
  const declaration = handle && declarationNode(native, handle);
  if (!declaration || !ast.isVariableDeclaration(declaration) || (declaration.parent.flags & ast.NodeFlags.Const) === 0) return false;
  let value = declaration.initializer;
  while (value && (ast.isAsExpression(value) || ast.isSatisfiesExpression(value))) value = value.expression;
  return (
    value !== undefined && ast.isArrayLiteralExpression(value) &&
    value.elements.length > 0 && value.elements.length <= limit && !value.elements.some(ast.isSpreadElement) &&
    !growsIn(declaration.getSourceFile().text, declaration.name.getText()) && !growsIn(source.text, name.getText())
  );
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

function growsIn(text: string, name: string): boolean {
  return [...text.matchAll(/([\w$]+)\s*\.\s*(?:push|splice|unshift)\b/gu)].some(([, list]) => list === name);
}
