/**
 * @fileoverview no-unconfirmed-mute-state — report a mute, camera or screen share button that changes although LiveKit's
 * answer is ignored.
 *
 * `setMicrophoneEnabled` rejects when the browser refuses the device. The button then says the opposite of what the
 * microphone does, and stays that way.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { calleeName, createLogMatcher } from "../utils/logging.js";
import { behindConstants, enclosingFunction, stableFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { isProductCode } from "./_server-reads.js";

const NAME = "no-unconfirmed-mute-state";
interface Device {
  readonly name: string;
  /** Names of state that says whether the device is on. */
  readonly state: RegExp;
}

const DEVICES: ReadonlyMap<string | null, Device> = new Map([
  ["setCameraEnabled", { name: "camera", state: /cam|video/iu }],
  ["setMicrophoneEnabled", { name: "microphone", state: /audio|mic|mute|voice/iu }],
  ["setScreenShareEnabled", { name: "screen share", state: /screen|shar/iu }],
]);
const SETTER = /^set[A-Z]/u;
// `logError`, `logged("mute")`, `reportError`, but not `reportAndRevert`.
const LOG_HELPER = /^(?:(?:capture|log|report|warn)(?:\w*(?:Error|Exception|Failure|Warning))?|logged|ignore|noop|swallow)$/u;
const LOGS = createLogMatcher();

interface Switching {
  readonly call: ESTree.CallExpression;
  /** The statement that switches the device, and whether the function waits there for the answer. */
  readonly statement: Node;
  readonly isAwaited: boolean;
  /** Whether a refusal is dropped on the promise itself, so that the code after `await` runs anyway. */
  readonly isSwallowed: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Change a mute button only after LiveKit has changed the microphone", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noUnconfirmedMuteState:
        "This changes what the user sees whatever `{{method}}` answers, so it can say the opposite of what the {{device}} does. Show `localParticipant.{{actual}}` instead, and read it again after the answer and when the room publishes, unpublishes, mutes or unmutes a track. In React, `useLocalParticipant()` does that.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        if (!/set(?:Camera|Microphone|ScreenShare)Enabled/u.test(context.sourceCode.text) || !isProductCode(context)) return false;
      },
      CallExpression(node): void {
        const method = liveKitSwitch(node);
        const device = DEVICES.get(method);
        if (method === null || device === undefined) return;
        const actual = method.replace("set", "is");
        const switching = uncheckedSwitching(node, context.sourceCode);
        if (switching === null || isReadLater(node, actual, context.sourceCode)) return;
        const claim = earlyClaim(switching, device, context.sourceCode);
        if (claim !== null) context.report({ node: claim, messageId: "noUnconfirmedMuteState", data: { actual, device: device.name, method } });
      },
    };
  },
});

// The method of `room.localParticipant.setMicrophoneEnabled(...)` or `localParticipant.setMicrophoneEnabled(...)`.
function liveKitSwitch(call: ESTree.CallExpression): string | null {
  const callee = unwrapChain(call.callee);
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  return DEVICES.has(method) && calleeName(unwrapChain(callee.object)) === "localParticipant" ? method : null;
}

// Whether the same function goes on to read what the device really does.
function isReadLater(call: Node, actual: string, source: SourceCode): boolean {
  const end = enclosingFunction(call)?.range[1] ?? call.range[1];
  return source.text.slice(call.range[1], end).includes(actual);
}

function uncheckedSwitching(call: ESTree.CallExpression, source: SourceCode): Switching | null {
  let isAwaited = false;
  let isSwallowed = false;
  let value: Node = call;
  for (let parent = parentOf(value); parent !== null; [value, parent] = [parent, parentOf(parent)]) {
    if (parent.type === "ExpressionStatement") {
      const switching = { call, isAwaited, isSwallowed, statement: parent };
      return isAwaited && !isSwallowed && isCaught(parent, source) ? null : switching;
    }
    if (parent.type === "AwaitExpression") isAwaited = true;
    else if (parent.type === "CallExpression" && parent.callee === value) {
      if (!dropsRefusal(parent, source)) return null;
      isSwallowed ||= calleeName(parent.callee) === "catch";
    } else if (parent.type === "CallExpression" ? !parent.arguments.every((argument) => argument === value || isLabel(argument)) : !isTransparent(parent, value)) return null;
  }
  return null;
}

function isTransparent(parent: Node, value: Node): boolean {
  return unwrapChain(parent) === unwrapChain(value) || (parent.type === "UnaryExpression" && parent.operator === "void") ||
    (parent.type === "MemberExpression" && parent.object === value);
}

// `fireAndForget(promise, "mute")` can't put the button back.
function isLabel(argument: Node): boolean {
  return argument.type === "Literal" || argument.type === "TemplateLiteral";
}

function dropsRefusal(step: ESTree.CallExpression, source: SourceCode): boolean {
  const name = calleeName(step.callee);
  const isSettling = name === "catch" || name === "finally";
  return isSettling && step.arguments.every((handler) => isQuiet(handler, source));
}

