/**
 * @fileoverview no-unchecked-user-media-ref — report a media stream, LiveKit track or LiveKit room stored in a slot
 * after `await` without checking that the session is still wanted. A slot is a React ref that unmount cleanup releases, or
 * a class field or a property of a module-level const object that another function of the class or module releases.
 *
 * If the user stops or leaves during the `await`, the cleanup has already run against the empty slot, and nothing is left
 * to close the late resource. Only a condition that can observe a cancellation counts as a check: testing the awaited
 * value, as in `if (!response.ok)`, does not.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isWrittenOrDeleted, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, stableConstInitializer, stableFunctionDeclaration } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { liveKitExport } from "./_live-kit-export.js";

const NAME = "no-unchecked-user-media-ref";
const EFFECT_HOOKS = ["useEffect", "useLayoutEffect"] as const;
const FUNCTION_HOOKS = ["useCallback", "useRef"] as const;
const MEDIA_SOURCE = /getUserMedia|getDisplayMedia|livekit-client|\bdisconnect/u;
const MEDIA_REQUEST = /^(?:(?:window|globalThis|self)\.)?navigator\.mediaDevices\.get(?:User|Display)Media$/u;
const TRACK_FACTORIES: ReadonlySet<string | null> = new Set(["createLocalAudioTrack", "createLocalVideoTrack", "createLocalTracks"]);
const DISCONNECT_NAME = /^disconnect(?:[A-Z]\w*)?$/u;
const RELEASE_NAME = /^(?:getTracks|stop|disconnect(?:[A-Z]\w*)?)$/u;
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
  readonly selves: ESTree.ThisExpression[];
  readonly tries: ESTree.TryStatement[];
}

/** A place that outlives the function: `ref.current`, `this.room`, `this.#room`, or `SESSION.room` of a module-level const object. */
interface Slot {
  readonly name: string;
  readonly isRef: boolean;
  /** Every mention of the ref, or of the property and of the object that has it when that is handed over whole. */
  readonly mentions: readonly Node[];
}

/** The assignment that stores the resource in a slot, and the mentions of the local variable that held it before. */
interface Publication {
  readonly slot: Slot;
  readonly receiver: readonly Node[];
  readonly isRoom: boolean;
  readonly assignment: ESTree.AssignmentExpression;
}

