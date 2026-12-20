/**
 * @fileoverview no-state-update-before-transition-await — report React state setters that an async Transition
 * Action calls before its first `await`.
 *
 * React holds every update scheduled inside an async Action until the whole Action settles, so a reset written
 * before the first `await` does not appear while the request is pending. The previous value stays on screen next to
 * the pending indicator.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-state-update-before-transition-await";
// Every starter this rule resolves is spelled `startTransition` or destructured from `useTransition`.
const TRANSITION_TEXT = /\b(?:start|use)Transition\b/u;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Move React state updates that must show immediately out of an async Transition Action, which holds them until it settles",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noStateUpdateBeforeTransitionAwait:
        "React holds `{{setter}}` until this async Transition Action settles, so the previous value stays visible while it is pending. Call it before `startTransition` to show it now, or after the `await` to show it with the result.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return TRANSITION_TEXT.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          importsReactValue(source);
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression" || node.optional) return;
        const source = context.sourceCode;
        const [only, extra] = node.arguments;
        const action = only !== undefined && extra === undefined ? asyncAction(only) : null;
        if (action === null || !transitionStarter(source, node.callee)) return;
        for (const setter of settersBeforeFirstAwait(source, action.body)) {
          context.report({ node: setter, messageId: "noStateUpdateBeforeTransitionAwait", data: { setter: setter.callee.name } });
        }
      },
    };
  },
});

type AsyncAction = (ESTree.ArrowFunctionExpression | ESTree.Function) & { readonly body: ESTree.BlockStatement };
type SetterCall = ESTree.CallExpression & { readonly callee: ESTree.IdentifierReference };

function asyncAction(argument: Node): AsyncAction | null {
  const action = unwrapExpression(argument);
  return (action.type === "ArrowFunctionExpression" || action.type === "FunctionExpression") &&
    action.async && action.body?.type === "BlockStatement"
    ? (action as AsyncAction)
    : null;
}

/** React's `startTransition`, imported directly or returned second by a `useTransition()` call. */
function transitionStarter(source: SourceCode, callee: Node): boolean {
  if (reactHook(source, callee, "startTransition")) return true;
  const identifier = unwrapExpression(callee);
  if (identifier.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable !== null && hookTupleElement(source, variable, "useTransition", 1);
}

function hookTupleElement(source: SourceCode, variable: TsVariable, hook: string, index: number): boolean {
  const definition = variable.defs[0];
  if (variable.defs.length !== 1 || definition?.type !== "Variable" || !stableValueBinding(variable)) return false;
  const declarator = definition.node;
  if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "ArrayPattern") return false;
  const init = declarator.init === null ? null : unwrapExpression(declarator.init);
  return init?.type === "CallExpression" && !init.optional && reactHook(source, init.callee, hook) &&
    declarator.id.elements[index] === variable.identifiers[0];
}

/**
 * Direct `useState` setter statements that run before the Action's first `await`, including the leading statements
 * of a top-level `try` block. Conditional or nested writes are left alone, and an Action without an `await` is not
 * held, so it reports nothing.
 */
function settersBeforeFirstAwait(source: SourceCode, body: ESTree.BlockStatement): SetterCall[] {
  const setters: SetterCall[] = [];
  for (const statement of body.body.flatMap((item) => (item.type === "TryStatement" ? item.block.body : [item]))) {
    if (containsAwait(statement)) return setters;
    const setter = stateSetterCall(source, statement);
    if (setter !== null) setters.push(setter);
  }
  return [];
}

function stateSetterCall(source: SourceCode, statement: ESTree.Statement): SetterCall | null {
  if (statement.type !== "ExpressionStatement") return null;
  const call = unwrapExpression(statement.expression);
  if (call.type !== "CallExpression" || call.optional || call.callee.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(call.callee), call.callee.name);
  if (variable === null) return null;
  const isSetter =
    hookTupleElement(source, variable, "useState", 1) ||
    hookTupleElement(source, variable, "useReducer", 1);
  return isSetter ? (call as SetterCall) : null;
}

function containsAwait(node: Node): boolean {
  if (node.type === "AwaitExpression" || (node.type === "ForOfStatement" && node.await)) return true;
  if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" || node.type === "FunctionDeclaration") {
    return false;
  }
  return forEachOwnAstChild(node, containsAwait);
}
