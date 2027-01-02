/** @fileoverview react-transition — resolve React's Transition starters and the values its hooks return as tuples. */

import type { Node, SourceCode, TsVariable } from "../types.js";
import { unwrapExpression } from "./ast.js";
import { reactHook } from "./react-prop-bindings.js";
import { stableValueBinding } from "./stable-value-binding.js";
import { findVariable } from "./static-string.js";

// Every starter that the rules resolve is spelled `startTransition` or destructured from `useTransition`.
export const TRANSITION_TEXT = /\b(?:start|use)Transition\b/u;

/** Which React Transition starter a callee is: imported directly, or returned second by a `useTransition()` call. */
export function transitionStarter(source: SourceCode, callee: Node): "hook" | "standalone" | null {
  if (reactHook(source, callee, "startTransition")) return "standalone";
  const identifier = unwrapExpression(callee);
  if (identifier.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(identifier), identifier.name);
  return variable !== null && hookTupleElement(source, variable, "useTransition", 1) ? "hook" : null;
}

export function hookTupleElement(source: SourceCode, variable: TsVariable, hook: string, index: number): boolean {
  const definition = variable.defs[0];
  if (variable.defs.length !== 1 || definition?.type !== "Variable" || !stableValueBinding(variable)) return false;
  const declarator = definition.node;
  if (declarator.type !== "VariableDeclarator" || declarator.id.type !== "ArrayPattern") return false;
  const init = declarator.init === null ? null : unwrapExpression(declarator.init);
  return init?.type === "CallExpression" && !init.optional && reactHook(source, init.callee, hook) &&
    declarator.id.elements[index] === variable.identifiers[0];
}
