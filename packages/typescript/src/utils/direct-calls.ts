/** @fileoverview direct-calls — prove that a local function is only used by calling it directly. */

import type { ESTree, TsVariable } from "../types.js";
import { parentOf } from "./ast.js";

/** The function's calls, or none when a reference is not a call or a spread hides argument positions. */
export function directCalls(binding: TsVariable): readonly ESTree.CallExpression[] {
  const calls: ESTree.CallExpression[] = [];
  for (const reference of binding.references) {
    // The initializer of a const function writes the binding once.
    if (reference.init === true) continue;
    const call = parentOf(reference.identifier);
    if (call?.type !== "CallExpression" || call.callee !== reference.identifier ||
      call.arguments.some((argument) => argument.type === "SpreadElement")) return [];
    calls.push(call);
  }
  return calls;
}
