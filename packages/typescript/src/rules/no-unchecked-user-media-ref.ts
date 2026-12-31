/**
 * @fileoverview no-unchecked-user-media-ref — report a media stream, LiveKit track or LiveKit room stored in a React
 * ref after `await` without checking that the session is still wanted, when unmount cleanup is what releases that ref.
 *
 * If the user stops or leaves during the `await`, the cleanup has already run against the empty ref, and nothing is left
 * to close the late resource. Only a condition that can observe a cancellation counts as a check: testing the awaited
 * value, as in `if (!response.ok)`, does not.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachOwnAstChild, isWrittenOrDeleted, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";

const NAME = "no-unchecked-user-media-ref";
const EFFECT_HOOKS = ["useEffect", "useLayoutEffect"] as const;
const FUNCTION_HOOKS = ["useCallback", "useRef"] as const;
const LIVEKIT = "livekit-client";
const MEDIA_SOURCE = /getUserMedia|getDisplayMedia|livekit-client/u;
const MEDIA_REQUEST = /^(?:(?:window|globalThis|self)\.)?navigator\.mediaDevices\.get(?:User|Display)Media$/u;
const TRACK_FACTORIES: ReadonlySet<string | null> = new Set(["createLocalAudioTrack", "createLocalVideoTrack", "createLocalTracks"]);
const RELEASE_METHODS: ReadonlySet<string | null> = new Set(["getTracks", "stop", "disconnect"]);
const MAX_CLEANUP_FUNCTIONS = 16;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;

/** The nodes of one file that the program-exit pass compares. */
interface Scan {
  readonly source: SourceCode;
  readonly acquisitions: Acquisition[];
  readonly awaits: ESTree.AwaitExpression[];
  readonly calls: ESTree.CallExpression[];
  readonly checks: { readonly node: Node; readonly test: Node }[];
  readonly returns: ESTree.ReturnStatement[];
  readonly tries: ESTree.TryStatement[];
}

/** The `ref.current = ...` that stores the resource, and the local variable that held it before. */
interface Publication {
  readonly ref: TsVariable;
  readonly receiver: TsVariable | null;
  readonly isRoom: boolean;
  readonly assignment: ESTree.AssignmentExpression;
}

/** A resource that must be released: the `await` that yields it, or `new Room(...)`. */
interface Acquisition {
  readonly value: ESTree.AwaitExpression | ESTree.NewExpression;
  readonly kind: "room" | "stream" | "track";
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
        "This {{kind}} is stored in `{{ref}}.current` after an `await` without checking that the session is still current. If the user stops or the component unmounts during the `await`, the cleanup has already run and nothing closes the late {{kind}}. Check a session token after the last `await`, before creating or storing the {{kind}}. When it is stale, stop the track or stream, or `disconnect()` the room, and return. Store a track before awaiting `publishTrack`.",
    },
  },
  createOnce(context) {
    let scan!: Scan;
    const check = (node: Node & { readonly test: Node }) => void scan.checks.push({ node, test: node.test });
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        scan = { source, acquisitions: [], awaits: [], calls: [], checks: [], returns: [], tries: [] };
        return MEDIA_SOURCE.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text) && importsReactValue(source);
      },
      AwaitExpression(node) {
        scan.awaits.push(node);
        const call = unwrapExpression(node.argument);
        if (call.type !== "CallExpression") return;
        if (isMediaRequest(scan.source, call)) scan.acquisitions.push({ value: node, kind: "stream" });
        else if (TRACK_FACTORIES.has(liveKitExport(scan.source, call.callee))) scan.acquisitions.push({ value: node, kind: "track" });
      },
      NewExpression(node) {
        if (liveKitExport(scan.source, node.callee) === "Room") scan.acquisitions.push({ value: node, kind: "room" });
      },
      CallExpression: (node) => void scan.calls.push(node),
      ReturnStatement: (node) => void scan.returns.push(node),
      TryStatement: (node) => void scan.tries.push(node),
      IfStatement: check, ConditionalExpression: check, WhileStatement: check, DoWhileStatement: check,
      ForStatement: (node) => void (node.test !== null && scan.checks.push({ node, test: node.test })),
      SwitchStatement: (node) => void scan.checks.push({ node, test: node.discriminant }),
      LogicalExpression(node) {
        if (node.operator !== "??") scan.checks.push({ node, test: node.left });
      },
      "Program:exit"() {
        const { acquisitions, awaits, source, tries } = scan;
        for (const { value, kind } of acquisitions) {
          const acquirer = enclosingFunction(value);
          if (acquirer === null) continue;
          const published = publication(source, value, acquirer);
          if (published === null) continue;
          const { assignment, receiver, ref } = published;
          const pending = awaits.filter((node) => enclosingFunction(node) === acquirer &&
            node.range[1] <= assignment.range[1] && reaches(node, assignment));
          const last = value.type === "AwaitExpression" && isHeldElsewhere(receiver, acquirer) ? value : pending.at(-1);
          if (last === undefined) continue;
          const cancellation = { acquirer, last, source, stored: [] };
          if (pending.some((node) => (kind === "room" || node.range[1] >= value.range[1]) &&
            takesCancellation(scan, cancellation, node.argument)) || isGuarded(scan, cancellation, published) ||
            tries.some((attempt) => releasesFinally(scan, attempt, published)) || !releasedOnUnmount(scan, ref)) continue;
          const node = value.type === "AwaitExpression" ? unwrapExpression(value.argument) : value;
          context.report({ node, messageId: "noUncheckedUserMediaRef", data: { kind, ref: ref.name } });
        }
      },
    };
  },
});

