import type { CreateRule } from "@oxlint/plugins";

import type { ESTree, Node, SourceCode } from "../../src/types.js";
import { reactHook } from "../../src/utils/react-prop-bindings.js";
import { stableConstInitializer, stableValueBinding } from "../../src/utils/stable-value-binding.js";
import { findVariable } from "../../src/utils/static-string.js";

export function localDerivedState(rule: CreateRule): CreateRule {
  return {
    meta: {
      ...rule.meta,
      docs: {
        ...rule.meta?.docs,
        description: "Review derived state written by a synchronous helper declared inside an effect.",
      },
      messages: {
        avoidDerivedState:
          'This effect updates "{{state}}" through a local helper. If its value depends only on props or state, compute it during render.',
      },
    },
    create(context) {
      const check = rule.create(context).CallExpression;
      return {
        CallExpression(node) {
          if (usesLocalSetterHelper(context.sourceCode, node)) check?.(node);
        },
      };
    },
  };
}

function usesLocalSetterHelper(source: SourceCode, node: ESTree.CallExpression): boolean {
  if (node.optional || !reactHook(source, node.callee, "useEffect")) return false;
  const body = synchronousFunction(node.arguments[0])?.body;
  // The native compiler handles direct setters and helpers outside the effect.
  // Admit only a helper declaration followed by its invocation in this effect.
  if (body?.type !== "BlockStatement" || body.body.length !== 2) return false;
  const [declaration, statement] = body.body;
  if (declaration?.type !== "VariableDeclaration" || declaration.declarations.length !== 1 ||
    statement?.type !== "ExpressionStatement") return false;
  const call = statement.expression;
  if (call.type !== "CallExpression" || call.optional || call.arguments.length !== 0 ||
    call.callee.type !== "Identifier") return false;
  const helper = stableConstInitializer(source, call.callee);
  if (helper === null || helper.declaration !== declaration.declarations[0]) return false;
  const helperBody = synchronousFunction(helper.value)?.body;
  if (helperBody == null) return false;
  const setter = soleExpression(helperBody);
  return setter?.type === "CallExpression" && hasExclusiveReactSetter(source, setter);
}

function synchronousFunction(node: Node | undefined) {
  if (node?.type !== "ArrowFunctionExpression" && node?.type !== "FunctionExpression") return null;
  return node.async || node.generator || node.params.length !== 0 ? null : node;
}

function soleExpression(body: ESTree.BlockStatement | ESTree.Expression) {
  if (body.type !== "BlockStatement") return body;
  const [statement] = body.body;
  if (body.body.length !== 1 || statement?.type !== "ExpressionStatement") return null;
  return statement.expression;
}

function hasExclusiveReactSetter(source: SourceCode, call: ESTree.CallExpression): boolean {
  const callee = call.callee;
  if (call.optional || callee.type !== "Identifier") return false;
  const setter = findVariable(source.getScope(callee), callee.name);
  const definition = setter?.defs[0]?.node;
  if (setter === null || setter.defs.length !== 1 || definition?.type !== "VariableDeclarator" ||
    definition.id.type !== "ArrayPattern" || definition.id.elements[1] !== setter.identifiers[0] ||
    definition.init?.type !== "CallExpression" || definition.init.optional) return false;
  return reactHook(source, definition.init.callee, "useState") &&
    stableValueBinding(setter, (reference) => reference.identifier === callee);
}
