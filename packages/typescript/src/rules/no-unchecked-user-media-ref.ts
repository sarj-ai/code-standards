/**
 * @fileoverview no-unchecked-user-media-ref — report a microphone stream stored in a React ref after `await` without
 * checking that the session is still wanted, when unmount cleanup is what releases that ref.
 *
 * `getUserMedia` can stay pending for as long as the permission prompt is open. If the user stops or leaves before it
 * settles, the effect cleanup has already run against the empty ref, so storing the late stream keeps the microphone
 * live with nothing left to stop it. Comparing a session or attempt token after the `await` and stopping a stale
 * stream's tracks closes the gap.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-unchecked-user-media-ref";
const EFFECT_HOOKS = ["useEffect", "useLayoutEffect"] as const;
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const MAX_CLEANUP_FUNCTIONS = 16;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

/** The first `ref.current = ...` that stores the awaited stream. */
interface Publication {
  readonly ref: TsVariable;
  readonly assignment: ESTree.AssignmentExpression;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Check that a microphone stream is still wanted before storing it in a ref that unmount cleanup releases",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noUncheckedUserMediaRef:
        "This stream is stored in `{{ref}}.current` after `await getUserMedia(...)` without checking that the session is still current. If the user stops or the component unmounts while permission is pending, the cleanup has already run and the late stream keeps the microphone on. Compare a session or attempt token after the `await` and stop the late stream's tracks when it is stale.",
    },
  },
  createOnce(context) {
    let acquisitions: ESTree.AwaitExpression[] = [];
    let calls: ESTree.CallExpression[] = [];
    let checks: Node[] = [];
    const collectCheck = (node: Node) => {
      checks.push(node);
    };
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        acquisitions = [];
        calls = [];
        checks = [];
        return source.text.includes("getUserMedia") && !isTestFile(file) && !isGeneratedFile(file, source.text) &&
          importsReactValue(source);
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression") return;
        calls.push(node);
        const awaited = parentOf(outerExpression(node));
        if (awaited?.type === "AwaitExpression" && isGetUserMedia(context.sourceCode, node)) acquisitions.push(awaited);
      },
      IfStatement: collectCheck,
      ConditionalExpression: collectCheck,
      LogicalExpression: collectCheck,
      SwitchStatement: collectCheck,
      "Program:exit"() {
        const source = context.sourceCode;
        for (const awaited of acquisitions) {
          const acquirer = enclosingFunction(awaited);
          if (acquirer === null) continue;
          const published = publication(source, awaited, acquirer);
          if (published === null) continue;
          const checked = checks.some((check) =>
            check.range[0] >= awaited.range[1] && check.range[0] < published.assignment.range[0] &&
            enclosingFunction(check) === acquirer);
          if (checked || !releasedOnUnmount(source, published.ref, calls)) continue;
          const call = unwrapExpression(awaited.argument);
          context.report({ node: call, messageId: "noUncheckedUserMediaRef", data: { ref: published.ref.name } });
        }
      },
    };
  },
});

/** `navigator.mediaDevices.getUserMedia(...)` (or `window|globalThis|self.navigator...`) on unshadowed globals. */
function isGetUserMedia(source: SourceCode, node: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(node.callee);
  if (node.optional || callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== "getUserMedia") {
    return false;
  }
  const devices = unwrapExpression(callee.object);
  if (devices.type !== "MemberExpression" || devices.optional || getPropertyName(devices) !== "mediaDevices") return false;
  return isGlobalNavigator(source, unwrapExpression(devices.object));
}

function isGlobalNavigator(source: SourceCode, node: Node): boolean {
  if (node.type === "Identifier") {
    return node.name === "navigator" && !findVariable(source.getScope(node), "navigator")?.defs.length;
  }
  if (node.type !== "MemberExpression" || node.optional || getPropertyName(node) !== "navigator") return false;
  const receiver = unwrapExpression(node.object);
  return receiver.type === "Identifier" && GLOBAL_RECEIVERS.has(receiver.name) &&
    !findVariable(source.getScope(receiver), receiver.name)?.defs.length;
}

/** `ref.current = await ...` directly, or the first store of the variable that receives the stream. */
function publication(source: SourceCode, awaited: ESTree.AwaitExpression, acquirer: FunctionNode): Publication | null {
  const value = outerExpression(awaited);
  const parent = parentOf(value);
  if (parent?.type === "AssignmentExpression" && parent.operator === "=" && parent.right === value) {
    const ref = refOfCurrent(source, parent.left);
    if (ref !== null) return { ref, assignment: parent };
  }
  const stream = receivingVariable(source, awaited);
  return stream === null ? null : firstPublication(source, stream, awaited, acquirer);
}

/** The local variable that `const stream = await ...` or `stream = await ...` stores the stream in. */
function receivingVariable(source: SourceCode, awaited: ESTree.AwaitExpression): TsVariable | null {
  const value = outerExpression(awaited);
  const parent = parentOf(value);
  if (parent?.type === "VariableDeclarator" && parent.init === value && parent.id.type === "Identifier") {
    return (source.getDeclaredVariables(parent) as TsVariable[])[0] ?? null;
  }
  if (parent?.type === "AssignmentExpression" && parent.operator === "=" && parent.right === value &&
    parent.left.type === "Identifier") {
    return findVariable(source.getScope(parent.left), parent.left.name);
  }
  return null;
}