/** `navigator.mediaDevices.getUserMedia|getDisplayMedia(...)` (or `window|globalThis|self.navigator...`) on unshadowed globals. */
function isMediaRequest(source: SourceCode, node: ESTree.CallExpression): boolean {
  const path: (string | null)[] = [];
  let object = unwrapExpression(node.callee);
  for (; object.type === "MemberExpression" && !object.optional; object = unwrapExpression(object.object)) path.unshift(getPropertyName(object));
  return object.type === "Identifier" && !node.optional && !findVariable(source.getScope(object), object.name)?.defs.length &&
    MEDIA_REQUEST.test([object.name, ...path].join("."));
}

/** The `livekit-client` export a callee names, through a static import or a binding of `await import("livekit-client")`. */
function liveKitExport(source: SourceCode, input: Node): string | null {
  const callee = unwrapExpression(input);
  const root = callee.type === "MemberExpression" ? unwrapExpression(callee.object) : callee;
  if (root.type !== "Identifier") return null;
  const binding = importBinding(source, root);
  if (binding?.source === LIVEKIT) return binding.imported === "*" ? getPropertyName(callee) : binding.imported;
  const declaration = findVariable(source.getScope(root), root.name)?.defs[0]?.node;
  if (declaration?.type !== "VariableDeclarator" || declaration.init?.type !== "AwaitExpression") return null;
  const loaded = declaration.init.argument;
  if (loaded.type !== "ImportExpression" || loaded.source.type !== "Literal" || loaded.source.value !== LIVEKIT) return null;
  if (declaration.id.type !== "ObjectPattern") return getPropertyName(callee);
  const property = declaration.id.properties.find((entry) => entry.type === "Property" && entry.value.type === "Identifier" && entry.value.name === root.name);
  return property === undefined ? null : getPropertyName(property);
}

/** Whether a check, or a call that throws, before the store can stop a cancelled start, or a check after it closes the resource. */
function isGuarded(scan: Scan, cancellation: Cancellation, published: Publication): boolean {
  const { acquirer, last, source } = cancellation;
  const { assignment, receiver, ref } = published;
  return scan.checks.some(({ node, test }) => {
    const owner = enclosingFunction(node);
    if (owner === acquirer && test.range[0] < assignment.range[1]) {
      return test.range[1] >= last.range[1] && reaches(node, assignment) && observesCancellation(cancellation, test);
    }
    const isLater = contains(acquirer, node) ? node.range[0] > assignment.range[1] : scan.calls.some((call) =>
      enclosingFunction(call) === owner && call.range[1] <= node.range[0] && localFunction(source, call.callee) === acquirer);
    return isLater && !isInCatch(node) && closesLate(scan, node, published) &&
      observesCancellation({ ...cancellation, isStrict: owner !== acquirer, stored: [ref, receiver] }, test);
  }) || scan.calls.some((call) => enclosingFunction(call) === acquirer && call.range[0] >= last.range[0] && throwsWhenCancelled(cancellation, call));
}

/** The late check releases the resource, or it ends the function after handling the resource or before the room connects. */
function closesLate(scan: Scan, check: Node, { assignment, isRoom, receiver, ref }: Publication): boolean {
  const acquirer = enclosingFunction(assignment);
  if (enclosingFunction(check) !== acquirer) return releases(scan, check, [ref, receiver]);
  const exits = containsThrow(check) || scan.returns.some((node) => contains(check, node));
  return releases(scan, check) || exits && (touches(check, [ref, receiver]) || isRoom && !scan.awaits.some((node) =>
    enclosingFunction(node) === acquirer && node.range[0] > assignment.range[1] && node.range[1] < check.range[0]));
}