/** A resource that must be released: the `await` that yields it, or `new Room(...)`. A connection comes from any other function. */
interface Acquisition {
  readonly value: ESTree.AwaitExpression | ESTree.NewExpression;
  readonly kind: "connection" | "room" | "stream" | "track";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Check that a media stream, LiveKit track or room is still wanted before storing it for another function to release",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noUncheckedUserMediaRef:
        "This {{kind}} is stored in `{{slot}}` after an `await` without checking that the session is still current. If the user stops or {{end}} during the `await`, the cleanup has already run and nothing closes the late {{kind}}. Check a session token after the last `await`, before creating or storing the {{kind}}. When it is stale, stop the track or stream, or `disconnect()` the room, and return. Store a track before awaiting `publishTrack`.",
    },
  },
  createOnce(context) {
    let scan!: Scan;
    const check = (node: Node & { readonly test: Node }) => void scan.checks.push({ node, test: node.test });
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        scan = { source, acquisitions: [], awaits: [], calls: [], checks: [], returns: [], selves: [], tries: [] };
        return MEDIA_SOURCE.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      AwaitExpression(node) {
        scan.awaits.push(node);
        const call = unwrapExpression(node.argument);
        if (call.type !== "CallExpression") return;
        if (isMediaRequest(scan.source, call)) scan.acquisitions.push({ value: node, kind: "stream" });
        else if (TRACK_FACTORIES.has(liveKitExport(scan.source, call.callee))) scan.acquisitions.push({ value: node, kind: "track" });
        else scan.acquisitions.push({ value: node, kind: "connection" });
      },
      NewExpression(node) {
        if (liveKitExport(scan.source, node.callee) === "Room") scan.acquisitions.push({ value: node, kind: "room" });
      },
      CallExpression: (node) => void scan.calls.push(node),
      ReturnStatement: (node) => void scan.returns.push(node),
      ThisExpression: (node) => void scan.selves.push(node),
      TryStatement: (node) => void scan.tries.push(node),
      IfStatement: check, ConditionalExpression: check, WhileStatement: check, DoWhileStatement: check,
      ForStatement: (node) => void (node.test !== null && scan.checks.push({ node, test: node.test })),
      SwitchStatement: (node) => void scan.checks.push({ node, test: node.discriminant }),
      LogicalExpression(node) {
        if (node.operator !== "??") scan.checks.push({ node, test: node.left });
      },
      "Program:exit"() {
        const { acquisitions, awaits, tries } = scan;
        for (const { value, kind } of acquisitions) {
          const acquirer = enclosingFunction(value);
          if (acquirer === null) continue;
          const published = publication(scan, { kind, value }, acquirer);
          if (published === null) continue;
          const { assignment, receiver, slot } = published;
          const pending = awaits.filter((node) => enclosingFunction(node) === acquirer &&
            node.range[1] <= assignment.range[1] && reaches(node, assignment));
          const last = value.type === "AwaitExpression" && isHeldElsewhere(receiver, acquirer) ? value : pending.at(-1);
          if (last === undefined) continue;
          const state = { ...scan, acquirer, last, stored: [], kind };
          if (pending.some((node) => (kind === "room" || node.range[1] >= value.range[1]) &&
            takesCancellation(state, node.argument)) || isGuarded(state, published) ||
            tries.some((attempt) => releasesFinally(scan, attempt, published)) ||
            !(slot.isRef ? releasedOnUnmount(scan, slot) : releasedElsewhere(scan, slot, acquirer))) continue;
          const node = value.type === "AwaitExpression" ? unwrapExpression(value.argument) : value;
          context.report({ node, messageId: "noUncheckedUserMediaRef", data: { kind, slot: slot.name, end: slot.isRef ? "the component unmounts" : "the call ends" } });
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

/** Whether a check, or a call that throws, before the store can stop a cancelled start, or a check after it closes the resource. */
function isGuarded(state: Cancellation, published: Publication): boolean {
  const { acquirer, calls, checks, last, source } = state;
  const { assignment, receiver, slot } = published;
  return checks.some(({ node, test }) => {
    const owner = enclosingFunction(node);
    if (owner === acquirer && test.range[0] < assignment.range[1]) {
      return test.range[1] >= last.range[1] && reaches(node, assignment) && observesCancellation(state, test);
    }
    const runs = callsOf(state, acquirer).filter((call) => enclosingFunction(call) === owner && call.range[1] <= node.range[0]);
    const returned = runs.flatMap((call) => receiverOf(source, parentOf(call) ?? call));
    const late = { ...state, isStrict: owner !== acquirer, stored: [...slot.mentions, ...receiver, ...returned] };
    return (contains(acquirer, node) ? node.range[0] > assignment.range[1] : runs.length !== 0) && !isInCatch(node) && closesLate(late, node, test, published) && observesCancellation(late, test);
  }) || calls.some((call) => enclosingFunction(call) === acquirer && call.range[0] >= last.range[0] && throwsWhenCancelled(state, call));
}

/** The late check releases the resource or hands it over, or it ends the function after handling it or before the room connects. */
function closesLate(state: Cancellation, check: Node, test: Node, { assignment, isRoom }: Publication): boolean {
  const { acquirer, awaits, returns, stored } = state;
  const isOwn = enclosingFunction(check) === acquirer;
  const isCertain = observesCancellation({ ...state, isStrict: true }, test);
  if (lateCode(state, check, test).some((code) => releases(state, code, isOwn ? undefined : stored) || isCertain && isHandedOver(state, code))) return true;
  const exits = containsThrow(check) || returns.some((node) => contains(check, node));
  return isOwn && exits && (touches(check, stored) || isRoom && !awaits.some((node) =>
    enclosingFunction(node) === acquirer && node.range[0] > assignment.range[1] && node.range[1] < check.range[0]));
}

/** What a check may run after a cancellation. If its branch needs a current token, that is the code instead of the branch. */
function lateCode(state: Cancellation, check: Node, test: Node): Node[] {
  const isCurrent = provesCurrent(state, test, check.type !== "LogicalExpression" || check.operator === "&&");
  const code: Node[] = isCurrent ? [] : [check];
  if (isCurrent && (check.type === "IfStatement" || check.type === "ConditionalExpression")) {
    const block = parentOf(check);
    if (check.alternate !== null) code.push(check.alternate);
    if (check.type === "IfStatement" && block?.type === "BlockStatement" && unconditionallyTerminates(check.consequent)) code.push(...block.body.filter((next) => next.range[0] >= check.range[1]));
  }
  const catches = code.some(containsThrow) ? state.tries.filter(({ block }) => contains(block, check) && enclosingFunction(block) === enclosingFunction(check)) : [];
  return [...code, ...catches.flatMap(({ handler }) => handler ?? [])];
}

/** Whether a function from elsewhere, such as an imported `closeRoom(room)`, is given the resource itself. */
function isHandedOver({ calls, source, stored }: Cancellation, code: Node): boolean {
  const given = calls.flatMap((call) => contains(code, call) && localFunction(source, call.callee) === null ? call.arguments : []);
  return stored.some((mention) => given.some((argument) => unwrapExpression(argument) === mention));
}

/** Whether this outcome of a test means that the token still equals its local copy, so that what runs then isn't late. */
function provesCurrent(state: Cancellation, input: Node, outcome: boolean, seen: Set<Node> = new Set()): boolean {
  const { source } = state;
  const node = unwrapExpression(input);
  if (seen.has(node)) return false;
  seen.add(node);
  if (node.type === "UnaryExpression") return node.operator === "!" && provesCurrent(state, node.argument, !outcome, seen);
  if (node.type === "LogicalExpression") {
    return (node.operator === "&&") === outcome && [node.left, node.right].some((side) => provesCurrent(state, side, outcome, seen));
  }
  if (node.type === "BinaryExpression") {
    return (outcome ? /^===?$/u : /^!==?$/u).test(node.operator) && observesCancellation({ ...state, isStrict: true }, node) &&
      [node.left, node.right].some((side) => side.type === "Identifier" &&
        findVariable(source.getScope(side), side.name)?.defs.some(({ name }) => enclosingFunction(name) !== null));
  }
  const inner = node.type === "BlockStatement" ? node.body[0] : node.type === "ReturnStatement" ? node.argument
    : node.type === "CallExpression" ? localFunction(source, node.callee)?.body : null;
  return inner != null && provesCurrent(state, inner, outcome, seen);
}

/** Whether the `finally` of a `try` that runs right after the store, or around it, always releases the resource. */
function releasesFinally(scan: Scan, attempt: ESTree.TryStatement, { assignment, receiver, slot }: Publication): boolean {
  const owner = enclosingFunction(assignment);
  const leaves = [...scan.awaits, ...scan.returns].some((exit) => enclosingFunction(exit) === owner &&
    exit.range[0] > assignment.range[1] && exit.range[1] < attempt.range[0]);
  const covers = contains(attempt.block, assignment) ||
    attempt.range[0] > assignment.range[1] && contains(attempt.parent, assignment) && !leaves;
  return covers && attempt.finalizer?.body.some((statement) => statement.type !== "IfStatement" &&
    (releases(scan, statement, slot.mentions) || touches(statement, receiver))) === true;
}

function touches(code: Node, mentions: readonly Node[]): boolean {
  return mentions.some((mention) => contains(code, mention));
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
function isHeldElsewhere(receiver: readonly Node[], acquirer: FunctionNode): boolean {
  return receiver.some((mention) => enclosingFunction(mention) !== acquirer || isInCatch(mention));
}

function isInCatch(node: Node): boolean {
  const parent = parentOf(node);
  return parent !== null && (parent.type === "CatchClause" || isInCatch(parent));
}

/**
 * An `await` that is a race, or is handed an abort signal, its controller or a function that observes a cancellation, may
 * end early, so the code after it is not a late start. A handler that releases the resource is no such function.
 */
function takesCancellation(state: Cancellation, node: Node, seen: Set<Node> = new Set()): boolean {
  if (seen.has(node)) return false;
  seen.add(node);
  const parent = parentOf(node);
  const isHanded = parent?.type === "Property" || parent?.type === "CallExpression" && parent.callee !== node;
  const local = isHanded ? localFunction(state.source, node) : null;
  if (local !== null && (state.kind !== "connection" || answers(state, local)) && (containsThrow(local) || !releases(state, local)) && observesCancellation({ ...state, isStrict: true }, local)) return true;
  if (node.type === "Property") return takesCancellation(state, node.value, seen);
  if (node.type === "MemberExpression" && node.object.type === "Identifier") return takesCancellation(state, node.property, seen);
  if (node.type !== "Identifier" && node.type !== "PrivateIdentifier") return forEachOwnAstChild(node, (child) => takesCancellation(state, child, seen));
  const value = node.type === "Identifier" ? stableConstInitializer(state.source, node)?.value : undefined;
  return value === undefined ? /^race$|signal$|^AbortController$|cancell?able/iu.test(node.name)
    : takesCancellation(state, value, seen);
}

// A callback that returns nothing and never throws can't tell its caller about a cancellation.
function answers({ returns }: Scan, local: FunctionNode): boolean {
  return local.body?.type !== "BlockStatement" || containsThrow(local.body) ||
    returns.some((node) => node.argument !== null && enclosingFunction(node) === local);
}

interface Cancellation extends Scan {
  readonly acquirer: FunctionNode;
  readonly kind: Acquisition["kind"];
  /** The last `await` before the store: a value computed before it is an old snapshot. */
  readonly last: ESTree.AwaitExpression;
  /** The mentions of the slot and variable that hold the stored resource: after the store they prove nothing. */
  readonly stored: readonly Node[];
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
      if (state.stored.includes(node)) return false;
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
      return local !== null && observesCancellation({ ...state, isStrict: state.isStrict === true || state.kind === "connection" }, local, seen);
    }
    default:
      return forEachOwnAstChild(node, recurse);
  }
}

/**
 * These show a cancellation: a ref, an `aborted` flag, a local function that reads one, and a field or module property
 * that this file writes. Any other property or function may show one too, unless it is a global, is the stored resource,
 * belongs to an awaited value or is given one.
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
  if (stored.includes(root) || stored.includes(callee)) return false;
  if (slotOf(state, callee)?.mentions.some((mention) => mention.type === "MemberExpression" && isWrittenOrDeleted(mention))) return true;
  if (root.type === "ThisExpression") return !state.isStrict && !isGivenAwaited;
  if (root.type !== "Identifier") return recurse(root);
  const variable = findVariable(source.getScope(root), root.name);
  if (!variable?.defs.length) return false;
  if (recurse(root) || /^(?:aborted|current)$/u.test(getPropertyName(callee) ?? "")) return true;
  return !state.isStrict && contains(variable.scope.block, last) && !isGivenAwaited && !isAwaited(source, root);
}

/** Whether another function, or a newer run of this one, can reassign the variable. */
function changesElsewhere(variable: TsVariable, acquirer: FunctionNode): boolean {
  return variable.references.some((reference) => reference.isWrite() && reference.init !== true &&
    [reference.identifier, variable.defs[0]?.name].some((site) => site !== undefined && enclosingFunction(site) !== acquirer));
}

/** Whether an expression contains an `await` or reads a variable that was given an awaited value. */
function isAwaited(source: SourceCode, input: Node): boolean {
  return comesFrom(source, input, (node) => node.type === "AwaitExpression" && node.argument.type !== "ImportExpression");
}

/** Whether an expression contains an origin or reads a variable that was given a value with one. */
function comesFrom(source: SourceCode, node: Node, isOrigin: (node: Node) => boolean, seen: Set<TsVariable> = new Set()): boolean {
  if (isOrigin(node)) return true;
  if (node.type === "MemberExpression") return comesFrom(source, node.object, isOrigin, seen);
  if (node.type !== "Identifier") return forEachOwnAstChild(node, (child) => comesFrom(source, child, isOrigin, seen));
  const variable = findVariable(source.getScope(node), node.name);
  if (variable === null || seen.has(variable)) return false;
  seen.add(variable);
  return variable.references.some((reference) => reference.writeExpr != null && comesFrom(source, reference.writeExpr, isOrigin, seen));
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

/** A store of the resource itself in a slot, or of the variable that receives the resource, in the same function. */
function publication(scan: Scan, { kind, value: resource }: Acquisition, acquirer: FunctionNode): Publication | null {
  const receiver = receiverOf(scan.source, resource);
  const [store] = [carrier(resource), ...receiver].flatMap((node) => enclosingFunction(node) === acquirer ? (kind === "connection" ? connectionStoreOf : storeOf)(scan, node) ?? [] : []);
  return store === undefined ? null : { ...store, isRoom: resource.type === "NewExpression", receiver };
}

/** The mentions of the variable that receives a value. */
function receiverOf(source: SourceCode, value: Node): Node[] {
  const parent = parentOf(carrier(value));
  const target = parent?.type === "VariableDeclarator" ? parent.id : parent?.type === "AssignmentExpression" ? parent.left : null;
  return target?.type === "Identifier" ? mentionsOf(findVariable(source.getScope(target), target.name)) : [];
}

function mentionsOf(variable: TsVariable | null): Node[] {
  return variable?.references.map(({ identifier }) => identifier) ?? [];
}

/** The whole expression that yields the resource: `early ?? (await create())` or a conditional with it in a branch. */
function carrier(resource: Node): Node {
  const value = outerExpression(resource);
  const parent = parentOf(value);
  return parent?.type === "LogicalExpression" || parent?.type === "ConditionalExpression" && parent.test !== value ? carrier(parent) : value;
}

/** The store in a slot whose right side contains this value itself, not a property of it, outside any nested function. */
function storeOf(scan: Scan, value: Node): Pick<Publication, "assignment" | "slot"> | null {
  let current = parentOf(outerExpression(value));
  if (current?.type === "MemberExpression") return null;
  while (current !== null && !/Assignment|Function/u.test(current.type)) current = parentOf(current);
  if (current?.type !== "AssignmentExpression") return null;
  const slot = slotOf(scan, current.left);
  return slot === null ? null : { slot, assignment: current };
}

// A store of a connection, or of a property of it, in a ref that the file disconnects: `ref.current = room`, `ref.current = call.room`.
// An argument isn't one.
function connectionStoreOf(scan: Scan, value: Node): Pick<Publication, "assignment" | "slot"> | null {
  const whole = outerExpression(value);
  const member = parentOf(whole);
  const part = member?.type === "MemberExpression" && member.object === whole ? outerExpression(member) : whole;
  const assignment = parentOf(part);
  if (assignment?.type !== "AssignmentExpression" || assignment.right !== part) return null;
  const slot = slotOf(scan, assignment.left);
  return slot?.isRef === true && isDisconnected(scan, slot) ? { slot, assignment } : null;
}

function slotOf({ selves, source }: Scan, target: Node): Slot | null {
  const member = unwrapExpression(target);
  const key = keyOf(member);
  if (member.type !== "MemberExpression" || key === null) return null;
  const object = unwrapExpression(member.object);
  const owner = ownerOf(source, object);
  const isRef = owner?.type === "CallExpression";
  if (owner === null || isRef && key !== "current") return null;
  const isNamed = object.type === "Identifier";
  const roots = isNamed ? mentionsOf(findVariable(source.getScope(object), object.name)) : selves.filter((self) => ownerOf(source, self) === owner);
  const mentions = isRef ? roots : roots.flatMap((root) => {
    const parent = parentOf(outerExpression(root));
    return parent?.type !== "MemberExpression" ? [root] : keyOf(parent) === key ? [parent] : [];
  });
  return { name: `${isNamed ? object.name : "this"}.${key}`, isRef, mentions };
}

/** What has the slot: the `useRef` call or module-level object literal of a const, or the class body that `this` belongs to. */
function ownerOf(source: SourceCode, object: Node): ESTree.CallExpression | ESTree.ClassBody | ESTree.ObjectExpression | null {
  if (object.type === "Identifier") {
    const initializer = stableConstInitializer(source, object);
    const value = initializer === null ? null : unwrapExpression(initializer.value);
    if (value?.type === "CallExpression") return reactHook(source, value.callee, "useRef") ? value : null;
    return value?.type === "ObjectExpression" && enclosingFunction(value) === null ? value : null;
  }
  let current = object.type === "ThisExpression" ? parentOf(object) : null;
  while (current !== null && current.type !== "ClassBody") {
    const parent = parentOf(current);
    current = /^Function/u.test(current.type) && parent?.type !== "MethodDefinition" ? null : parent;
  }
  return current;
}

function keyOf(node: Node): string | null {
  const key = node.type === "MemberExpression" ? node.property : node.type === "MethodDefinition" || node.type === "PropertyDefinition" ? node.key : null;
  return key?.type === "PrivateIdentifier" ? `#${key.name}` : getPropertyName(node);
}

/**
 * Another function of the class or module stops or disconnects what it reads from the slot, itself or through a local
 * function, and may do so while the storing function still runs.
 */
function releasedElsewhere(scan: Scan, { mentions }: Slot, acquirer: FunctionNode): boolean {
  return scan.calls.some((call) => {
    const isRead = (node: Node) => {
      const reader = node.type === "MemberExpression" && mentions.includes(node) && !isWrittenOrDeleted(node) ? enclosingFunction(node) : null;
      return reader !== null && contains(reader, call) && !runsInTurn(scan, node, mentions, acquirer);
    };
    return !contains(acquirer, call) && [call.callee, ...call.arguments].some((part) => comesFrom(scan.source, part, isRead)) && releases(scan, call);
  });
}

/** Whether code runs only after an `await` or in a `.then` that isn't about the slot, or in the same queue as the storing function. */
function runsInTurn(scan: Scan, node: Node, mentions: readonly Node[], acquirer: FunctionNode, seen: Set<Node> = new Set()): boolean {
  const { awaits, source } = scan;
  const runner = enclosingFunction(node);
  if (runner === null || seen.has(runner)) return false;
  seen.add(runner);
  const queue = queueOf(source, runner);
  const chain = parentOf(runner);
  const callee = chain?.type === "CallExpression" ? unwrapExpression(chain.callee) : null;
  const callers = callsOf(scan, runner).filter((call) => !contains(acquirer, call));
  return awaits.some((wait) => enclosingFunction(wait) === runner && wait.range[1] <= node.range[0] && !touches(wait, mentions)) ||
    callee?.type === "MemberExpression" && /^(?:then|finally)$/u.test(getPropertyName(callee) ?? "") && !touches(callee.object, mentions) ||
    queue !== null && [acquirer, ...callsOf(scan, acquirer).map(enclosingFunction)].some((run) => queueOf(source, run) === queue) ||
    callers.length !== 0 && callers.every((call) => runsInTurn(scan, call, mentions, acquirer, seen));
}

/** The text of the lock or queue method, such as `this.#lock.runExclusive`, that a function is handed to first. */
function queueOf(source: SourceCode, run: FunctionNode | null): string | null {
  const call = run === null ? null : parentOf(run);
  return call?.type === "CallExpression" && call.arguments[0] === run && enclosingFunction(call) !== null ? source.getText(call.callee) : null;
}

function callsOf({ calls, source }: Scan, target: FunctionNode): ESTree.CallExpression[] {
  return calls.filter((call) => localFunction(source, call.callee) === target);
}

/** An effect in the ref's component returns a cleanup that reads the ref and releases it, directly or through local functions. */
function releasedOnUnmount(scan: Scan, ref: Slot): boolean {
  const { calls, returns, source } = scan;
  return calls.some((call) => {
    const effect = call.arguments[0] === undefined ? null : localFunction(source, call.arguments[0]);
    if (effect === null || !EFFECT_HOOKS.some((hook) => reactHook(source, call.callee, hook))) return false;
    return [effect.body, ...returns.filter((node) => enclosingFunction(node) === effect).map((node) => node.argument)].some((value) => {
      const cleanup = value === null ? null : localFunction(source, value);
      return cleanup !== null && releases(scan, cleanup, ref.mentions);
    });
  });
}

/** A function expression, or the one a method, local function, const, `useCallback(fn)` or `useRef(fn)` binding names. */
function localFunction(source: SourceCode, input: Node): FunctionNode | null {
  const value = unwrapExpression(input);
  if (value.type === "ArrowFunctionExpression" || value.type === "FunctionExpression") return value;
  if (value.type === "CallExpression" && value.arguments[0] !== undefined &&
    FUNCTION_HOOKS.some((hook) => reactHook(source, value.callee, hook))) return localFunction(source, value.arguments[0]);
  const method = value.type === "MemberExpression" ? methodOf(source, value) : null;
  if (method !== null) return method;
  const name = value.type === "MemberExpression" ? unwrapExpression(value.object) : value;
  if (name.type !== "Identifier") return null;
  const declared = stableFunctionDeclaration(source, name);
  if (declared?.id?.name === name.name) return declared;
  const initializer = stableConstInitializer(source, name);
  return initializer === null ? null : localFunction(source, initializer.value);
}

/** The method or function field that `this.leave` or `SESSION.leave` names. */
function methodOf(source: SourceCode, access: ESTree.MemberExpression): FunctionNode | null {
  const owner = ownerOf(source, unwrapExpression(access.object));
  const key = keyOf(access);
  if (key === null || owner === null || owner.type === "CallExpression") return null;
  for (const member of owner.type === "ClassBody" ? owner.body : owner.properties) {
    if (keyOf(member) !== key || !("value" in member)) continue;
    if (member.value?.type === "ArrowFunctionExpression" || member.value?.type === "FunctionExpression") return member.value;
  }
  return null;
}

/**
 * The code, or a local function it uses, calls `getTracks()`, `stop()` or `disconnect()`, and also reads one of `held`,
 * if given. Writing the slot isn't a read.
 */
function releases(scan: Scan, code: Node, held?: readonly Node[]): boolean {
  const closure = closureOf(scan, code);
  const within = (node: Node) => closure.some((part) => contains(part, node));
  return scan.calls.some((call) => within(call) && RELEASE_NAME.test(calledName(call))) &&
    (held === undefined || held.some((mention) => {
      const member = mention.type === "MemberExpression" ? mention : parentOf(outerExpression(mention));
      return within(mention) && !(member?.type === "MemberExpression" && isWrittenOrDeleted(member));
    }));
}

function calledName(call: ESTree.CallExpression): string {
  const callee = unwrapExpression(call.callee);
  return (callee.type === "Identifier" ? callee.name : getPropertyName(callee)) ?? "";
}

// `ref.current?.disconnect()` or `disconnectRoom(ref.current)`.
function isDisconnected(scan: Scan, { mentions }: Slot): boolean {
  const isRead = (node: Node) => node.type === "MemberExpression" && !isWrittenOrDeleted(node) && mentions.includes(unwrapExpression(node.object));
  return scan.calls.some((call) => {
    const callee = unwrapExpression(call.callee);
    const held = callee.type === "MemberExpression" ? [callee.object, ...call.arguments] : call.arguments;
    return DISCONNECT_NAME.test(calledName(call)) && held.some((value) => comesFrom(scan.source, unwrapExpression(value), isRead));
  });
}

/** The code and the local functions it calls or passes on, transitively, up to a fixed bound. */
function closureOf({ calls, source }: Scan, code: Node): Node[] {
  const closure = new Set([code]);
  for (const current of closure) {
    for (const used of calls.flatMap((call) => contains(current, call) ? [call.callee, ...call.arguments] : [])) {
      const local = localFunction(source, used);
      if (local !== null && closure.size < MAX_CLEANUP_FUNCTIONS) closure.add(local);
    }
  }
  return [...closure];
}
