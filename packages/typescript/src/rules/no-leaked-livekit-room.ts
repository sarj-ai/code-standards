/**
 * @fileoverview no-leaked-livekit-room — report a step that can fail after a LiveKit room has connected, while the function
 * that made the room is the only one that can disconnect it.
 *
 * `setMicrophoneEnabled(true)` rejects when the user refuses the microphone. The error leaves the function, the room stays
 * connected, and no other code has a reference to hang up with.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { contains, outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { liveKitExport } from "./_live-kit-export.js";

const NAME = "no-leaked-livekit-room";
/** These return the room, so the result of the call is the room again. */
const CHAINED_METHODS: ReadonlySet<string | null> = new Set(["addListener", "off", "on", "once", "removeListener"]);

/** One mention of the room: a method or property read, or the room itself handed to other code. */
interface Use {
  readonly node: Node;
  /** The method or property that is read, or null when other code may get hold of the room here. */
  readonly member: string | null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Disconnect a LiveKit room when a later step of the same function fails", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noLeakedLivekitRoom:
        "If this fails, for example because the user refuses the microphone, `{{room}}` stays connected and no other code can hang up. Put the steps after `new Room()` in a `try`, and in its `catch` call `await {{room}}.disconnect()` before you throw the error again.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        if (!text.includes("livekit-client") || isTestFile(file) || isGeneratedFile(file, text)) return false;
      },
      NewExpression(node): void {
        const source = context.sourceCode;
        if (liveKitExport(source, node.callee) !== "Room") return;
        const declaration = parentOf(outerExpression(node));
        const owner = enclosingFunction(node);
        if (owner === null || declaration?.type !== "VariableDeclarator" || declaration.id.type !== "Identifier") return;
        const step = unguardedStep(usesOf(declaration, source), owner);
        if (step !== null) context.report({ node: step, messageId: "noLeakedLivekitRoom", data: { room: declaration.id.name } });
      },
    };
  },
});

function usesOf(declaration: ESTree.VariableDeclarator, source: SourceCode): readonly Use[] {
  const references = source.getDeclaredVariables(declaration)[0]?.references ?? [];
  return references.filter((reference) => reference.init !== true).map(({ identifier }) => ({ node: identifier, member: memberRead(identifier) }));
}

// The member read from the room, past `room.on(...).on(...)`, or null when the room or its `disconnect` goes somewhere.
function memberRead(room: Node): string | null {
  let value = outerExpression(room);
  for (;;) {
    const member = parentOf(value);
    if (member?.type !== "MemberExpression" || member.object !== value) return null;
    const name = getPropertyName(member);
    const callee = outerExpression(member);
    const call = parentOf(callee);
    const isCalled = call?.type === "CallExpression" && call.callee === callee;
    if (name === "disconnect" && !isCalled) return null;
    if (!isCalled || !CHAINED_METHODS.has(name)) return name;
    value = outerExpression(call);
    if (parentOf(value)?.type === "ExpressionStatement") return name;
  }
}

// The first awaited step on the connected room that can throw out of the function while nothing else holds the room.
function unguardedStep(uses: readonly Use[], owner: Node): ESTree.AwaitExpression | null {
  const own = uses.filter(({ node }) => enclosingFunction(node) === owner);
  const connected = own.find(({ node, member }) => member === "connect" && awaitOf(node) !== null);
  if (connected === undefined) return null;
  const end = Math.min(...uses.map((use) => sharedFrom(use, owner)));
  for (const { node, member } of own) {
    if (node.range[0] <= connected.node.range[1] || member === "connect" || member === "disconnect") continue;
    const step = awaitOf(node);
    if (step !== null && step.range[1] <= end && !isReleased(step, own) && !isHandled(step, uses)) return step;
  }
  return null;
}

// Where other code can first get hold of the room. A function declaration is there from the start of its block.
function sharedFrom({ node, member }: Use, owner: Node): number {
  const user = enclosingFunction(node);
  if (member !== null && (member !== "disconnect" || user === owner)) return Infinity;
  return user !== owner && user?.type === "FunctionDeclaration" ? 0 : node.range[0];
}

// The `await` on the promise of a call such as `room.localParticipant.publishTrack(track)`, alone or inside `Promise.all([...])`.
function awaitOf(room: Node): ESTree.AwaitExpression | null {
  let value = outerExpression(room);
  let isCall = false;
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

// Whether the room was disconnected earlier on every path to the step.
function isReleased(step: Node, own: readonly Use[]): boolean {
  return own.some(({ node, member }) => {
    if (member !== "disconnect" || node.range[0] > step.range[0]) return false;
    let statement = parentOf(node);
    while (statement !== null && statement.type !== "ExpressionStatement") statement = parentOf(statement);
    const block = statement === null ? null : parentOf(statement);
    return block !== null && contains(block, step);
  });
}

// Whether a surrounding `try` mentions the room when the step fails, or goes on after the failure.
function isHandled(step: Node, uses: readonly Use[]): boolean {
  for (let current = parentOf(step); current !== null && current.type !== "Program"; current = parentOf(current)) {
    if (current.type !== "TryStatement" || !contains(current.block, step)) continue;
    const { finalizer, handler } = current;
    const mentions = (part: Node | null) => part !== null && uses.some(({ node }) => contains(part, node));
    if ((handler !== null && !endsFunction(handler.body)) || mentions(handler) || mentions(finalizer)) return true;
  }
  return false;
}

// Unlike `unconditionallyTerminates`, not for `break` and `continue`: after those the function can still hand over the room.
function endsFunction(node: Node): boolean {
  if (node.type === "BlockStatement") return node.body.some(endsFunction);
  if (node.type === "IfStatement") return node.alternate !== null && endsFunction(node.consequent) && endsFunction(node.alternate);
  return node.type === "ReturnStatement" || node.type === "ThrowStatement";
}