/** Whether the `finally` of a `try` that runs right after the store, or around it, always releases the resource. */
function releasesFinally(scan: Scan, attempt: ESTree.TryStatement, { assignment, receiver, ref }: Publication): boolean {
  const owner = enclosingFunction(assignment);
  const leaves = [...scan.awaits, ...scan.returns].some((exit) => enclosingFunction(exit) === owner &&
    exit.range[0] > assignment.range[1] && exit.range[1] < attempt.range[0]);
  const covers = contains(attempt.block, assignment) ||
    attempt.range[0] > assignment.range[1] && contains(attempt.parent, assignment) && !leaves;
  return covers && attempt.finalizer?.body.some((statement) => statement.type !== "IfStatement" &&
    (releases(scan, statement, [ref]) || touches(statement, [receiver]))) === true;
}

function touches(code: Node, variables: readonly (TsVariable | null)[]): boolean {
  return variables.some((variable) => variable?.references.some(({ identifier }) => contains(code, identifier)));
}

/** Whether control can pass from `node` to the later `target`: not from another branch, nor one that always exits. */
function reaches(node: Node, target: Node): boolean {
  if (contains(node, target)) return true;
  for (let child = node, parent = parentOf(node); parent !== null; child = parent, parent = parentOf(parent)) {
    if (unconditionallyTerminates(child)) return false;
    if (contains(parent, target)) return parent.type !== "IfStatement" || child === parent.test;
  }
  return true;
}

/** Whether a cleanup function or an error handler also reads the variable, so it can release the resource before the store. */
function isHeldElsewhere(receiver: TsVariable | null, acquirer: FunctionNode): boolean {
  return receiver?.references.some(({ identifier }) => enclosingFunction(identifier) !== acquirer || isInCatch(identifier)) === true;
}

function isInCatch(node: Node): boolean {
  const parent = parentOf(node);
  return parent !== null && (parent.type === "CatchClause" || isInCatch(parent));
}

/**
 * An `await` that is a race, or is handed an abort signal, its controller or a function that observes a cancellation, may
 * end early, so the code after it is not a late start. A handler that releases the resource is no such function.
 */
function takesCancellation(scan: Scan, state: Cancellation, node: Node): boolean {
  const parent = parentOf(node);
  const isHanded = parent?.type === "Property" || parent?.type === "CallExpression" && parent.callee !== node;
  const local = isHanded ? localFunction(scan.source, node) : null;
  if (local !== null && !releases(scan, local) && observesCancellation({ ...state, isStrict: true }, local)) return true;
  if (node.type === "Property") return takesCancellation(scan, state, node.value);
  if (node.type === "MemberExpression" && node.object.type === "Identifier") return takesCancellation(scan, state, node.property);
  if (node.type !== "Identifier") return forEachOwnAstChild(node, (child) => takesCancellation(scan, state, child));
  const value = stableConstInitializer(scan.source, node)?.value;
  return value === undefined ? /^race$|signal$|^AbortController$|cancell?able/iu.test(node.name)
    : takesCancellation(scan, state, value);
}

interface Cancellation {
  readonly acquirer: FunctionNode;
  /** The last `await` before the store: a value computed before it is an old snapshot. */
  readonly last: ESTree.AwaitExpression;
  readonly source: SourceCode;
  /** The ref and variable that hold the stored resource: after the store they prove nothing. */
  readonly stored: readonly (TsVariable | null)[];
  /** In a local function that is given an awaited value, and in another function, only a certain cancellation read counts. */
  readonly isStrict?: boolean;
}

/**
 * Whether a condition may read something that a stop, an unmount or a newer start changes. A test of an awaited value,
 * a constant, a global or a render-time value can't. When unsure, as with an imported helper, the answer is yes.
 */
function observesCancellation(state: Cancellation, input: Node, seen: Set<Node> = new Set()): boolean {
  const { last, source } = state;
  const node = unwrapExpression(input);
  if (seen.has(node)) return false;
  seen.add(node);
  const recurse = (child: Node) => observesCancellation(state, child, seen);
  switch (node.type) {
    case "Identifier": {
      const variable = findVariable(source.getScope(node), node.name);
      return variable !== null && (changesElsewhere(variable, state.acquirer) || variable.references.some(({ writeExpr }) =>
        writeExpr != null && writeExpr.range[1] >= last.range[1] && recurse(writeExpr)));
    }
    case "MemberExpression":
    case "CallExpression":
      return accessObserves(state, node, recurse, seen);
    case "AwaitExpression": {
      const call = unwrapExpression(node.argument);
      const local = call.type === "CallExpression" ? localFunction(source, call.callee) : null;
      return local !== null && recurse(local);
    }
    default:
      return forEachOwnAstChild(node, recurse);
  }
}