// Whether a surrounding `catch` or `finally` does more than log.
function isCaught(statement: Node, source: SourceCode): boolean {
  const owner = enclosingFunction(statement);
  for (let node = statement, parent = parentOf(node); parent !== null && parent !== owner; [node, parent] = [parent, parentOf(parent)]) {
    if (parent.type !== "TryStatement" || parent.block !== node) continue;
    if ([parent.handler?.body, parent.finalizer].some((part) => part != null && !isQuietBody(part, source))) return true;
  }
  return false;
}

function isQuiet(handler: Node, source: SourceCode): boolean {
  const fn = stableFunction(source, handler);
  if (fn !== null) return fn.body !== null && isQuietBody(fn.body, source);
  const named = unwrapChain(handler);
  return isLogging(named) || (named.type === "MemberExpression" && LOGS.isLoggerReceiver(named.object));
}

function isQuietBody(body: Node, source: SourceCode): boolean {
  if (body.type === "BlockStatement") return body.body.every((statement) => isQuietBody(statement, source));
  if (body.type === "ReturnStatement") return body.argument === null;
  const value = unwrapChain(body.type === "ExpressionStatement" ? body.expression : body);
  if (value.type === "UnaryExpression" && value.operator === "void") return isQuietBody(value.argument, source);
  return value.type === "Identifier" || value.type === "Literal" || (value.type === "CallExpression" && (LOGS.isLoggingCall(value) || isLogging(value)));
}

function isLogging(node: Node): boolean {
  return LOG_HELPER.test(calleeName(node.type === "CallExpression" ? node.callee : node) ?? "");
}

// The state update that runs before the answer is known, or whatever the answer is.
function earlyClaim({ call, isAwaited, isSwallowed, statement }: Switching, device: Device, source: SourceCode): Node | null {
  const [wanted] = call.arguments;
  const names = wanted === undefined ? new Set<string>() : flagNames(wanted, source);
  if (names.size === 0) return null;
  const owner = enclosingFunction(statement);
  for (let node = statement, parent = parentOf(node); parent !== null && node !== owner; [node, parent] = [parent, parentOf(parent)]) {
    const body: readonly Node[] = parent.type === "BlockStatement" ? parent.body : parent.type === "SwitchCase" ? parent.consequent : [];
    const early = isAwaited && !isSwallowed ? body.slice(0, body.indexOf(node)) : body;
    const claim = early.find((sibling) => sibling !== node && showsFlag(sibling, names, device, source));
    if (claim !== undefined) return claim;
  }
  return null;
}

// `next` and `muted` for `setMicrophoneEnabled(!next)` after `const next = !muted`.
function flagNames(wanted: Node, source: SourceCode): ReadonlySet<string> {
  const flag = flagOf(wanted);
  if (flag === null) return new Set();
  const origin = flagOf(behindConstants(flag, source));
  return new Set(origin === null ? [flag.name] : [flag.name, origin.name]);
}

function flagOf(node: Node): Identifier | null {
  let value = unwrapChain(node);
  while (value.type === "UnaryExpression" && value.operator === "!") value = unwrapChain(value.argument);
  return value.type === "Identifier" ? value : null;
}

// `setMuted(next)`, `setMuted((value) => !value)`, `setCall({ muted: next })` or `dispatch({ type: "mute", muted: next })`.
function showsFlag(statement: Node, names: ReadonlySet<string>, device: Device, source: SourceCode): boolean {
  const call = statement.type === "ExpressionStatement" ? unwrapChain(statement.expression) : null;
  const callee = call?.type === "CallExpression" ? unwrapChain(call.callee) : null;
  const [argument, ...others] = call?.type === "CallExpression" ? call.arguments : [];
  if (callee?.type !== "Identifier" || argument === undefined || others.length > 0 || (callee.name !== "dispatch" && !SETTER.test(callee.name)) || isOptimistic(callee, source)) return false;
  let value = unwrapChain(argument);
  if (isFunction(value)) {
    if ([...names].some((name) => callee.name.toLowerCase() === `set${name.toLowerCase()}`)) return true;
    if (value.body === null) return false;
    value = unwrapChain(value.body);
  }
  if (value.type !== "ObjectExpression") return device.state.test(callee.name) && names.has(flagOf(value)?.name ?? "");
  return value.properties.some((entry) => entry.type === "Property" && device.state.test(getPropertyName(entry) ?? "") && names.has(flagOf(entry.value)?.name ?? ""));
}

// React puts the value of `useOptimistic` back by itself.
function isOptimistic(setter: Identifier, source: SourceCode): boolean {
  const declarator = findVariable(source.getScope(setter), setter.name)?.defs[0]?.node;
  const init = declarator?.type === "VariableDeclarator" && declarator.init !== null ? unwrapChain(declarator.init) : null;
  return init?.type === "CallExpression" && calleeName(init.callee) === "useOptimistic";
}
