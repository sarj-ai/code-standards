/**
 * @fileoverview no-pass-through-wrapper-function — report functions that only forward identical arguments to a single direct function call.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";

const NAME = "no-pass-through-wrapper-function";

type NamedFunction =
  | ESTree.Function
  | ESTree.ArrowFunctionExpression;

function inspectPassThroughCall(name: string, fn: NamedFunction): string | null {
  if (
    fn.async ||
    fn.generator ||
    (fn.typeParameters !== null && fn.typeParameters !== undefined) ||
    fn.params.length === 0 ||
    fn.body === null
  ) {
    return null;
  }
  const call = singleReturnedCall(fn.body);
  if (call === null || (call.typeArguments !== null && call.typeArguments !== undefined)) return null;
  const callee = call.callee;
  if (
    callee.type !== "Identifier" ||
    callee.name === name ||
    (fn.type === "FunctionExpression" && fn.id?.name === callee.name) ||
    fn.params.some((param) => param.type === "Identifier" && param.name === callee.name)
  ) {
    return null;
  }
  return forwardsExactParams(fn.params, call.arguments) ? callee.name : null;
}

function singleReturnedCall(body: ESTree.BlockStatement | ESTree.Expression): ESTree.CallExpression | null {
  if (body.type !== "BlockStatement") {
    return body.type === "CallExpression" ? body : null;
  }
  if (body.body.length !== 1) return null;
  const [statement] = body.body;
  return statement?.type === "ReturnStatement" && statement.argument?.type === "CallExpression"
    ? statement.argument
    : null;
}

function forwardsExactParams(
  params: readonly ESTree.ParamPattern[],
  args: readonly ESTree.Argument[],
): boolean {
  return (
    params.length === args.length &&
    params.every((param, index) => {
      const arg = args[index];
      return arg !== undefined && matchesForwardedParam(param, arg);
    })
  );
}

function matchesForwardedParam(param: ESTree.ParamPattern, arg: ESTree.Argument): boolean {
  if (param.type === "Identifier") {
    return param.name !== "this" && arg.type === "Identifier" && arg.name === param.name;
  }
  if (param.type === "RestElement" && param.argument.type === "Identifier") {
    return arg.type === "SpreadElement" && arg.argument.type === "Identifier" && arg.argument.name === param.argument.name;
  }
  return false;
}

function hasOverloadDeclaration(node: ESTree.Function, name: string): boolean {
  const owner = parentOf(node);
  const container = owner?.type === "ExportNamedDeclaration" || owner?.type === "ExportDefaultDeclaration"
    ? parentOf(owner)
    : owner;
  if (container === null || !("body" in container) || !Array.isArray(container.body)) return false;
  const statements: readonly Node[] = container.body;
  return statements.some((statement) => {
    const inner = statement.type === "ExportNamedDeclaration" || statement.type === "ExportDefaultDeclaration"
      ? statement.declaration
      : statement;
    return inner?.type === "TSDeclareFunction" && inner.id?.name === name;
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Avoid pass-through wrapper functions that only forward arguments to a single call.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      passThroughFunction:
        "Function `{{name}}` only forwards its parameters to `{{target}}`. Remove the wrapper only if callers keep the same signature and behavior.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      FunctionDeclaration(node: ESTree.Function) {
        if (node.id === null || hasOverloadDeclaration(node, node.id.name)) return;
        const target = inspectPassThroughCall(node.id.name, node);
        if (target !== null) {
          context.report({
            node,
            messageId: "passThroughFunction",
            data: { name: node.id.name, target },
          });
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator) {
        if (node.id.type !== "Identifier" || node.init === null) return;
        const init = unwrapExpression(node.init);
        if (init.type !== "ArrowFunctionExpression" && init.type !== "FunctionExpression") return;
        const target = inspectPassThroughCall(node.id.name, init);
        if (target !== null) {
          context.report({
            node,
            messageId: "passThroughFunction",
            data: { name: node.id.name, target },
          });
        }
      },
    };
  },
});
