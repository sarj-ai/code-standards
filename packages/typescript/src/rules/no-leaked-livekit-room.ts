/**
 * @fileoverview no-leaked-livekit-room — report a step that can fail after a LiveKit room has connected, while the function
 * that made the room is the only one that can disconnect it.
 *
 * `setMicrophoneEnabled(true)` rejects when the user refuses the microphone. The error leaves the function, the room stays
 * connected, and no other code has a reference to hang up with.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { contains, outerExpression, parentOf, unconditionallyTerminates } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { liveKitExport } from "./_live-kit-export.js";

const NAME = "no-leaked-livekit-room";
/** These return the room, so the result of the call is the room again. */
const CHAINED_METHODS: ReadonlySet<string | null> = new Set(["addListener", "off", "on", "once", "removeListener"]);
/** A call of one of these on the promise, or around it, keeps a rejection away from the `await`. */
const SETTLING_METHODS: ReadonlySet<string | null> = new Set(["allSettled", "catch"]);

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
  const connected = uses.find(({ node, member }) => member === "connect" && enclosingFunction(node) === owner && awaitOf(node) !== null);
  if (connected === undefined) return null;
  const shared = uses.find(({ node, member }) => member === null || (member === "disconnect" && enclosingFunction(node) !== owner));
  const end = shared?.node.range[0] ?? Infinity;
  for (const { node, member } of uses) {
    if (node.range[0] <= connected.node.range[1] || member === "disconnect" || enclosingFunction(node) !== owner) continue;
    const step = awaitOf(node);
    if (step !== null && step.range[1] <= end && !isHandled(step, uses)) return step;
  }
  return null;
}

// The `await` that a rejection of this call would throw from, or null when there is none or the promise is settled first.
function awaitOf(node: Node): ESTree.AwaitExpression | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (current.type === "AwaitExpression") return current;
    if (/Statement$|^VariableDeclaration$/u.test(current.type) || settlesPromise(current)) return null;
  }
  return null;
}

function settlesPromise(node: Node): boolean {
  if (node.type !== "CallExpression" || node.callee.type !== "MemberExpression") return false;
  const name = getPropertyName(node.callee);
  return SETTLING_METHODS.has(name) || (name === "then" && node.arguments.length > 1);
}

// Whether a surrounding `try` mentions the room when the step fails, or goes on after the failure.
function isHandled(step: Node, uses: readonly Use[]): boolean {
  for (let current = parentOf(step); current !== null && current.type !== "Program"; current = parentOf(current)) {
    if (current.type !== "TryStatement" || !contains(current.block, step)) continue;
    const { finalizer, handler } = current;
    const mentions = (part: Node | null) => part !== null && uses.some(({ node }) => contains(part, node));
    if ((handler !== null && !unconditionallyTerminates(handler.body)) || mentions(handler) || mentions(finalizer)) return true;
  }
  return false;
}
