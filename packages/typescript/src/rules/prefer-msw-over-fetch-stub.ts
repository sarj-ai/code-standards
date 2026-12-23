/** @fileoverview prefer-msw-over-fetch-stub — move substantial HTTP behavior from global fetch mocks into MSW. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "prefer-msw-over-fetch-stub";
const GLOBALS: ReadonlySet<string> = new Set(["globalThis", "global", "self", "window"]);

function globalObject(source: SourceCode, expression: Node): boolean {
  const node = unwrapExpression(expression);
  return node.type === "Identifier" && GLOBALS.has(node.name) &&
    (findVariable(source.getScope(node), node.name)?.defs.length ?? 0) === 0;
}

function responseExpression(source: SourceCode, expression: Node): boolean {
  const node = unwrapExpression(expression);
  const receiver = node.type === "NewExpression" ? node.callee
    : node.type === "CallExpression" && node.callee.type === "MemberExpression" && getPropertyName(node.callee) === "json"
      ? node.callee.object : null;
  return receiver?.type === "Identifier" && receiver.name === "Response" &&
    (findVariable(source.getScope(receiver), receiver.name)?.defs.length ?? 0) === 0;
}

function modelsHttpResponses(source: SourceCode, replacement: Node): boolean {
  let handler = resolveLocal(source, replacement);
  if (handler.type === "CallExpression" && testVitestMockMethod(source, handler) === "fn") {
    const implementation = handler.arguments[0];
    if (implementation === undefined) return false;
    handler = resolveLocal(source, implementation);
  }
  if ((handler.type !== "ArrowFunctionExpression" && handler.type !== "FunctionExpression" && handler.type !== "FunctionDeclaration") ||
      handler.params.length === 0 || handler.body === null) return false;
  let branching = false;
  let responses = 0;
  function visitResult(result: Node): void {
    const node = unwrapExpression(result);
    if (node.type === "ConditionalExpression") {
      branching = true;
      visitResult(node.consequent);
      visitResult(node.alternate);
    } else if (responseExpression(source, node)) responses += 1;
  }
  function visit(node: Node): void {
    if (node.type === "FunctionDeclaration" || node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression") return;
    if (node.type === "IfStatement" || node.type === "SwitchStatement" || node.type === "ConditionalExpression") branching = true;
    if (node.type === "ReturnStatement" && node.argument !== null) visitResult(node.argument);
    forEachOwnAstChild(node, visit);
  }
  if (handler.body.type === "BlockStatement") visit(handler.body);
  else visitResult(handler.body);
  return branching && responses >= 2;
}

/** Follow a stable local name to the function or mock it was declared with. */
function resolveLocal(source: SourceCode, expression: Node): Node {
  const node = unwrapExpression(expression);
  if (node.type !== "Identifier") return node;
  const value = stableConstInitializer(source, node)?.value;
  return value === undefined ? stableFunctionDeclaration(source, node) ?? node : unwrapExpression(value);
}

function replacementForCall(source: SourceCode, call: ESTree.CallExpression): Node | null {
  const [first, second] = call.arguments;
  if (first === undefined) return null;
  if (testVitestMockMethod(source, call) === "stubGlobal") {
    return staticString(unwrapExpression(first)) === "fetch" ? second ?? null : null;
  }
  const member = unwrapExpression(call.callee);
  if (member.type !== "MemberExpression" || getPropertyName(member) !== "mockImplementation") return null;
  const spy = unwrapExpression(member.object);
  if (spy.type !== "CallExpression" || testVitestMockMethod(source, spy) !== "spyOn") return null;
  const [object, property] = spy.arguments;
  return object !== undefined && property !== undefined && globalObject(source, object) &&
    staticString(unwrapExpression(property)) === "fetch" ? first : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Use MSW for global fetch doubles that model multiple HTTP responses.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      useMsw: "This global fetch double chooses among HTTP responses. Express the interaction with MSW route handlers so the test uses the real fetch interface.",
    },
  },
  createOnce(context) {
    function report(outer: Node, replacement: Node | null): void {
      if (replacement !== null && modelsHttpResponses(context.sourceCode, replacement)) {
        context.report({ node: outer, messageId: "useMsw" });
      }
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        report(node, replacementForCall(context.sourceCode, node));
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void {
        const target = unwrapExpression(node.left);
        if (node.operator === "=" && target.type === "MemberExpression" && getPropertyName(target) === "fetch" &&
            globalObject(context.sourceCode, target.object)) report(node, node.right);
      },
    };
  },
});
