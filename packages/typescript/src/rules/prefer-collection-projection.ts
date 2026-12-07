/** @fileoverview prefer-collection-projection — Build a returned array with a direct collection projection. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "prefer-collection-projection";
const SUMMARY = "Build a returned array with a direct collection projection.";

function transfersControl(node: Node, source: Readonly<SourceCode>): boolean {
  return node.type === "AwaitExpression" || node.type === "YieldExpression" ||
    forEachAstChild(node, source.visitorKeys, child => transfersControl(child, source));
}

function loopProjection(loop: ESTree.ForOfStatement): ESTree.CallExpression | null {
  if (loop.await || loop.left.type !== "VariableDeclaration" || loop.left.kind !== "const") return null;
  const statements = loop.body.type === "BlockStatement" ? loop.body.body : [loop.body];
  const last = statements.at(-1);
  const guard = statements[0];
  if (statements.length === 2) {
    if (guard?.type !== "IfStatement" || guard.alternate !== null) return null;
    const body = guard.consequent.type === "BlockStatement" ? guard.consequent.body : [guard.consequent];
    if (body.length !== 1 || body[0]?.type !== "ContinueStatement" || body[0].label !== null) return null;
  } else if (statements.length !== 1) return null;
  const expression = last?.type === "ExpressionStatement" ? last.expression : null;
  return expression?.type === "CallExpression" && !expression.optional && expression.arguments.length === 1 &&
    expression.arguments[0]?.type !== "SpreadElement" ? expression : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: { useProjection: "Build the array from this iterable with a direct projection. Preserve the order and filter." },
  },
  createOnce(context) {
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(path) || isGeneratedFile(path, context.sourceCode.text)) return false;
        return undefined;
      },
      ForOfStatement(node) {
        const projection = loopProjection(node);
        const owner = parentOf(node);
        if (projection?.callee.type !== "MemberExpression" || projection.callee.optional ||
          getPropertyName(projection.callee) !== "push" || projection.callee.object.type !== "Identifier" ||
          owner?.type !== "BlockStatement") return;
        const index = owner.body.indexOf(node);
        const before = owner.body[index - 1];
        const after = owner.body[index + 1];
        if (before?.type !== "VariableDeclaration" || before.kind !== "const" || before.declarations.length !== 1 ||
          after?.type !== "ReturnStatement" || after.argument?.type !== "Identifier") return;
        const declaration = before.declarations[0];
        if (declaration?.id.type !== "Identifier" || declaration.init?.type !== "ArrayExpression" ||
          declaration.init.elements.length !== 0) return;
        const source = context.sourceCode;
        const receiver = projection.callee.object;
        const binding = findVariable(source.getScope(declaration.id), declaration.id.name);
        if (binding?.defs.length !== 1 || binding.defs[0]?.node !== declaration ||
          findVariable(source.getScope(receiver), receiver.name) !== binding ||
          findVariable(source.getScope(after.argument), after.argument.name) !== binding ||
          !binding.references.every(reference => reference.init === true || reference.identifier === receiver ||
            reference.identifier === after.argument) || transfersControl(node.body, source)) return;
        context.report({ node, messageId: "useProjection" });
      },
    };
  },
});
