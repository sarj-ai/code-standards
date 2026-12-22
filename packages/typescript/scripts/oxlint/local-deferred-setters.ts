import type { CreateRule } from "@oxlint/plugins";

import type { ESTree, Node, SourceCode } from "../../src/types.js";
import { forEachOwnAstChild, unwrapExpression } from "../../src/utils/ast.js";
import { reactHook } from "../../src/utils/react-prop-bindings.js";
import { stableConstInitializer, stableFunctionDeclaration } from "../../src/utils/stable-value-binding.js";
import { findVariable } from "../../src/utils/static-string.js";

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

/**
 * Upstream judges a setter inside a local helper against its innermost function only, so a setter in a callback the
 * helper registers (`emitter.on(e, () => setX())`) or in an async helper counts as synchronous, while the same
 * callback written inline in the effect does not. Drop a report on a helper call that provably never reaches a
 * setter synchronously.
 */
export function localDeferredSetters(rule: CreateRule): CreateRule {
  return {
    ...rule,
    meta: {
      ...rule.meta,
      messages: {
        ...rule.meta?.messages,
        avoidAdjustingStateWhenAValueChanges:
          'This effect updates "{{state}}" in response to {{values}}. Derive it during render or guard a render-time adjustment by comparing the dependencies with their previous values. Keep external synchronization in the effect.',
      },
    },
    create(context) {
      const source = context.sourceCode;
      // `context.report` is frozen, so forward reads from an empty target instead of proxying the context itself.
      const filtered = new Proxy({}, {
        get(_, key) {
          if (key === "report") {
            return (descriptor: { node?: Node }) => {
              if (descriptor.node === undefined || !deferredHelperCall(source, descriptor.node)) context.report(descriptor as never);
            };
          }
          // Upstream reads only `report` and `sourceCode`.
          return Reflect.get(context, key, context) as unknown;
        },
      }) as typeof context;
      return rule.create(filtered);
    },
  };
}

function deferredHelperCall(source: SourceCode, node: Node): boolean {
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "Identifier") return false;
  const helper = localFunction(source, callee as ESTree.IdentifierReference);
  return helper !== null && reachesSetter(source, helper, new Set()) === false;
}

function localFunction(source: SourceCode, identifier: ESTree.IdentifierReference): FunctionNode | null {
  const declaration = stableFunctionDeclaration(source, identifier);
  if (declaration !== null) return declaration;
  const value = stableConstInitializer(source, identifier)?.value;
  const fn = value === undefined ? null : unwrapExpression(value);
  return fn?.type === "ArrowFunctionExpression" || fn?.type === "FunctionExpression" ? fn : null;
}

/** False when `fn` never calls a setter before it returns; null when that cannot be proven. */
function reachesSetter(source: SourceCode, fn: FunctionNode, seen: Set<FunctionNode>): boolean | null {
  // Async bodies and nested callbacks are not synchronous, matching upstream's own `isSynchronous`.
  if (fn.async || seen.has(fn)) return false;
  // A generator may be iterated right away.
  if (fn.generator) return null;
  seen.add(fn);
  let result: boolean | null = false;
  const visit = (node: Node): boolean => {
    if (node.type === "AwaitExpression" || (node.type === "UnaryExpression" && node.operator === "void")) return false;
    if (node.type === "CallExpression") {
      const callee = unwrapExpression(node.callee);
      const outcome =
        callee.type === "ArrowFunctionExpression" || callee.type === "FunctionExpression"
          ? reachesSetter(source, callee, seen)
          : calleeReachesSetter(source, callee, seen);
      if (outcome !== false) {
        result = outcome;
        return true;
      }
    }
    if (node.type === "ArrowFunctionExpression" || node.type === "FunctionExpression" ||
      node.type === "FunctionDeclaration") return false;
    return forEachOwnAstChild(node, visit);
  };
  // Parameter defaults run on every call.
  for (const node of [...fn.params, ...(fn.body == null ? [] : [fn.body])]) if (visit(node)) break;
  return result;
}

function calleeReachesSetter(source: SourceCode, callee: Node, seen: Set<FunctionNode>): boolean | null {
  let root = callee;
  while (root.type === "MemberExpression") root = unwrapExpression(root.object);
  if (root.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(root), root.name);
  const definition = variable?.defs[0];
  // Upstream stops at globals, imports and parameters.
  if (definition === undefined || variable!.defs.some((def) => def.type === "ImportBinding" || def.type === "Parameter")) {
    return false;
  }
  if (root === callee && isStateSetter(source, definition.node, root.name)) return true;
  const helper = root === callee ? localFunction(source, root as ESTree.IdentifierReference) : null;
  return helper === null ? null : reachesSetter(source, helper, seen);
}

function isStateSetter(source: SourceCode, declarator: Node, name: string): boolean {
  if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "ArrayPattern") return false;
  const setter = declarator.id.elements[1];
  const init = declarator.init == null ? null : unwrapExpression(declarator.init);
  return setter?.type === "Identifier" && setter.name === name && init?.type === "CallExpression" &&
    reactHook(source, init.callee, "useState");
}
