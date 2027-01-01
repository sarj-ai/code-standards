/** @fileoverview _failing-step — find the awaited call whose failure leaves a function, and the `try` that deals with it. */

import type { ESTree, Node } from "../types.js";
import { contains, outerExpression, parentOf } from "../utils/ast.js";
import { isLoop } from "../utils/loop-flow.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";

/** The `await` on the promise of a call such as `room.localParticipant.publishTrack(track)`, alone or inside `Promise.all([...])`. */
export function awaitOf(start: Node): ESTree.AwaitExpression | null {
  let value = outerExpression(start);
  let isCall = start.type === "CallExpression";
  for (let parent = parentOf(value); parent !== null; parent = parentOf(value)) {
    if (parent.type === "AwaitExpression") return isCall ? parent : null;
    const next = chained(value, parent) ?? joined(parent);
    if (next === null) return null;
    isCall ||= next.type === "CallExpression";
    value = outerExpression(next);
  }
  return null;
}

// The next link of `room.localParticipant.publishTrack(track)`, unless a failure stops there.
function chained(value: Node, parent: Node): Node | null {
  if (parent.type === "CallExpression") return parent.callee === value && !settlesPromise(parent) && !turnsOff(parent) ? parent : null;
  return parent.type === "ChainExpression" || (parent.type === "MemberExpression" && parent.object === value) ? parent : null;
}

// The `Promise.all([...])` around a list of promises.
function joined(list: Node): Node | null {
  const call = list.type === "ArrayExpression" ? parentOf(list) : null;
  return call?.type === "CallExpression" && call.callee.type === "MemberExpression" && getPropertyName(call.callee) === "all" ? call : null;
}

function settlesPromise(call: ESTree.CallExpression): boolean {
  const name = call.callee.type === "MemberExpression" ? getPropertyName(call.callee) : null;
  return name === "catch" || (name === "then" && call.arguments.length > 1);
}

// `setMicrophoneEnabled(false)` asks for no permission.
function turnsOff(call: ESTree.CallExpression): boolean {
  const [first] = call.arguments;
  return first?.type === "Literal" && first.value === false;
}

/** Whether a surrounding `try` mentions the resource when the step fails, or goes on to code that mentions it. */
export function isHandled(step: Node, mentions: readonly Node[]): boolean {
  for (let current = parentOf(step); current !== null && current.type !== "Program"; current = parentOf(current)) {
    if (current.type !== "TryStatement" || !contains(current.block, step)) continue;
    const { finalizer, handler } = current;
    const isMentioned = (part: Node | null) => part !== null && mentions.some((mention) => contains(part, mention));
    const goesOn = handler !== null && !endsFunction(handler.body) && (isRepeated(current) || mentions.some((mention) => mention.range[0] > current.range[1]));
    if (goesOn || isMentioned(handler) || isMentioned(finalizer)) return true;
  }
  return false;
}

// Inside a loop, the code that runs next can come first in the file.
function isRepeated(node: Node): boolean {
  const parent = parentOf(node);
  return parent !== null && parent !== enclosingFunction(node) && (isLoop(parent) || isRepeated(parent));
}

// Unlike `unconditionallyTerminates`, not for `break` and `continue`: after those the function can still hand over the room.
function endsFunction(node: Node): boolean {
  if (node.type === "BlockStatement") return node.body.some(endsFunction);
  if (node.type === "IfStatement") return node.alternate !== null && endsFunction(node.consequent) && endsFunction(node.alternate);
  return node.type === "ReturnStatement" || node.type === "ThrowStatement";
}