/**
 * A ref, an `aborted` flag and a local function are read. Any other property or function may show a cancellation, unless
 * it is a global or the just stored resource, or it belongs to an awaited value or is given one.
 */
function accessObserves(
  state: Cancellation,
  node: ESTree.CallExpression | ESTree.MemberExpression,
  recurse: (child: Node) => boolean,
  seen: Set<Node>,
): boolean {
  const { last, source, stored } = state;
  const args = node.type === "CallExpression" ? node.arguments : [];
  if (args.some(recurse)) return true;
  const callee = node.type === "CallExpression" ? unwrapExpression(node.callee) : node;
  const local = node.type === "CallExpression" ? localFunction(source, callee) : null;
  const isGivenAwaited = args.some((argument) => isAwaited(source, argument));
  if (local !== null) return observesCancellation({ ...state, isStrict: state.isStrict || isGivenAwaited }, local, seen);
  const root = callee.type === "MemberExpression" ? unwrapExpression(callee.object) : callee;
  if (root.type !== "Identifier") return recurse(root);
  const variable = findVariable(source.getScope(root), root.name);
  if (!variable?.defs.length || stored.includes(variable)) return false;
  if (recurse(root) || /^(?:aborted|current)$/u.test(getPropertyName(callee) ?? "")) return true;
  return !state.isStrict && contains(variable.scope.block, last) && !isGivenAwaited && !isAwaited(source, root);
}

/** Whether another function, or a newer run of this one, can reassign the variable. */
function changesElsewhere(variable: TsVariable, acquirer: FunctionNode): boolean {
  return variable.references.some((reference) => reference.isWrite() && reference.init !== true &&
    [reference.identifier, variable.defs[0]?.name].some((site) => site !== undefined && enclosingFunction(site) !== acquirer));
}

/** Whether an expression contains an `await` or reads a variable that was given an awaited value. */
function isAwaited(source: SourceCode, node: Node, seen: Set<TsVariable> = new Set()): boolean {
  if (node.type === "AwaitExpression") return node.argument.type !== "ImportExpression";
  if (node.type === "MemberExpression") return isAwaited(source, node.object, seen);
  if (node.type !== "Identifier") return forEachOwnAstChild(node, (child) => isAwaited(source, child, seen));
  const variable = findVariable(source.getScope(node), node.name);
  if (variable === null || seen.has(variable)) return false;
  seen.add(variable);
  return variable.references.some((reference) => reference.writeExpr != null && isAwaited(source, reference.writeExpr, seen));
}

/** `signal.throwIfAborted()` or `assertCurrent(attempt)`, or a local function that throws after observing a cancellation. */
function throwsWhenCancelled(state: Cancellation, call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  const name = callee.type === "Identifier" ? callee.name : getPropertyName(callee);
  const local = localFunction(state.source, callee);
  return (local === null ? /^(?:throwIf|assert|invariant)/u.test(name ?? "") : containsThrow(local)) && observesCancellation(state, call);
}

function containsThrow(node: Node): boolean {
  return node.type === "ThrowStatement" || forEachOwnAstChild(node, containsThrow);
}

/** `ref.current = <resource>` directly, or a store of the variable that receives the resource, in the same function. */
function publication(source: SourceCode, resource: Acquisition["value"], acquirer: FunctionNode): Publication | null {
  const isRoom = resource.type === "NewExpression";
  const value = carrier(resource);
  const parent = parentOf(value);
  const direct = storeOf(source, value);
  if (direct !== null) return { ...direct, isRoom, receiver: null };
  const target = parent?.type === "VariableDeclarator" ? parent.id : parent?.type === "AssignmentExpression" ? parent.left : null;
  const receiver = target?.type === "Identifier" ? findVariable(source.getScope(target), target.name) : null;
  for (const { identifier } of receiver?.references ?? []) {
    const isLocal = enclosingFunction(identifier) === acquirer;
    const store = isLocal ? storeOf(source, identifier) : null;
    if (store !== null) return { ...store, isRoom, receiver };
  }
  return null;
}

