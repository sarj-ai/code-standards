/** @fileoverview jsx-class-names — Read effective JSX class names and the static inputs to class compositors. */

import type { ESTree, Node } from "../types.js";
import { unwrapExpression } from "./ast.js";
import { staticString } from "./static-string.js";
import { classTokens } from "./tailwind.js";

const CLASS_COMPOSITORS: ReadonlySet<string> = new Set(["cn", "clsx", "cx", "twMerge"]);

export function jsxClassName(node: ESTree.JSXOpeningElement): Node | null {
  const attribute = node.attributes.findLast((entry) =>
    entry.type === "JSXSpreadAttribute" ||
    (entry.name.type === "JSXIdentifier" && entry.name.name === "className"));
  if (attribute?.type !== "JSXAttribute") return null;
  const { value } = attribute;
  return value?.type === "JSXExpressionContainer" ? value.expression : value;
}

export function unconditionalClasses(node: Node | null): readonly string[] {
  if (node === null) return [];
  const value = unwrapExpression(node);
  if (value.type === "CallExpression" && value.callee.type === "Identifier" && CLASS_COMPOSITORS.has(value.callee.name)) {
    return value.arguments.flatMap((argument) => classTokens(staticString(argument) ?? ""));
  }
  return classTokens(staticString(value) ?? "");
}
