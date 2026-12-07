/** @fileoverview _test-vitest-mock-method — resolve a direct Vitest mock API call through its binding. */

import type { ESTree, SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { getPropertyName } from "../utils/static-string.js";
import { importedTestMockNamespace, isUnshadowedTestMockGlobal } from "../utils/test-mock-provenance.js";

export function testVitestMockMethod(source: SourceCode, call: ESTree.CallExpression): string | null {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return null;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type !== "Identifier") return null;
  return importedTestMockNamespace(source, receiver) === "vitest" ||
    receiver.name === "vi" && isUnshadowedTestMockGlobal(source, receiver)
    ? getPropertyName(callee) : null;
}