/** The whole expression that yields the resource: `early ?? (await create())` or a conditional with it in a branch. */
function carrier(resource: Node): Node {
  const value = outerExpression(resource);
  const parent = parentOf(value);
  return parent?.type === "LogicalExpression" || parent?.type === "ConditionalExpression" && parent.test !== value ? carrier(parent) : value;
}

/** The `ref.current = ...` whose right side contains this value itself, not a property of it, outside any nested function. */
function storeOf(source: SourceCode, value: Node): Pick<Publication, "assignment" | "ref"> | null {
  let current = parentOf(outerExpression(value));
  if (current?.type === "MemberExpression") return null;
  while (current !== null && !/Assignment|Function/u.test(current.type)) current = parentOf(current);
  if (current?.type !== "AssignmentExpression") return null;
  const ref = refOfCurrent(source, current.left);
  return ref === null ? null : { ref, assignment: current };
}

/** `name.current` where `name` is a stable `useRef` binding. */
function refOfCurrent(source: SourceCode, target: Node): TsVariable | null {
  const member = unwrapExpression(target);
  if (member.type !== "MemberExpression" || getPropertyName(member) !== "current") return null;
  const object = unwrapExpression(member.object);
  if (object.type !== "Identifier") return null;
  const initializer = stableConstInitializer(source, object);
  if (initializer === null) return null;
  const init = unwrapExpression(initializer.value);
  return init.type === "CallExpression" && reactHook(source, init.callee, "useRef") ? initializer.variable : null;
}

/** An effect in the ref's component returns a cleanup that reads the ref and releases it, directly or through local functions. */
function releasedOnUnmount(scan: Scan, ref: TsVariable): boolean {
  const { calls, returns, source } = scan;
  return calls.some((call) => {
    const effect = call.arguments[0] === undefined ? null : localFunction(source, call.arguments[0]);
    if (effect === null || !EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) return false;
    const returned = [effect.body, ...returns.filter((node) => enclosingFunction(node) === effect).map((node) => node.argument)];
    return returned.some((value) => {
      const cleanup = value === null ? null : localFunction(source, value);
      return cleanup !== null && releases(scan, cleanup, [ref]);
    });
  });
}

/** A function expression, or the one a local function, const, `useCallback(fn)` or `useRef(fn)` binding names. */
function localFunction(source: SourceCode, input: Node): FunctionNode | null {
  const value = unwrapExpression(input);
  if (value.type === "ArrowFunctionExpression" || value.type === "FunctionExpression") return value;
  if (value.type === "CallExpression" && value.arguments[0] !== undefined &&
    FUNCTION_HOOKS.some((hook) => reactHook(source, value.callee, hook))) return localFunction(source, value.arguments[0]);
  const name = value.type === "MemberExpression" ? unwrapExpression(value.object) : value;
  if (name.type !== "Identifier") return null;
  const declared = stableFunctionDeclaration(source, name);
  if (declared?.id?.name === name.name) return declared;
  const initializer = stableConstInitializer(source, name);
  return initializer === null ? null : localFunction(source, initializer.value);
}

/**
 * The code, or a local function it uses, calls `getTracks()`, `stop()` or `disconnect()`, and also reads one of `held`,
 * if given. Writing `ref.current` isn't a read.
 */
function releases(scan: Scan, code: Node, held?: readonly (TsVariable | null)[]): boolean {
  const closure = closureOf(scan, code);
  const within = (node: Node) => closure.some((part) => contains(part, node));
  return scan.calls.some((call) => within(call) && RELEASE_METHODS.has(getPropertyName(unwrapExpression(call.callee)))) &&
    (held === undefined || held.some((variable) => variable?.references.some(({ identifier }) => {
      const member = parentOf(outerExpression(identifier));
      return within(identifier) && !(member?.type === "MemberExpression" && isWrittenOrDeleted(member));
    })));
}

/** The code and the local functions it calls or passes on, transitively, up to a fixed bound. */
function closureOf({ calls, source }: Scan, code: Node): Node[] {
  const closure = [code];
  for (const current of closure) {
    for (const used of calls.flatMap((call) => contains(current, call) ? [call.callee, ...call.arguments] : [])) {
      const local = localFunction(source, used);
      if (local !== null && !closure.includes(local) && closure.length < MAX_CLEANUP_FUNCTIONS) closure.push(local);
    }
  }
  return closure;
}

function contains(outer: Node, inner: Node): boolean {
  return outer.range[0] <= inner.range[0] && inner.range[1] <= outer.range[1];
}
