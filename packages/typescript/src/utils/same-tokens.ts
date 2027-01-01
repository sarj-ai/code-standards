/** @fileoverview same-tokens — compare two pieces of code token by token, so that only the spacing between tokens may differ. */

import type { Node, SourceCode } from "../types.js";

export function textWithoutSpaces(node: Node, source: SourceCode): string {
  return source.getText(node).replaceAll(/\s+/gu, "");
}

export function sameTokens(left: Node, right: Node, source: SourceCode): boolean {
  if (source.getText(left) === source.getText(right)) return true;
  if (textWithoutSpaces(left, source) !== textWithoutSpaces(right, source)) return false;
  const rightTokens = source.getTokens(right);
  return source.getTokens(left).every((token, index) => token.value === rightTokens[index]?.value);
}
