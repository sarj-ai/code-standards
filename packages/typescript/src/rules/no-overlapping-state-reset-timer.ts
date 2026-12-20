/** @fileoverview no-overlapping-state-reset-timer — detect overlapping discarded timers resetting a React state binding. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { stateForSetter } from "../utils/state-for-setter.js";
import { enclosingFunction, isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-overlapping-state-reset-timer";
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const EFFECT_HOOKS = ["useEffect", "useLayoutEffect", "useInsertionEffect"] as const;

function isGlobal(source: SourceCode, identifier: Identifier): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable === null || variable.defs.length === 0;
}

function isDiscardedTimeout(source: SourceCode, node: ESTree.CallExpression): boolean {
  if (parentOf(outerExpression(node))?.type !== "ExpressionStatement" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier") return callee.name === "setTimeout" && isGlobal(source, callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "setTimeout") return false;
  const receiver = unwrapExpression(callee.object);
  return receiver.type === "Identifier" && GLOBAL_RECEIVERS.has(receiver.name) && isGlobal(source, receiver);
}

function callbackCall(argument: Node): ESTree.CallExpression | null {
  const callback = unwrapExpression(argument);
  if (callback.type !== "ArrowFunctionExpression" && callback.type !== "FunctionExpression") return null;
  const body = callback.body;
  if (body === null || (callback.type === "FunctionExpression" && callback.generator)) return null;
  const [statement] = body.type === "BlockStatement" ? body.body : [];
  const expression = body.type !== "BlockStatement" ? body :
    body.body.length === 1 && statement?.type === "ExpressionStatement" ? statement.expression : null;
  if (expression === null) return null;
  const call = unwrapExpression(expression);
  return call.type === "CallExpression" && !call.optional ? call : null;
}

function constantArgument(source: SourceCode, call: ESTree.CallExpression): { readonly value: unknown } | null {
  const [argument] = call.arguments;
  if (call.arguments.length !== 1 || argument === undefined || argument.type === "SpreadElement") return null;
  const value = unwrapExpression(argument);
  if (value.type === "Identifier" && value.name === "undefined" && isGlobal(source, value)) return { value: undefined };
  if ((value.type === "Literal" && !("regex" in value)) || (value.type === "TemplateLiteral" && value.expressions.length === 0)) {
    return staticValue(value);
  }
  return null;
}

function insideEffect(source: SourceCode, node: Node): boolean {
  for (let owner = enclosingFunction(node); owner !== null; owner = enclosingFunction(owner)) {
    const call = directArgumentCall(owner);
    if (call !== null && call.arguments[0] === outerExpression(owner) && EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) return true;
  }
  return false;
}

function earlierDifferentUpdate(source: SourceCode, timer: ESTree.CallExpression, setter: TsVariable, reset: unknown): boolean {
  const owner = enclosingFunction(timer);
  if (owner === null) return false;
  return setter.references.some(({ identifier }) => {
    const callee = outerExpression(identifier);
    const call = parentOf(callee);
    if (call?.type !== "CallExpression" || call.callee !== callee || call.optional || call.range[1] > timer.range[0] ||
      enclosingFunction(call) !== owner) return false;
    const initial = constantArgument(source, call);
    return initial !== null && !Object.is(initial.value, reset);
  });
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Avoid discarded timers that reset React state after a newer update.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noOverlappingStateResetTimer: "This discarded timeout can reset React state after a newer invocation of the same handler, cutting its feedback short. Cancel the previous timeout when scheduling a new one, or use effect cleanup with a distinct update token.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const source = context.sourceCode;
        return !isTestFile(file) && !isGeneratedFile(file, source.text) && importsReactValue(source);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const [argument] = node.arguments;
        if (argument === undefined || !isDiscardedTimeout(source, node)) return;
        const reset = callbackCall(argument);
        if (reset === null) return;
        const callee = unwrapExpression(reset.callee);
        if (callee.type !== "Identifier") return;
        const setter = findVariable(source.getScope(callee), callee.name);
        if (setter === null || stateForSetter(source, setter) === null) return;
        const declarator = setter.defs[0]?.node;
        if (declarator === undefined || !isConstDeclaration(parentOf(declarator))) return;
        const constant = constantArgument(source, reset);
        if (constant !== null && earlierDifferentUpdate(source, node, setter, constant.value) && !insideEffect(source, node)) {
          context.report({ node, messageId: "noOverlappingStateResetTimer" });
        }
      },
    };
  },
});
