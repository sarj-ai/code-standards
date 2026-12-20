/** @fileoverview Resolve a React useState tuple through its stable setter binding. */

import type { ESTree, SourceCode, TsVariable } from "../types.js";
import { unwrapExpression } from "./ast.js";
import { reactHook } from "./react-prop-bindings.js";
import { enclosingFunction, stableValueBinding } from "./stable-value-binding.js";

interface StateBinding {
  readonly state: TsVariable;
  readonly owner: ESTree.Function | ESTree.ArrowFunctionExpression | null;
}

export function stateForSetter(source: SourceCode, setter: TsVariable): StateBinding | null {
  const declarator = setter.defs[0]?.node;
  if (setter.defs.length !== 1 || declarator?.type !== "VariableDeclarator" ||
    declarator.id.type !== "ArrayPattern" || declarator.init === null) return null;
  const [value, update] = declarator.id.elements;
  const call = unwrapExpression(declarator.init);
  if (value?.type !== "Identifier" || update?.type !== "Identifier" || !setter.identifiers.includes(update) ||
    call.type !== "CallExpression" || !reactHook(source, call.callee, "useState") ||
    !stableValueBinding(setter)) return null;
  const state = (source.getDeclaredVariables(declarator) as TsVariable[])
    .find((variable) => variable.identifiers.includes(value));
  return state !== undefined && stableValueBinding(state) ? { state, owner: enclosingFunction(declarator) } : null;
}