/** The earliest `ref.current = <expression reading the stream>` after the `await` in the same function. */
function firstPublication(
  source: SourceCode,
  stream: TsVariable,
  awaited: ESTree.AwaitExpression,
  acquirer: FunctionNode,
): Publication | null {
  let first: Publication | null = null;
  for (const reference of stream.references) {
    const read = reference.identifier;
    if (reference.isWrite() || read.range[0] < awaited.range[1] || enclosingFunction(read) !== acquirer) continue;
    const assignment = assignmentStoring(read);
    const ref = assignment === null ? null : refOfCurrent(source, assignment.left);
    if (assignment === null || ref === null) continue;
    if (first === null || assignment.range[0] < first.assignment.range[0]) first = { ref, assignment };
  }
  return first;
}

/** The assignment whose right side contains this read, without crossing a statement or function boundary. */
function assignmentStoring(read: Node): ESTree.AssignmentExpression | null {
  let child: Node = read;
  for (let current = parentOf(read); current !== null; child = current, current = parentOf(current)) {
    if (current.type === "AssignmentExpression") {
      return current.operator === "=" && current.right === child ? current : null;
    }
    if (current.type.endsWith("Statement") || current.type.endsWith("Declaration") ||
      current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") return null;
  }
  return null;
}

/** `name.current` where `name` is a stable `useRef` binding. */
function refOfCurrent(source: SourceCode, target: Node): TsVariable | null {
  const member = unwrapExpression(target);
  if (member.type !== "MemberExpression" || member.computed || getPropertyName(member) !== "current") return null;
  const object = unwrapExpression(member.object);
  if (object.type !== "Identifier") return null;
  const initializer = stableConstInitializer(source, object);
  if (initializer === null) return null;
  const init = unwrapExpression(initializer.value);
  return init.type === "CallExpression" && reactHook(source, init.callee, "useRef") ? initializer.variable : null;
}

/** An effect in the ref's component returns a cleanup that reads the ref and stops tracks, directly or through local functions. */
function releasedOnUnmount(source: SourceCode, ref: TsVariable, calls: readonly ESTree.CallExpression[]): boolean {
  const declaration = ref.defs[0]?.node;
  const component = declaration === undefined ? null : enclosingFunction(declaration);
  if (component === null) return false;
  return calls.some((call) => {
    if (enclosingFunction(call) !== component || !EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) {
      return false;
    }
    const callback = call.arguments[0] === undefined ? null : unwrapExpression(call.arguments[0]);
    if (callback?.type !== "ArrowFunctionExpression" && callback?.type !== "FunctionExpression") return false;
    const cleanups = returnedValues(callback).map((value) => localFunction(source, value));
    return cleanups.some((cleanup) => cleanup !== null && releasesRef(source, cleanup, ref, calls));
  });
}

function returnedValues(callback: FunctionNode): Node[] {
  if (callback.type === "ArrowFunctionExpression" && callback.expression) return [callback.body];
  const values: Node[] = [];
  for (const statement of (callback.body as ESTree.BlockStatement).body) {
    if (statement.type === "ReturnStatement" && statement.argument !== null) values.push(statement.argument);
  }
  return values;
}

/** A function expression, or a local function, const function or `useCallback(fn)` binding named by an identifier. */
function localFunction(source: SourceCode, input: Node): FunctionNode | null {
  const value = unwrapExpression(input);
  if (value.type === "ArrowFunctionExpression" || value.type === "FunctionExpression") return value;
  if (value.type !== "Identifier") return null;
  const declared = stableFunctionDeclaration(source, value);
  if (declared !== null) return declared;
  const initializer = stableConstInitializer(source, value);
  let init = initializer === null ? null : unwrapExpression(initializer.value);
  if (init?.type === "CallExpression" && reactHook(source, init.callee, "useCallback") && init.arguments[0] !== undefined) {
    init = unwrapExpression(init.arguments[0]);
  }
  return init?.type === "ArrowFunctionExpression" || init?.type === "FunctionExpression" ? init : null;
}

/** The cleanup, with the local functions it calls, reads `ref.current` and calls `getTracks()`. */
function releasesRef(
  source: SourceCode,
  cleanup: FunctionNode,
  ref: TsVariable,
  calls: readonly ESTree.CallExpression[],
): boolean {
  const closure = cleanupClosure(source, cleanup, calls);
  const within = (node: Node) => closure.some((fn) => contains(fn, node));
  return ref.references.some((reference) => isCurrentRead(reference.identifier) && within(reference.identifier)) &&
    calls.some((call) => isGetTracks(call) && within(call));
}

/** The cleanup and the local functions it calls, transitively, up to a fixed bound. */
function cleanupClosure(source: SourceCode, cleanup: FunctionNode, calls: readonly ESTree.CallExpression[]): FunctionNode[] {
  const closure = [cleanup];
  for (const current of closure) {
    for (const call of calls) {
      const callee = unwrapExpression(call.callee);
      const local = callee.type === "Identifier" && contains(current, call) ? localFunction(source, callee) : null;
      if (local !== null && !closure.includes(local) && closure.length < MAX_CLEANUP_FUNCTIONS) closure.push(local);
    }
  }
  return closure;
}

function isGetTracks(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  return callee.type === "MemberExpression" && getPropertyName(callee) === "getTracks";
}

function isCurrentRead(identifier: Node): boolean {
  const member = parentOf(outerExpression(identifier));
  return member?.type === "MemberExpression" && !member.computed && getPropertyName(member) === "current";
}

function contains(outer: Node, inner: Node): boolean {
  return outer.range[0] <= inner.range[0] && inner.range[1] <= outer.range[1];
}
