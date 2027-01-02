/**
 * @fileoverview no-unguarded-close-listener — require close, disconnect, stop, and end listeners on replaceable connections and recorders to guard against stale instances or detach before teardown.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import {
  contains,
  forEachOwnAstChild,
  isFunction,
  isNullish,
  outerExpression,
  parentOf,
  unconditionallyTerminates,
  unwrapChain,
  unwrapExpression,
} from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticString } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";
import { liveKitExport } from "./_live-kit-export.js";

const NAME = "no-unguarded-close-listener";

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;
type ResourceKind = "eventsource" | "mediarecorder" | "room" | "speechrecognition" | "websocket";
type GuardPolarity = "active" | "stale" | null;

const PREFILTER =
  /\b(?:livekit-client|@livekit\/rtc-node|RoomEvent|WebSocket|EventSource|MediaRecorder|(?:webkit)?SpeechRecognition|onclose|onstop|onend|onerror)\b/u;

const GLOBAL_OWNERS: ReadonlySet<string> = new Set(["window", "globalThis", "self"]);
const LIVEKIT_PACKAGES: ReadonlySet<string> = new Set(["livekit-client", "@livekit/rtc-node"]);
const ROOM_ATTACH_METHODS: ReadonlySet<string> = new Set(["on", "once", "addListener"]);
const ROOM_DETACH_METHODS: ReadonlySet<string> = new Set(["off", "removeListener", "removeAllListeners"]);
const TEARDOWN_METHODS: ReadonlySet<string> = new Set(["disconnect", "close", "stop", "abort"]);
const SPEECH_RECOGNITION_NAMES: ReadonlySet<string> = new Set(["SpeechRecognition", "webkitSpeechRecognition"]);
const PURE_GLOBAL_BUILTINS: ReadonlySet<string> = new Set([
  "String",
  "Number",
  "Boolean",
  "BigInt",
  "Symbol",
  "parseInt",
  "parseFloat",
  "isNaN",
  "isFinite",
  "encodeURI",
  "encodeURIComponent",
  "decodeURI",
  "decodeURIComponent",
]);
const BENIGN_GLOBAL_CALLS: ReadonlySet<string> = new Set([
  "clearTimeout",
  "clearInterval",
  "cancelAnimationFrame",
  "setTimeout",
  "setInterval",
  "resolve",
  "reject",
  ...PURE_GLOBAL_BUILTINS,
]);
const BENIGN_OBJECT_OWNERS: ReadonlySet<string> = new Set([
  "console",
  "logger",
  "log",
  "URL",
  "Math",
  "Date",
  "JSON",
  "Object",
  "Array",
  "Number",
  "String",
]);
const BENIGN_MEMBER_METHODS: ReadonlySet<string> = new Set([
  "log",
  "warn",
  "error",
  "info",
  "debug",
  "trace",
  "removeEventListener",
  "clearTimeout",
  "clearInterval",
  "revokeObjectURL",
  "click",
  "trim",
  "trimStart",
  "trimEnd",
  "slice",
  "substring",
  "toLowerCase",
  "toUpperCase",
  "startsWith",
  "endsWith",
  "includes",
  "indexOf",
  "lastIndexOf",
  "split",
  "join",
  "concat",
  "at",
  "map",
  "filter",
  "find",
  "findIndex",
  "some",
  "every",
  "reduce",
  "flatMap",
  "toString",
  "valueOf",
  "keys",
  "values",
  "entries",
  "has",
  "get",
  "getTracks",
  "getAudioTracks",
  "getVideoTracks",
]);
const PROMISE_CONTINUATION_METHODS: ReadonlySet<string> = new Set(["then", "catch", "finally"]);
const ACTIVE_PREDICATE_NAME = /^(?:is)?(?:current|active|live|mine|mineNow|stillActive|stillCurrent|isCurrent|isActive|isLive)$/iu;
const STALE_PREDICATE_NAME =
  /^(?:is)?(?:stale|cancelled|canceled|aborted|disposed|closed|ended|voided|unmounted|hasEnded|hasLeft|isStale|isClosed|isEnded|isDisposed|isCancelled|isCanceled)$/iu;
const ACTIVE_FLAG_NAME = /^(?:mounted|isMounted|alive|isAlive|active|isActive|live|isLive)$/iu;
const STALE_FLAG_NAME =
  /^(?:cancelled|canceled|aborted|disposed|closed|ended|unmounted|isUnmounted|ignore|ignored|tornDown|tearingDown|cleanedUp|released|destroyed|disconnecting|closing|stopping|intentional|intentionalClose|manualClose|isClosing|isDisposed|isCancelled|isCanceled|isClosed|isEnded|stale|voided|dropped|stopped)$/iu;
const NON_GUARD_MEDIA_BASE =
  /^(?:audio|video|media|stream|track|el|element|player|mediaStream|localStream|remoteStream|audioEl|videoEl|mic|microphone|source|buffer|port|channel|reader|writer|socket|ws|room|recorder|rec)(?:Ref)?$/iu;
const GENERATION_NAME =
  /(?:^|_)(?:gen|generation|seq|sequence|token|attempt|run|runId|sessionId|callId|callSeq|version|epoch|turn|mine|myId|mySeq|myGen|myToken|myAttempt|counter)$|(?:Gen|Generation|Seq|Sequence|Token|Attempt|Version|Epoch|Turn|Run|Counter)$/iu;
const SETTER_OR_DISPATCH_NAME = /^(?:set[A-Z]|dispatch$)/u;
const EQUALITY_OPS: ReadonlySet<string> = new Set(["===", "!==", "==", "!="]);
const EFFECT_HOOK_NAMES: ReadonlySet<string> = new Set(["useEffect", "useLayoutEffect"]);
const RESOURCE_LABELS: ReadonlyMap<ResourceKind, string> = new Map([
  ["room", "Room"],
  ["websocket", "WebSocket"],
  ["eventsource", "EventSource"],
  ["mediarecorder", "MediaRecorder"],
  ["speechrecognition", "SpeechRecognition"],
]);
const CLOSE_EVENTS: ReadonlyMap<ResourceKind, { readonly event: string; readonly prop: string; readonly cause: string }> = new Map([
  [
    "room",
    {
      event: "disconnected",
      prop: "",
      cause:
        "Because `disconnect()` emits `RoomEvent.Disconnected` asynchronously, a superseded `Room` can end a newly started session or overwrite a failure state.",
    },
  ],
  [
    "websocket",
    {
      event: "close",
      prop: "onclose",
      cause:
        "Because `close()` emits `close` asynchronously, a superseded `WebSocket` can end a newly started session or overwrite a failure state.",
    },
  ],
  [
    "eventsource",
    {
      event: "error",
      prop: "onerror",
      cause:
        "An in-flight network or server `error` event on a superseded `EventSource` can race with a replacement stream or overwrite a failure state.",
    },
  ],
  [
    "mediarecorder",
    {
      event: "stop",
      prop: "onstop",
      cause:
        "Because `stop()` emits `stop` asynchronously, a superseded `MediaRecorder` can overwrite a newly started recording or a failure state.",
    },
  ],
  [
    "speechrecognition",
    {
      event: "end",
      prop: "onend",
      cause:
        "Because `stop()` and `abort()` emit `end` asynchronously, a superseded `SpeechRecognition` instance can end a newly started session or overwrite a failure state.",
    },
  ],
]);
const MAX_CONST_HOPS = 4;

interface SlotRef {
  readonly kind: "classField" | "member" | "variable";
  readonly display: string;
  readonly guardExample: string;
  readonly rootVar: TsVariable | null;
  readonly propName: string | null;
  readonly classNode: Node | null;
}

interface EffectCleanupFlags {
  readonly vars: ReadonlyMap<TsVariable, boolean>;
  readonly members: ReadonlyMap<TsVariable, ReadonlyMap<string, boolean>>;
}

interface ResourceInstance {
  readonly kind: ResourceKind;
  readonly creation: ESTree.NewExpression;
  readonly instanceVar: TsVariable | null;
  readonly extraReceivers: readonly TsVariable[];
  readonly wrapperVars: readonly TsVariable[];
  readonly slots: readonly SlotRef[];
  readonly effectCleanup: ESTree.CallExpression | null;
  readonly cleanupFlags: EffectCleanupFlags;
}

interface PolarityVisit {
  readonly seenFns: Set<FunctionNode>;
  readonly seenVars: Set<TsVariable>;
}

interface ListenerSite {
  readonly node: Node;
  readonly eventLabel: string;
  readonly handlers: readonly FunctionNode[];
  readonly hasAbortSignal: boolean;
  readonly receiverVar: TsVariable | null;
  readonly helperOwner: FunctionNode | null;
}

interface FileScan {
  readonly source: SourceCode;
  readonly creations: { readonly node: ESTree.NewExpression; readonly kind: ResourceKind }[];
  readonly calls: ESTree.CallExpression[];
  readonly assignments: ESTree.AssignmentExpression[];
  readonly updates: ESTree.UpdateExpression[];
  readonly declarators: ESTree.VariableDeclarator[];
  readonly localFns: Map<TsVariable, FunctionNode>;
  readonly classMethods: Map<Node, Map<string, FunctionNode>>;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Guard close and disconnect listeners on replaceable connections and recorders against stale instances",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      unguardedCloseListener:
        "This `{{event}}` listener on `{{resource}}` mutates shared state or runs teardown without verifying it still belongs to the active `{{slot}}`. {{cause}} {{fix}}",
      unguardedEffectCloseListener:
        "This `{{event}}` listener on `{{resource}}` mutates shared state or runs teardown without a cancellation guard or listener cleanup. {{cause}} Guard the listener with a local `cancelled` or `ignore` flag set in cleanup, or detach the listener before closing.",
    },
  },
  createOnce(context) {
    let scan!: FileScan;
    return {
      before() {
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        scan = {
          source,
          creations: [],
          calls: [],
          assignments: [],
          updates: [],
          declarators: [],
          localFns: new Map(),
          classMethods: new Map(),
        };
        return PREFILTER.test(source.text) && !isTestFile(file) && !isGeneratedFile(file, source.text);
      },
      NewExpression(node) {
        const kind = classifyResourceCreation(scan, node);
        if (kind !== null) scan.creations.push({ node, kind });
      },
      CallExpression(node) {
        scan.calls.push(node);
      },
      AssignmentExpression(node) {
        scan.assignments.push(node);
      },
      UpdateExpression(node) {
        scan.updates.push(node);
      },
      FunctionDeclaration(node) {
        registerLocalFunction(scan, node);
      },
      VariableDeclarator(node) {
        scan.declarators.push(node);
        registerLocalFunction(scan, node);
      },
      MethodDefinition(node) {
        registerClassMethod(scan, node);
      },
      PropertyDefinition(node) {
        registerClassFieldFunction(scan, node);
      },
      "Program:exit"() {
        if (scan.creations.length === 0) return;
        analyzeFile(scan, (site, instance) => {
          const resource = RESOURCE_LABELS.get(instance.kind) ?? instance.kind;
          const cause = CLOSE_EVENTS.get(instance.kind)?.cause ?? "";
          const primarySlot = instance.slots[0];
          if (primarySlot !== undefined) {
            context.report({
              node: site.node,
              messageId: "unguardedCloseListener",
              data: {
                event: site.eventLabel,
                resource,
                slot: primarySlot.display,
                cause,
                fix: formatGuardAdvice(primarySlot, instance, site),
              },
            });
          } else {
            context.report({
              node: site.node,
              messageId: "unguardedEffectCloseListener",
              data: {
                event: site.eventLabel,
                resource,
                cause,
              },
            });
          }
        });
      },
    };
  },
});

// Format concrete guard guidance, naming the instance variable only when it is in scope of the handler.
function formatGuardAdvice(slot: SlotRef, instance: ResourceInstance, site: ListenerSite): string {
  if (isInstanceInHandlerScope(instance.instanceVar, site) && slot.guardExample !== "") {
    return `Guard the listener by checking \`${slot.guardExample}\` (or a generation/cancelled flag), or detach the listener before tearing down.`;
  }
  return `Guard the listener by checking that \`${slot.display}\` still matches this instance (or a generation/cancelled flag), or detach the listener before tearing down.`;
}

// Check whether `instanceVar` is declared in a lexical scope enclosing all handler functions of `site`.
function isInstanceInHandlerScope(instanceVar: TsVariable | null, site: ListenerSite): boolean {
  if (instanceVar === null || site.handlers.length === 0) return false;
  const defNode = instanceVar.defs[0]?.node;
  if (defNode === undefined) return false;
  const scopeOwner = lexicalScopeOwnerOf(defNode);
  if (scopeOwner === null) return true;
  return site.handlers.every((handler) => contains(scopeOwner, handler));
}

// Return the lexical scope node (enclosing BlockStatement for `const`/`let`, else enclosingFunction) of a declaration.
function lexicalScopeOwnerOf(defNode: Node): Node | null {
  if (defNode.type === "VariableDeclarator") {
    const decl = parentOf(defNode);
    if (decl?.type === "VariableDeclaration" && (decl.kind === "const" || decl.kind === "let")) {
      return enclosingBlock(defNode) ?? enclosingFunction(defNode);
    }
  }
  return enclosingFunction(defNode);
}

// Inspect all tracked resource creations in a file and report unguarded close listeners.
function analyzeFile(scan: FileScan, report: (site: ListenerSite, instance: ResourceInstance) => void): void {
  const reported = new Set<Node>();
  for (const { node: creation, kind } of scan.creations) {
    const instance = buildReplaceableInstance(scan, creation, kind);
    if (instance === null) continue;
    reportUnguardedListeners(scan, instance, reported, report);
  }
}

// Build a replaceable ResourceInstance descriptor if the creation outlives a single un-restarted scope.
function buildReplaceableInstance(
  scan: FileScan,
  creation: ESTree.NewExpression,
  kind: ResourceKind,
): ResourceInstance | null {
  if (isConstantSingleInstance(scan.source, creation)) return null;
  const instanceVar = findInstanceVariable(scan.source, creation);
  const creatorFn = enclosingFunction(creation);
  const wrapperVars = instanceVar === null ? [] : findWrapperVariables(scan.source, instanceVar, creatorFn);
  const { slots: rawSlots, extraReceivers } = collectSlotsAndReceivers(scan, creation, instanceVar, wrapperVars);
  const slots = rawSlots.filter((slot) => isReplaceableSlot(scan, slot, creation));
  const effectCleanup =
    slots.length === 0 && instanceVar !== null ? findEffectCleanupClose(scan.source, creation, instanceVar) : null;
  if (slots.length === 0 && effectCleanup === null) return null;
  const cleanupFlags = collectEffectCleanupFlags(scan.source, creation);
  return { kind, creation, instanceVar, extraReceivers, wrapperVars, slots, effectCleanup, cleanupFlags };
}

// Inspect every close listener on `instance` and emit diagnostics for unguarded outer mutations.
function reportUnguardedListeners(
  scan: FileScan,
  instance: ResourceInstance,
  reported: Set<Node>,
  report: (site: ListenerSite, instance: ResourceInstance) => void,
): void {
  for (const site of collectListenersForInstance(scan, instance)) {
    if (reported.has(site.node) || site.handlers.length === 0) continue;
    const hasMutation = site.handlers.some((fn) => mutatesOuterStateOrTearsDown(scan, fn, instance, site.helperOwner));
    if (!hasMutation || isListenerGuarded(scan, instance, site)) continue;
    reported.add(site.node);
    report(site, instance);
  }
}

// Register a local function declaration or variable-initialized function into the file scan map.
function registerLocalFunction(scan: FileScan, node: Node): void {
  if (node.type === "FunctionDeclaration" && node.id !== null) {
    const fnVar = (scan.source.getDeclaredVariables(node) as TsVariable[])[0];
    if (fnVar !== undefined) scan.localFns.set(fnVar, node);
  } else if (node.type === "VariableDeclarator" && node.id.type === "Identifier" && node.init !== null) {
    const fn = unwrapFunction(scan.source, node.init);
    const fnVar = fn === null ? undefined : (scan.source.getDeclaredVariables(node) as TsVariable[])[0];
    if (fn !== null && fnVar !== undefined) scan.localFns.set(fnVar, fn);
  }
}

// Register a class method (public or private) into the file scan class-method table.
function registerClassMethod(scan: FileScan, node: ESTree.MethodDefinition): void {
  const cls = enclosingClass(node);
  if (cls === null || !isFunction(node.value)) return;
  const key = node.key.type === "PrivateIdentifier" ? `#${node.key.name}` : getPropertyName(node);
  if (key === null) return;
  const methods = scan.classMethods.get(cls) ?? new Map<string, FunctionNode>();
  methods.set(key, node.value);
  scan.classMethods.set(cls, methods);
}

// Register a class arrow/function property initializer (e.g. `#onClose = () => ...`) into `scan.classMethods`.
function registerClassFieldFunction(scan: FileScan, node: ESTree.PropertyDefinition): void {
  const cls = enclosingClass(node);
  if (cls === null || node.value === null) return;
  const fn = unwrapFunction(scan.source, node.value);
  const key = fn === null ? null : node.key.type === "PrivateIdentifier" ? `#${node.key.name}` : getPropertyName(node);
  if (fn === null || key === null) return;
  const methods = scan.classMethods.get(cls) ?? new Map<string, FunctionNode>();
  methods.set(key, fn);
  scan.classMethods.set(cls, methods);
}

// Classify a `new ...()` expression into one of the tracked replaceable resources.
function classifyResourceCreation(scan: FileScan, node: ESTree.NewExpression): ResourceKind | null {
  if (isLiveKitExportNamed(scan.source, node.callee, "Room")) return "room";
  if (isGlobalCtor(scan.source, node.callee, "WebSocket")) return "websocket";
  if (isGlobalCtor(scan.source, node.callee, "EventSource")) return "eventsource";
  if (isGlobalCtor(scan.source, node.callee, "MediaRecorder")) return "mediarecorder";
  if (isSpeechRecognitionCallee(scan, node.callee)) return "speechrecognition";
  return null;
}

// Check if a callee or reference names a specific export from a LiveKit SDK package (static, aliased, namespace, or dynamic import).
function isLiveKitExportNamed(source: SourceCode, expr: Node, exportName: string): boolean {
  if (liveKitExport(source, expr) === exportName) return true;
  const unwrapped = unwrapExpression(expr);
  const root = unwrapped.type === "MemberExpression" ? unwrapExpression(unwrapped.object) : unwrapped;
  if (root.type !== "Identifier") return false;
  const binding = importBinding(source, root);
  if (binding !== null && LIVEKIT_PACKAGES.has(binding.source)) {
    return binding.imported === "*" ? getPropertyName(unwrapped) === exportName : binding.imported === exportName;
  }
  return isDynamicLiveKitExport(source, root, unwrapped, exportName);
}

// Check dynamic `await import("@livekit/rtc-node")` destructuring or namespace binding.
function isDynamicLiveKitExport(source: SourceCode, root: Identifier, full: Node, exportName: string): boolean {
  const decl = findVariable(source.getScope(root), root.name)?.defs[0]?.node;
  if (decl?.type !== "VariableDeclarator" || decl.init?.type !== "AwaitExpression") return false;
  const loaded = decl.init.argument;
  if (
    loaded.type !== "ImportExpression" ||
    loaded.source.type !== "Literal" ||
    typeof loaded.source.value !== "string" ||
    !LIVEKIT_PACKAGES.has(loaded.source.value)
  ) {
    return false;
  }
  if (decl.id.type !== "ObjectPattern") return getPropertyName(full) === exportName;
  const entry = decl.id.properties.find(
    (prop) => prop.type === "Property" && prop.value.type === "Identifier" && prop.value.name === root.name,
  );
  return entry !== undefined && getPropertyName(entry) === exportName;
}

// Check if a callee refers to an unshadowed or ambient-declared global constructor (optionally on window/globalThis/self).
function isGlobalCtor(source: SourceCode, callee: Node, ctorName: string): boolean {
  const unwrapped = unwrapChain(callee);
  if (unwrapped.type === "Identifier" && unwrapped.name === ctorName) {
    return isGlobalOrAmbientBinding(source, unwrapped);
  }
  if (unwrapped.type === "MemberExpression" && getPropertyName(unwrapped) === ctorName) {
    const owner = unwrapExpression(unwrapped.object);
    return owner.type === "Identifier" && GLOBAL_OWNERS.has(owner.name);
  }
  return false;
}

// Return true if `id` is an unshadowed global or an ambient TypeScript `declare` binding.
function isGlobalOrAmbientBinding(source: SourceCode, id: Identifier): boolean {
  if (isUnshadowedGlobal(source, id)) return true;
  const variable = findVariable(source.getScope(id), id.name);
  if (variable === null || variable.defs.length === 0) return true;
  return variable.defs.every((def) => {
    const node = def.node;
    if (node.type === "VariableDeclarator" && node.init === null) {
      const decl = parentOf(node);
      return decl?.type === "VariableDeclaration" && (decl as { declare?: boolean }).declare === true;
    }
    return node.type === "TSDeclareFunction" || (node as { declare?: boolean }).declare === true;
  });
}

// Check if a callee refers to SpeechRecognition / webkitSpeechRecognition (directly, ambient, or via a local ctor alias/getter).
function isSpeechRecognitionCallee(scan: FileScan, callee: Node): boolean {
  if (isGlobalCtor(scan.source, callee, "SpeechRecognition") || isGlobalCtor(scan.source, callee, "webkitSpeechRecognition")) {
    return true;
  }
  const unwrapped = unwrapChain(callee);
  if (unwrapped.type !== "Identifier") return false;
  const binding = findVariable(scan.source.getScope(unwrapped), unwrapped.name);
  const defNode = binding?.defs[0]?.node;
  if (defNode?.type !== "VariableDeclarator" || defNode.init === null) return false;
  return mentionsSpeechRecognition(scan, defNode.init, true);
}

// Check whether an expression references SpeechRecognition or webkitSpeechRecognition (following local getters/arrows).
function mentionsSpeechRecognition(scan: FileScan, node: Node, followCalls: boolean): boolean {
  let found = false;
  walkNodes(node, (child) => {
    if (isSpeechRecognitionToken(child)) {
      found = true;
      return true;
    }
    if (followCalls && child.type === "CallExpression") {
      const fn = resolveCallable(scan, child.callee);
      if (fn !== null && fn.body !== null && mentionsSpeechRecognition(scan, fn.body, false)) {
        found = true;
        return true;
      }
    }
    return false;
  });
  return found;
}

// Check whether a single AST node is a SpeechRecognition identifier or string literal.
function isSpeechRecognitionToken(node: Node): boolean {
  return (
    (node.type === "Identifier" && SPEECH_RECOGNITION_NAMES.has(node.name)) ||
    (node.type === "Literal" && typeof node.value === "string" && SPEECH_RECOGNITION_NAMES.has(node.value))
  );
}

// Check if a creation is a single constant instance (readonly class field or useState lazy initializer).
function isConstantSingleInstance(source: SourceCode, creation: ESTree.NewExpression): boolean {
  const outer = outerExpression(creation);
  const parent = parentOf(outer);
  if (parent?.type === "PropertyDefinition" && parent.readonly === true) return true;
  if (parent?.type === "ArrowFunctionExpression" && parent.body === outer) {
    const call = parentOf(outerExpression(parent));
    if (call?.type === "CallExpression" && reactHook(source, call.callee, "useState")) return true;
  }
  return false;
}

// Find the local variable binding directly receiving a `new ...()` expression (including through `??`, `||`, or `? :`).
function findInstanceVariable(source: SourceCode, creation: ESTree.NewExpression): TsVariable | null {
  let current: Node = outerExpression(creation);
  for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
    if (
      (parent.type === "LogicalExpression" && (parent.operator === "??" || parent.operator === "||")) ||
      (parent.type === "ConditionalExpression" && (parent.consequent === current || parent.alternate === current))
    ) {
      current = outerExpression(parent);
      continue;
    }
    if (parent.type === "VariableDeclarator" && parent.init === current && parent.id.type === "Identifier") {
      return (source.getDeclaredVariables(parent) as TsVariable[])[0] ?? null;
    }
    if (parent.type === "AssignmentExpression" && parent.right === current) {
      const left = unwrapExpression(parent.left);
      return left.type === "Identifier" ? resolveVar(source, left) : null;
    }
    break;
  }
  return null;
}

// Find wrapper variables holding the instance (both `const session = { room }` literals and local `session.recorder = recorder` containers).
function findWrapperVariables(
  source: SourceCode,
  instanceVar: TsVariable,
  creatorFn: FunctionNode | null,
): readonly TsVariable[] {
  const wrappers = new Set<TsVariable>();
  for (const ref of instanceVar.references) {
    if (!ref.isRead()) continue;
    const outer = outerExpression(ref.identifier);
    const parent = parentOf(outer);
    const literalWrapper = wrapperFromObjectLiteral(source, outer, parent);
    if (literalWrapper !== null) wrappers.add(literalWrapper);
    const assignedWrapper = wrapperFromMemberAssignment(source, outer, parent, instanceVar, creatorFn);
    if (assignedWrapper !== null) wrappers.add(assignedWrapper);
  }
  return [...wrappers];
}

// Extract `session` from `const session = { room, ... }`.
function wrapperFromObjectLiteral(source: SourceCode, outer: Node, parent: Node | null): TsVariable | null {
  if (parent?.type !== "Property" || parent.value !== outer) return null;
  const obj = parentOf(parent);
  const decl = obj?.type === "ObjectExpression" ? parentOf(outerExpression(obj)) : null;
  if (decl?.type !== "VariableDeclarator" || decl.id.type !== "Identifier") return null;
  return (source.getDeclaredVariables(decl) as TsVariable[])[0] ?? null;
}

// Extract `session` from `session.recorder = recorder` only when `session` is a local container object inside `creatorFn`.
function wrapperFromMemberAssignment(
  source: SourceCode,
  outer: Node,
  parent: Node | null,
  instanceVar: TsVariable,
  creatorFn: FunctionNode | null,
): TsVariable | null {
  if (creatorFn === null || parent?.type !== "AssignmentExpression" || parent.right !== outer) return null;
  const lhs = unwrapExpression(parent.left);
  if (lhs.type !== "MemberExpression" || lhs.object.type !== "Identifier") return null;
  const containerVar = resolveVar(source, lhs.object);
  return containerVar !== null && containerVar !== instanceVar && isLocalToFunction(containerVar, creatorFn)
    ? containerVar
    : null;
}

// Collect all outer mutable slots and any factory-returned receiver variables for an instance.
function collectSlotsAndReceivers(
  scan: FileScan,
  creation: ESTree.NewExpression,
  instanceVar: TsVariable | null,
  wrapperVars: readonly TsVariable[],
): { readonly slots: readonly SlotRef[]; readonly extraReceivers: readonly TsVariable[] } {
  const { source } = scan;
  const creatorFn = enclosingFunction(creation);
  const instanceName = instanceVar?.name ?? "instance";
  const slots: SlotRef[] = [];
  const extraReceivers = new Set<TsVariable>();
  const addSlot = (slot: SlotRef | null): void => {
    if (slot !== null && !slots.some((existing) => sameSlot(existing, slot))) slots.push(slot);
  };

  const outer = outerExpression(creation);
  const directParent = parentOf(outer);
  if (directParent?.type === "AssignmentExpression" && directParent.right === outer) {
    addSlot(slotFromTarget(source, directParent.left, creatorFn, instanceName));
  }

  const trackedVars: TsVariable[] = [...(instanceVar === null ? [] : [instanceVar]), ...wrapperVars];
  for (const tracked of trackedVars) {
    collectDirectAndNestedSlots(scan, tracked, creatorFn, tracked.name, addSlot);
  }

  if (creatorFn !== null) {
    collectReturnedSlots(scan, creatorFn, creation, instanceVar, addSlot, extraReceivers);
  }

  return { slots, extraReceivers: [...extraReceivers] };
}

// Describe a mutable assignment target as a slot reference if it outlives the local creation scope.
function slotFromTarget(source: SourceCode, lhs: Node, creatorFn: FunctionNode | null, instanceName: string): SlotRef | null {
  const target = unwrapExpression(lhs);
  if (target.type === "MemberExpression") return memberSlotFromTarget(source, target, creatorFn, instanceName);
  if (target.type === "Identifier") return variableSlotFromTarget(source, target, creatorFn, instanceName);
  return null;
}

// Build a SlotRef for a member expression (`this.room`, `roomRef.current`, `ROOM.socket`).
function memberSlotFromTarget(
  source: SourceCode,
  target: ESTree.MemberExpression,
  creatorFn: FunctionNode | null,
  instanceName: string,
): SlotRef | null {
  const prop = memberKey(target);
  if (prop === null) return null;
  const obj = unwrapExpression(target.object);
  if (obj.type === "ThisExpression") {
    const cls = enclosingClass(target);
    if (cls === null) return null;
    const display = `this.${prop}`;
    return { kind: "classField", display, guardExample: `${display} !== ${instanceName}`, rootVar: null, propName: prop, classNode: cls };
  }
  if (obj.type !== "Identifier") return null;
  const objVar = resolveVar(source, obj);
  if (objVar === null || (creatorFn !== null && isLocalToFunction(objVar, creatorFn))) return null;
  const display = `${obj.name}.${prop}`;
  const guardExample = obj.name === instanceName ? "" : `${display} !== ${instanceName}`;
  return { kind: "member", display, guardExample, rootVar: objVar, propName: prop, classNode: null };
}

// Build a SlotRef for an outer variable assignment (`activeRoom = room`).
function variableSlotFromTarget(
  source: SourceCode,
  target: Identifier,
  creatorFn: FunctionNode | null,
  instanceName: string,
): SlotRef | null {
  const binding = resolveVar(source, target);
  if (binding === null || (creatorFn !== null && isLocalToFunction(binding, creatorFn))) return null;
  const guardExample = target.name === instanceName ? "" : `${target.name} !== ${instanceName}`;
  return { kind: "variable", display: target.name, guardExample, rootVar: binding, propName: null, classNode: null };
}

// Trace assignments from a variable directly into a slot or into a local wrapper object stored in a slot.
function collectDirectAndNestedSlots(
  scan: FileScan,
  tracked: TsVariable,
  creatorFn: FunctionNode | null,
  label: string,
  addSlot: (slot: SlotRef | null) => void,
): void {
  const { source } = scan;
  for (const ref of tracked.references) {
    if (!ref.isRead()) continue;
    const outer = outerExpression(ref.identifier);
    const parent = parentOf(outer);
    if (parent?.type !== "AssignmentExpression" || parent.right !== outer) continue;
    const direct = slotFromTarget(source, parent.left, creatorFn, label);
    if (direct !== null) {
      addSlot(direct);
      continue;
    }
    const lhs = unwrapExpression(parent.left);
    if (lhs.type === "MemberExpression" && lhs.object.type === "Identifier") {
      const containerVar = resolveVar(source, lhs.object);
      if (containerVar !== null && containerVar !== tracked) {
        collectContainerSlots(source, containerVar, creatorFn, addSlot);
      }
    }
  }
}

// Trace where a local container variable (like `session` in `session.recorder = recorder`) is stored in an outer slot.
function collectContainerSlots(
  source: SourceCode,
  containerVar: TsVariable,
  creatorFn: FunctionNode | null,
  addSlot: (slot: SlotRef | null) => void,
): void {
  for (const ref of containerVar.references) {
    if (!ref.isRead()) continue;
    const outer = outerExpression(ref.identifier);
    const parent = parentOf(outer);
    if (parent?.type === "AssignmentExpression" && parent.right === outer) {
      addSlot(slotFromTarget(source, parent.left, creatorFn, containerVar.name));
    }
  }
}

// Trace when a local helper returns the created instance (directly or via variable) and an in-file caller assigns it to a slot.
function collectReturnedSlots(
  scan: FileScan,
  creatorFn: FunctionNode,
  creation: ESTree.NewExpression,
  instanceVar: TsVariable | null,
  addSlot: (slot: SlotRef | null) => void,
  extraReceivers: Set<TsVariable>,
): void {
  if (creatorFn.body === null) return;
  const returnedProp = findReturnedInstanceProp(creatorFn.body, creation, instanceVar);
  if (returnedProp === null) return;
  const fallbackName = instanceVar?.name ?? "instance";
  for (const call of scan.calls) {
    if (resolveCallable(scan, call.callee) !== creatorFn) continue;
    collectCallerResultSlots(scan.source, call, returnedProp, fallbackName, addSlot, extraReceivers);
  }
}

// Trace where the return value of a helper call (or its `returnedProp` field) is stored into a slot.
function collectCallerResultSlots(
  source: SourceCode,
  call: ESTree.CallExpression,
  returnedProp: string,
  instanceName: string,
  addSlot: (slot: SlotRef | null) => void,
  extraReceivers: Set<TsVariable>,
): void {
  const callerFn = enclosingFunction(call);
  const resultVar = findCallResultVariable(source, call);
  if (resultVar === null) return;
  if (returnedProp === "") extraReceivers.add(resultVar);
  for (const ref of resultVar.references) {
    if (!ref.isRead()) continue;
    const outer = outerExpression(ref.identifier);
    const expr = returnedProp === "" ? outer : memberAccessOf(outer, returnedProp);
    if (expr === null) continue;
    const parent = parentOf(outerExpression(expr));
    if (parent?.type === "AssignmentExpression" && parent.right === outerExpression(expr)) {
      addSlot(slotFromTarget(source, parent.left, callerFn, returnedProp === "" ? resultVar.name : instanceName));
    }
  }
}

// Return "" if the creation/variable is returned directly, or the property name if returned inside `{ prop: ... }`.
function findReturnedInstanceProp(
  body: Node,
  creation: ESTree.NewExpression,
  instanceVar: TsVariable | null,
): string | null {
  const refIds = new Set<Node>(instanceVar === null ? [] : instanceVar.references.map((ref) => ref.identifier));
  if (body.type !== "BlockStatement") {
    return matchReturnedExpression(body, creation, refIds);
  }
  let result: string | null = null;
  walkNodes(body, (node) => {
    if (node.type !== "ReturnStatement" || node.argument === null) return false;
    result = matchReturnedExpression(node.argument, creation, refIds);
    return result !== null;
  });
  return result;
}

// Match a single returned expression against `creation` or `refIds` (directly or wrapped in an object literal).
function matchReturnedExpression(
  expr: Node,
  creation: ESTree.NewExpression,
  refIds: ReadonlySet<Node>,
): string | null {
  const arg = unwrapExpression(expr);
  if (arg === creation || (arg.type === "Identifier" && refIds.has(arg))) return "";
  if (arg.type === "ObjectExpression") return findObjectPropertyHoldingInstance(arg, creation, refIds);
  return null;
}

// Find the property name on an object literal whose value is `creation` or one of `refIds`.
function findObjectPropertyHoldingInstance(
  obj: ESTree.ObjectExpression,
  creation: ESTree.NewExpression,
  refIds: ReadonlySet<Node>,
): string | null {
  for (const prop of obj.properties) {
    if (prop.type !== "Property") continue;
    const val = unwrapExpression(prop.value);
    if (val === creation || (val.type === "Identifier" && refIds.has(val))) return getPropertyName(prop);
  }
  return null;
}

// Find the variable assigned the (possibly awaited) result of a call expression.
function findCallResultVariable(source: SourceCode, call: ESTree.CallExpression): TsVariable | null {
  let current: Node = outerExpression(call);
  const maybeAwait = parentOf(current);
  if (maybeAwait?.type === "AwaitExpression" && maybeAwait.argument === current) {
    current = outerExpression(maybeAwait);
  }
  const parent = parentOf(current);
  if (parent?.type === "VariableDeclarator" && parent.init === current && parent.id.type === "Identifier") {
    return (source.getDeclaredVariables(parent) as TsVariable[])[0] ?? null;
  }
  return null;
}

// Return the enclosing MemberExpression if `node` is accessed with `propName`.
function memberAccessOf(node: Node, propName: string): ESTree.MemberExpression | null {
  const parent = parentOf(node);
  if (parent?.type === "MemberExpression" && unwrapExpression(parent.object) === node && getPropertyName(parent) === propName) {
    return parent;
  }
  return null;
}

// Check whether a slot is actually replaceable (cleared/overwritten elsewhere or created in a repeatable handler/method).
function isReplaceableSlot(scan: FileScan, slot: SlotRef, creation: ESTree.NewExpression): boolean {
  const creatorFn = enclosingFunction(creation);
  const parent = creatorFn === null ? null : parentOf(creatorFn);
  if (parent?.type === "MethodDefinition" && parent.kind === "constructor") {
    return hasOtherSlotWrite(scan, slot, creation, creatorFn, true);
  }
  if (hasOtherSlotWrite(scan, slot, creation, null, false)) return true;
  if (creatorFn === null) return false;
  const effectCall = enclosingEffectCall(scan.source, creatorFn);
  if (effectCall !== null) return !hasEmptyDependencyArray(effectCall);
  return true;
}

// Check whether there is another write to `slot` in the file (optionally requiring a non-nullish replacement write outside `skipFn`).
function hasOtherSlotWrite(
  scan: FileScan,
  slot: SlotRef,
  creation: ESTree.NewExpression,
  skipFn: FunctionNode | null,
  requireNonNullish: boolean,
): boolean {
  for (const assign of scan.assignments) {
    if (
      contains(assign, creation) ||
      (skipFn !== null && enclosingFunction(assign) === skipFn) ||
      !assignmentMatchesSlot(scan.source, assign.left, slot)
    ) {
      continue;
    }
    if (!requireNonNullish || !isNullish(assign.right)) return true;
  }
  return false;
}

// Collect local boolean variables and object-property flags flipped in a useEffect's cleanup (`ignore = true`, `state.live = false`).
function collectEffectCleanupFlags(source: SourceCode, creation: ESTree.NewExpression): EffectCleanupFlags {
  const vars = new Map<TsVariable, boolean>();
  const members = new Map<TsVariable, Map<string, boolean>>();
  const creatorFn = enclosingFunction(creation);
  if (creatorFn === null || enclosingEffectCall(source, creatorFn) === null) return { vars, members };
  const cleanup = findReturnedCleanupFunction(source, creatorFn);
  if (cleanup === null || cleanup.body === null) return { vars, members };
  walkNodes(cleanup.body, (node) => {
    if (node.type !== "AssignmentExpression") return false;
    const rhs = unwrapExpression(node.right);
    if (rhs.type !== "Literal" || typeof rhs.value !== "boolean") return false;
    recordCleanupFlagTarget(source, node.left, rhs.value, creatorFn, vars, members);
    return false;
  });
  return { vars, members };
}

// Record a local identifier or local object property assigned a boolean value inside a useEffect cleanup.
function recordCleanupFlagTarget(
  source: SourceCode,
  lhsNode: Node,
  cleanupValue: boolean,
  creatorFn: FunctionNode,
  vars: Map<TsVariable, boolean>,
  members: Map<TsVariable, Map<string, boolean>>,
): void {
  const lhs = unwrapExpression(lhsNode);
  if (lhs.type === "Identifier") {
    const flagVar = resolveVar(source, lhs);
    if (flagVar !== null && isLocalToFunction(flagVar, creatorFn)) vars.set(flagVar, cleanupValue);
    return;
  }
  if (lhs.type !== "MemberExpression") return;
  const prop = memberKey(lhs);
  const obj = unwrapExpression(lhs.object);
  if (prop === null || obj.type !== "Identifier") return;
  const objVar = resolveVar(source, obj);
  if (objVar === null || !isLocalToFunction(objVar, creatorFn)) return;
  const props = members.get(objVar) ?? new Map<string, boolean>();
  props.set(prop, cleanupValue);
  members.set(objVar, props);
}

// Check if `creation` is inside a re-runnable useEffect(..., [deps]) whose cleanup closes/disconnects/stops the instance.
function findEffectCleanupClose(
  source: SourceCode,
  creation: ESTree.NewExpression,
  instanceVar: TsVariable,
): ESTree.CallExpression | null {
  const creatorFn = enclosingFunction(creation);
  if (creatorFn === null || creatorFn.body === null) return null;
  const effectCall = enclosingEffectCall(source, creatorFn);
  if (effectCall === null || hasEmptyDependencyArray(effectCall) || effectCall.arguments.length < 2) return null;
  const cleanup = findReturnedCleanupFunction(source, creatorFn);
  if (cleanup === null || cleanup.body === null) return null;
  return callsTeardownOnVar(source, cleanup.body, instanceVar) ? effectCall : null;
}

// Find the cleanup function returned directly from a useEffect callback.
function findReturnedCleanupFunction(source: SourceCode, effectFn: FunctionNode): FunctionNode | null {
  if (effectFn.body === null || effectFn.body.type !== "BlockStatement") return null;
  for (const stmt of effectFn.body.body) {
    if (stmt.type === "ReturnStatement" && stmt.argument !== null) {
      const fn = unwrapFunction(source, stmt.argument);
      if (fn !== null) return fn;
    }
  }
  return null;
}

// Check if a function body calls close/disconnect/stop/abort on a given variable.
function callsTeardownOnVar(source: SourceCode, body: Node, targetVar: TsVariable): boolean {
  let found = false;
  walkNodes(body, (node) => {
    if (node.type !== "CallExpression") return false;
    const callee = unwrapChain(node.callee);
    if (callee.type !== "MemberExpression") return false;
    const method = getPropertyName(callee);
    if (method !== null && TEARDOWN_METHODS.has(method) && resolveVar(source, unwrapChain(callee.object)) === targetVar) {
      found = true;
      return true;
    }
    return false;
  });
  return found;
}

// Collect all close/disconnect/stop/end listener attachments for an instance (directly, via slot aliases, and via wiring helpers).
function collectListenersForInstance(scan: FileScan, instance: ResourceInstance): readonly ListenerSite[] {
  const sites: ListenerSite[] = [];
  const seen = new Set<Node>();
  const addSite = (site: ListenerSite | null): void => {
    if (site === null || seen.has(site.node)) return;
    seen.add(site.node);
    sites.push(site);
  };

  const receiverVars: TsVariable[] = [
    ...(instance.instanceVar === null ? [] : [instance.instanceVar]),
    ...instance.extraReceivers,
  ];
  for (const receiverVar of receiverVars) {
    collectVarListeners(scan, instance.kind, receiverVar, null, addSite);
    collectHelperWiredListeners(scan, instance.kind, receiverVar, addSite);
  }
  const creatorFn = enclosingFunction(instance.creation);
  for (const slot of instance.slots) {
    collectSlotListeners(scan, instance.kind, slot, creatorFn, addSite);
  }
  return sites;
}

// Find close listeners attached to references of a variable binding.
function collectVarListeners(
  scan: FileScan,
  kind: ResourceKind,
  receiverVar: TsVariable,
  helperOwner: FunctionNode | null,
  addSite: (site: ListenerSite | null) => void,
): void {
  for (const ref of receiverVar.references) {
    if (ref.isRead()) addSite(extractListenerAtReceiver(scan, kind, ref.identifier, receiverVar, helperOwner));
  }
}

// Find close listeners attached via a local function or class method called with the instance (directly or via `{ room }`).
function collectHelperWiredListeners(
  scan: FileScan,
  kind: ResourceKind,
  instanceVar: TsVariable,
  addSite: (site: ListenerSite | null) => void,
): void {
  for (const ref of instanceVar.references) {
    if (!ref.isRead()) continue;
    const binding = resolveWiredHelperParam(scan, ref.identifier);
    if (binding !== null) collectVarListeners(scan, kind, binding.paramVar, binding.helperFn, addSite);
  }
}

// Resolve `wireRoom(room)`, `this.#wireRoom(room)`, or `wireRoom({ room })` to the helper function and parameter binding.
function resolveWiredHelperParam(
  scan: FileScan,
  identifier: Node,
): { readonly helperFn: FunctionNode; readonly paramVar: TsVariable } | null {
  const outer = outerExpression(identifier);
  const directCall = parentOf(outer);
  if (directCall?.type === "CallExpression") return matchDirectWiredParam(scan, directCall, outer);
  if (directCall?.type === "Property" && directCall.value === outer) return matchDestructuredWiredParam(scan, directCall);
  return null;
}

// Match direct positional argument wiring (`wireRoom(room)` or `this.#wireRoom(room)`).
function matchDirectWiredParam(
  scan: FileScan,
  call: ESTree.CallExpression,
  arg: Node,
): { readonly helperFn: FunctionNode; readonly paramVar: TsVariable } | null {
  const argIndex = call.arguments.indexOf(arg as ESTree.CallExpression["arguments"][number]);
  const helperFn = argIndex < 0 ? null : resolveCallable(scan, call.callee);
  const param = helperFn?.params[argIndex];
  if (helperFn === null || param?.type !== "Identifier") return null;
  const paramVar = (scan.source.getDeclaredVariables(helperFn) as TsVariable[]).find((v) => v.identifiers.includes(param));
  return paramVar === undefined ? null : { helperFn, paramVar };
}

// Match destructured object argument wiring (`wireRoom({ room })` with `function wireRoom({ room })`).
function matchDestructuredWiredParam(
  scan: FileScan,
  prop: Extract<Node, { type: "Property" }>,
): { readonly helperFn: FunctionNode; readonly paramVar: TsVariable } | null {
  const propKey = getPropertyName(prop);
  const obj = parentOf(prop);
  const call = obj?.type === "ObjectExpression" ? parentOf(outerExpression(obj)) : null;
  if (propKey === null || obj?.type !== "ObjectExpression" || call?.type !== "CallExpression") return null;
  const argIndex = call.arguments.indexOf(outerExpression(obj) as ESTree.CallExpression["arguments"][number]);
  const helperFn = argIndex < 0 ? null : resolveCallable(scan, call.callee);
  const param = helperFn?.params[argIndex];
  if (helperFn === null || param?.type !== "ObjectPattern") return null;
  const matchingProp = param.properties.find((entry) => entry.type === "Property" && getPropertyName(entry) === propKey);
  const boundId = matchingProp?.type === "Property" ? unwrapPatternIdentifier(matchingProp.value) : null;
  if (boundId === null) return null;
  const paramVar = (scan.source.getDeclaredVariables(helperFn) as TsVariable[]).find((v) => v.identifiers.includes(boundId));
  return paramVar === undefined ? null : { helperFn, paramVar };
}

// Extract the bound Identifier from a parameter property pattern (including default `AssignmentPattern`).
function unwrapPatternIdentifier(pattern: Node): Identifier | null {
  if (pattern.type === "Identifier") return pattern;
  if (pattern.type === "AssignmentPattern" && pattern.left.type === "Identifier") return pattern.left;
  return null;
}

// Find close listeners attached directly on the slot expression or on a same-function local alias read from that slot.
function collectSlotListeners(
  scan: FileScan,
  kind: ResourceKind,
  slot: SlotRef,
  creatorFn: FunctionNode | null,
  addSite: (site: ListenerSite | null) => void,
): void {
  const info = CLOSE_EVENTS.get(kind);
  if (info === undefined) return;
  if (info.prop !== "") {
    for (const assign of scan.assignments) {
      const target = unwrapExpression(assign.left);
      if (
        target.type !== "MemberExpression" ||
        getPropertyName(target) !== info.prop ||
        !assignmentMatchesSlot(scan.source, target.object, slot) ||
        isNullish(assign.right)
      ) {
        continue;
      }
      const handlers = resolveHandlerNodes(scan, assign.right, null);
      addSite({ node: assign, eventLabel: info.event, handlers, hasAbortSignal: false, receiverVar: null, helperOwner: null });
    }
  }
  for (const call of scan.calls) {
    const callee = unwrapChain(call.callee);
    if (callee.type !== "MemberExpression" || !assignmentMatchesSlot(scan.source, callee.object, slot)) continue;
    const matched = matchAttachCall(scan, kind, getPropertyName(callee), call, null, null);
    if (matched !== null) addSite(matched);
  }
  if (creatorFn !== null) collectSlotAliasListeners(scan, kind, slot, creatorFn, addSite);
}

// Find close listeners attached to local aliases initialized from `slot` inside `creatorFn`.
function collectSlotAliasListeners(
  scan: FileScan,
  kind: ResourceKind,
  slot: SlotRef,
  creatorFn: FunctionNode,
  addSite: (site: ListenerSite | null) => void,
): void {
  for (const decl of scan.declarators) {
    if (
      decl.id.type !== "Identifier" ||
      decl.init === null ||
      enclosingFunction(decl) !== creatorFn ||
      !assignmentMatchesSlot(scan.source, decl.init, slot)
    ) {
      continue;
    }
    const aliasVar = (scan.source.getDeclaredVariables(decl) as TsVariable[])[0];
    if (aliasVar !== undefined) collectVarListeners(scan, kind, aliasVar, null, addSite);
  }
}

// Inspect a receiver node (and any chained `.on().on()` calls) for close listener attachments.
function extractListenerAtReceiver(
  scan: FileScan,
  kind: ResourceKind,
  receiver: Node,
  receiverVar: TsVariable,
  helperOwner: FunctionNode | null,
): ListenerSite | null {
  const info = CLOSE_EVENTS.get(kind);
  if (info === undefined) return null;
  let current: Node = outerExpression(receiver);
  while (true) {
    const member = enclosingMemberAccess(current);
    if (member === null) return null;
    const prop = getPropertyName(member);
    const parent = parentOf(member);
    const propListener = matchPropertyListener(scan, info, prop, member, parent, receiverVar, helperOwner);
    if (propListener !== null) return propListener;
    if (parent?.type !== "CallExpression" || parent.callee !== member) return null;
    const matched = matchAttachCall(scan, kind, prop, parent, receiverVar, helperOwner);
    if (matched !== null) return matched;
    if (kind !== "room" || prop === null || !ROOM_ATTACH_METHODS.has(prop)) return null;
    current = outerExpression(parent);
  }
}

// Return the immediately enclosing MemberExpression whose object is `node` (unwrapping optional chaining).
function enclosingMemberAccess(node: Node): ESTree.MemberExpression | null {
  const chain = parentOf(node)?.type === "ChainExpression" ? (parentOf(node) as Node) : node;
  const member = parentOf(chain);
  return member?.type === "MemberExpression" && unwrapChain(member.object) === unwrapChain(chain) ? member : null;
}

// Match direct event property assignment (`ws.onclose = fn`, `recorder.onstop = fn`, `rec.onend = fn`).
function matchPropertyListener(
  scan: FileScan,
  info: { readonly event: string; readonly prop: string },
  prop: string | null,
  member: ESTree.MemberExpression,
  parent: Node | null,
  receiverVar: TsVariable,
  helperOwner: FunctionNode | null,
): ListenerSite | null {
  if (
    info.prop === "" ||
    prop !== info.prop ||
    parent?.type !== "AssignmentExpression" ||
    parent.left !== member ||
    isNullish(parent.right)
  ) {
    return null;
  }
  const handlers = resolveHandlerNodes(scan, parent.right, helperOwner);
  return { node: parent, eventLabel: info.event, handlers, hasAbortSignal: false, receiverVar, helperOwner };
}

// Match `.on(RoomEvent.Disconnected, fn)` or `.addEventListener("close"|"stop"|"end"|"error", fn, opts?)`.
function matchAttachCall(
  scan: FileScan,
  kind: ResourceKind,
  methodName: string | null,
  call: ESTree.CallExpression,
  receiverVar: TsVariable | null,
  helperOwner: FunctionNode | null,
): ListenerSite | null {
  const info = CLOSE_EVENTS.get(kind);
  const eventArg = call.arguments[0];
  const listenerArg = call.arguments[1];
  if (info === undefined || methodName === null || eventArg === undefined || listenerArg === undefined) return null;

  if (kind === "room" && ROOM_ATTACH_METHODS.has(methodName) && isDisconnectedEventArg(scan.source, eventArg)) {
    const handlers = resolveHandlerNodes(scan, listenerArg, helperOwner);
    return { node: call, eventLabel: "RoomEvent.Disconnected", handlers, hasAbortSignal: false, receiverVar, helperOwner };
  }
  if (kind !== "room" && methodName === "addEventListener" && resolveEventString(scan.source, eventArg) === info.event) {
    const handlers = resolveHandlerNodes(scan, listenerArg, helperOwner);
    return {
      node: call,
      eventLabel: info.event,
      handlers,
      hasAbortSignal: hasSignalOption(scan.source, call.arguments[2], 0),
      receiverVar,
      helperOwner,
    };
  }
  return null;
}

// Check if addEventListener's options argument supplies an AbortSignal (inline, const var, or spread object).
function hasSignalOption(source: SourceCode, arg: Node | undefined, depth: number): boolean {
  if (arg === undefined || depth > MAX_CONST_HOPS) return false;
  const obj = resolveObjectExpression(source, arg);
  if (obj === null) return false;
  return obj.properties.some(
    (prop) =>
      (prop.type === "Property" && getPropertyName(prop) === "signal") ||
      (prop.type === "SpreadElement" && hasSignalOption(source, prop.argument, depth + 1)),
  );
}

// Resolve a listener argument expression to FunctionNodes (inline, local fn, class arrow field, `.bind(this)`, or helper callback).
function resolveHandlerNodes(scan: FileScan, expr: Node, helperOwner: FunctionNode | null): readonly FunctionNode[] {
  const direct = unwrapFunction(scan.source, expr);
  if (direct !== null) return [direct];
  const unwrapped = unwrapBoundCallee(unwrapChain(expr));
  const callable = resolveCallable(scan, unwrapped);
  if (callable !== null) return [callable];
  if (unwrapped.type === "Identifier") {
    const binding = resolveVar(scan.source, unwrapped);
    const ownerFn = binding === null ? null : helperOwner ?? enclosingFunction(unwrapped);
    return binding !== null && ownerFn !== null ? resolveParamCallbacks(scan, ownerFn, binding, null) : [];
  }
  if (unwrapped.type === "MemberExpression") {
    const prop = getPropertyName(unwrapped);
    const objVar = resolveVar(scan.source, unwrapChain(unwrapped.object));
    const ownerFn = helperOwner ?? enclosingFunction(unwrapped);
    if (prop !== null && objVar !== null && ownerFn !== null) return resolveParamCallbacks(scan, ownerFn, objVar, prop);
  }
  return [];
}

// Unwrap `fn.bind(this)` / `this.method.bind(this)` to the underlying bound function expression.
function unwrapBoundCallee(expr: Node): Node {
  if (expr.type === "CallExpression") {
    const callee = unwrapChain(expr.callee);
    if (callee.type === "MemberExpression" && getPropertyName(callee) === "bind") {
      return unwrapChain(callee.object);
    }
  }
  return expr;
}

// Resolve a callback passed via a helper parameter (either `cb` or `handlers.onEnded`) across in-file call sites.
function resolveParamCallbacks(
  scan: FileScan,
  helperFn: FunctionNode,
  paramVar: TsVariable,
  propName: string | null,
): readonly FunctionNode[] {
  const paramIndex = findParameterIndex(helperFn, paramVar);
  if (paramIndex < 0) return [];
  const results = new Set<FunctionNode>();
  for (const call of scan.calls) {
    if (resolveCallable(scan, call.callee) !== helperFn) continue;
    const arg = call.arguments[paramIndex];
    if (arg === undefined) continue;
    for (const fn of extractCallbackFromArg(scan, arg, propName)) results.add(fn);
  }
  return [...results];
}

// Extract callback FunctionNode(s) from a call argument (directly or via an object literal property).
function extractCallbackFromArg(scan: FileScan, arg: Node, propName: string | null): readonly FunctionNode[] {
  const unwrapped = unwrapBoundCallee(unwrapExpression(arg));
  if (propName === null) {
    const fn = unwrapFunction(scan.source, unwrapped) ?? resolveCallable(scan, unwrapped);
    return fn === null ? [] : [fn];
  }
  const objExpr = resolveObjectExpression(scan.source, unwrapped);
  if (objExpr === null) return [];
  for (const prop of objExpr.properties) {
    if (prop.type !== "Property" || getPropertyName(prop) !== propName) continue;
    const val = unwrapBoundCallee(unwrapExpression(prop.value));
    const fn = unwrapFunction(scan.source, val) ?? resolveCallable(scan, val);
    if (fn !== null) return [fn];
  }
  return [];
}

// Check whether the listener mutates shared/outer state or calls shared teardown/close helpers.
function mutatesOuterStateOrTearsDown(
  scan: FileScan,
  handler: FunctionNode,
  instance: ResourceInstance,
  helperOwner: FunctionNode | null,
): boolean {
  if (handler.body === null) return false;
  return nodeHasHarmfulOuterEffect(scan, handler.body, helperOwner ?? handler, instance);
}

// Check whether any executable AST node under `root` mutates outer state or invokes a harmful outer call (skipping uninvoked local fn definitions).
function nodeHasHarmfulOuterEffect(
  scan: FileScan,
  root: Node,
  boundary: FunctionNode,
  instance: ResourceInstance,
): boolean {
  let harmful = false;
  const step = (node: Node): boolean => {
    if (isSkippedTypeOrUninvokedDecl(node)) return false;
    if (
      (node.type === "AssignmentExpression" && isOuterMutation(scan.source, node.left, boundary, instance)) ||
      (node.type === "UpdateExpression" && isOuterMutation(scan.source, node.argument, boundary, instance)) ||
      (node.type === "CallExpression" && isHarmfulOuterCall(scan, node, boundary, instance))
    ) {
      harmful = true;
      return true;
    }
    return forEachOwnAstChild(node, step, (key) => key !== "tokens" && key !== "comments");
  };
  step(root);
  return harmful;
}

// Skip pure TS type nodes and uninvoked local function declarations / variable-function initializers during effect walks.
function isSkippedTypeOrUninvokedDecl(node: Node): boolean {
  if (isPureTypeNode(node) || node.type === "FunctionDeclaration") return true;
  return node.type === "VariableDeclarator" && node.init !== null && isFunction(unwrapExpression(node.init));
}

// Check if an assignment or update target mutates shared state outside the local handler and per-attempt creator scope.
function isOuterMutation(source: SourceCode, target: Node, boundary: FunctionNode, instance: ResourceInstance): boolean {
  const unwrapped = unwrapExpression(target);
  if (unwrapped.type === "Identifier") {
    const binding = resolveVar(source, unwrapped);
    return (
      binding !== null &&
      !isLocalToFunction(binding, boundary) &&
      binding !== instance.instanceVar &&
      !isPerAttemptLocalVar(binding, instance)
    );
  }
  if (unwrapped.type === "MemberExpression") {
    const obj = unwrapExpression(unwrapped.object);
    if (obj.type === "ThisExpression") return true;
    const rootVar = resolveRootVariable(source, unwrapped);
    if (
      rootVar === null ||
      rootVar === instance.instanceVar ||
      instance.wrapperVars.includes(rootVar) ||
      isPerAttemptLocalVar(rootVar, instance)
    ) {
      return false;
    }
    return !isLocalToFunction(rootVar, boundary);
  }
  return false;
}

// Check if `binding` is a per-attempt data variable declared inside the resource's creator function (not a tracked slot or callback param).
function isPerAttemptLocalVar(binding: TsVariable, instance: ResourceInstance): boolean {
  const creatorFn = enclosingFunction(instance.creation);
  if (
    creatorFn === null ||
    !isLocalToFunction(binding, creatorFn) ||
    instance.slots.some((slot) => slot.rootVar === binding)
  ) {
    return false;
  }
  return binding.defs.length > 0 && binding.defs.every((def) => def.node.type === "VariableDeclarator");
}

// Check if a call inside the close listener invokes an outer state setter, teardown, or impure shared callback.
function isHarmfulOuterCall(
  scan: FileScan,
  call: ESTree.CallExpression,
  boundary: FunctionNode,
  instance: ResourceInstance,
): boolean {
  const localFn = resolveCallable(scan, call.callee);
  if (localFn !== null && isPureLocalFunction(scan, localFn, new Set())) return false;
  const callee = unwrapChain(call.callee);
  if (callee.type === "Identifier") return isHarmfulIdentifierCall(scan.source, callee, boundary);
  if (callee.type === "MemberExpression") return isHarmfulMemberCall(scan.source, callee, boundary, instance);
  return false;
}

// Check if a local function performs only pure computation (no outer writes, no `this` writes, no impure calls).
function isPureLocalFunction(scan: FileScan, fn: FunctionNode, seen: Set<FunctionNode>): boolean {
  if (fn.body === null || seen.has(fn)) return false;
  seen.add(fn);
  let impure = false;
  walkNodes(fn.body, (node) => {
    if (nodeIsImpureInFunction(scan, node, fn, seen)) {
      impure = true;
      return true;
    }
    return false;
  });
  return !impure;
}

// Check whether a single node inside `fn` performs an impure mutation or non-pure call.
function nodeIsImpureInFunction(scan: FileScan, node: Node, fn: FunctionNode, seen: Set<FunctionNode>): boolean {
  if (node.type === "AssignmentExpression" || node.type === "UpdateExpression") {
    const target = node.type === "AssignmentExpression" ? unwrapExpression(node.left) : unwrapExpression(node.argument);
    const root = resolveRootVariable(scan.source, target);
    return root === null || !isLocalToFunction(root, fn);
  }
  if (node.type !== "CallExpression") return false;
  const callee = unwrapChain(node.callee);
  if (callee.type === "Identifier") {
    if (PURE_GLOBAL_BUILTINS.has(callee.name)) return false;
    const nested = resolveCallable(scan, callee);
    return nested === null || !isPureLocalFunction(scan, nested, seen);
  }
  if (callee.type === "MemberExpression") {
    const obj = unwrapChain(callee.object);
    if (obj.type === "Identifier" && BENIGN_OBJECT_OWNERS.has(obj.name)) return false;
    const root = resolveRootVariable(scan.source, callee.object);
    return root === null || !isLocalToFunction(root, fn);
  }
  return true;
}

// Check if a bare identifier call invokes an outer state setter or shared teardown helper.
function isHarmfulIdentifierCall(source: SourceCode, callee: Identifier, boundary: FunctionNode): boolean {
  if (
    BENIGN_GLOBAL_CALLS.has(callee.name) ||
    ACTIVE_PREDICATE_NAME.test(callee.name) ||
    STALE_PREDICATE_NAME.test(callee.name)
  ) {
    return false;
  }
  const binding = resolveVar(source, callee);
  return binding !== null && !isLocalToFunction(binding, boundary);
}

// Check if a member call invokes an outer state setter, method on `this`, or teardown helper.
function isHarmfulMemberCall(
  source: SourceCode,
  callee: ESTree.MemberExpression,
  boundary: FunctionNode,
  instance: ResourceInstance,
): boolean {
  const prop = memberKey(callee);
  if (
    prop === null ||
    BENIGN_MEMBER_METHODS.has(prop) ||
    ACTIVE_PREDICATE_NAME.test(prop) ||
    STALE_PREDICATE_NAME.test(prop)
  ) {
    return false;
  }
  const obj = unwrapChain(callee.object);
  if (obj.type === "Identifier" && BENIGN_OBJECT_OWNERS.has(obj.name)) return false;
  if (obj.type === "ThisExpression") return true;
  const rootVar = resolveRootVariable(source, callee.object);
  return (
    rootVar !== null &&
    !isLocalToFunction(rootVar, boundary) &&
    !isPerAttemptLocalVar(rootVar, instance) &&
    (rootVar !== instance.instanceVar || TEARDOWN_METHODS.has(prop))
  );
}

// Check whether a close listener is protected by any of the recognized guard families.
function isListenerGuarded(scan: FileScan, instance: ResourceInstance, site: ListenerSite): boolean {
  if (site.hasAbortSignal || isDetachedBeforeTeardown(scan, instance, site) || site.handlers.length === 0) return true;
  const memo = new Map<FunctionNode, boolean>();
  return site.handlers.every((handler) =>
    isHandlerFunctionGuarded(scan, instance, site, handler, site.helperOwner ?? handler, new Set(), memo),
  );
}

// Check whether every harmful outer mutation/call in `handler` is dominated by a valid guard or delegated to guarded helpers.
function isHandlerFunctionGuarded(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  handler: FunctionNode,
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  const cached = memo.get(handler);
  if (cached !== undefined) return cached;
  if (handler.body === null || activeStack.has(handler)) return false;
  activeStack.add(handler);
  const result =
    handler.body.type !== "BlockStatement"
      ? isExpressionGuarded(scan, instance, site, handler.body, boundary, activeStack, memo)
      : isBlockGuarded(scan, instance, site, handler.body.body, boundary, activeStack, memo);
  activeStack.delete(handler);
  memo.set(handler, result);
  return result;
}

// Verify that every statement in a block is benign, dominated by an earlier stale early-exit guard, wrapped in a guard, or delegated to guarded helpers.
function isBlockGuarded(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  statements: readonly ESTree.Statement[],
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  for (const stmt of statements) {
    if (isDominatingStaleEarlyExit(scan, instance, site, stmt, boundary)) return true;
    if (isStatementSafe(scan, instance, site, stmt, boundary, activeStack, memo)) continue;
    return false;
  }
  return true;
}

// Check if `stmt` is an early-exit stale guard (`if (slot !== inst) return;`) whose stale consequent performs no harmful outer mutation.
function isDominatingStaleEarlyExit(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  stmt: ESTree.Statement,
  boundary: FunctionNode,
): boolean {
  return (
    stmt.type === "IfStatement" &&
    stmt.alternate === null &&
    unconditionallyTerminates(stmt.consequent) &&
    guardPolarityOf(scan, instance, site, stmt.test, createPolarityVisit()) === "stale" &&
    !nodeHasHarmfulOuterEffect(scan, stmt.consequent, boundary, instance)
  );
}

// Check if a single statement is either guarded or performs no harmful outer effect.
function isStatementSafe(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  stmt: ESTree.Statement,
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  if (stmt.type === "IfStatement") return isIfStatementSafe(scan, instance, site, stmt, boundary, activeStack, memo);
  if (stmt.type === "BlockStatement") return isBlockGuarded(scan, instance, site, stmt.body, boundary, activeStack, memo);
  if (stmt.type === "SwitchStatement") {
    return stmt.cases.every((entry) => isBlockGuarded(scan, instance, site, entry.consequent, boundary, activeStack, memo));
  }
  if (stmt.type === "TryStatement") return isTryStatementSafe(scan, instance, site, stmt, boundary, activeStack, memo);
  if (
    (stmt.type === "ExpressionStatement" &&
      isExpressionGuarded(scan, instance, site, stmt.expression, boundary, activeStack, memo)) ||
    (stmt.type === "ReturnStatement" &&
      stmt.argument !== null &&
      isExpressionGuarded(scan, instance, site, stmt.argument, boundary, activeStack, memo))
  ) {
    return true;
  }
  return !nodeHasHarmfulOuterEffect(scan, stmt, boundary, instance);
}

// Validate `if / else` statements using guard polarity (`active` protects consequent; `stale` protects alternate; neutral recurses into both).
function isIfStatementSafe(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  stmt: ESTree.IfStatement,
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  const polarity = guardPolarityOf(scan, instance, site, stmt.test, createPolarityVisit());
  if (polarity === "active") {
    return stmt.alternate === null || isStatementSafe(scan, instance, site, stmt.alternate, boundary, activeStack, memo);
  }
  if (polarity === "stale") {
    return isStatementSafe(scan, instance, site, stmt.consequent, boundary, activeStack, memo);
  }
  const consequentOk = isStatementSafe(scan, instance, site, stmt.consequent, boundary, activeStack, memo);
  const alternateOk =
    stmt.alternate === null || isStatementSafe(scan, instance, site, stmt.alternate, boundary, activeStack, memo);
  return consequentOk && alternateOk;
}

// Validate try/catch/finally statements by checking every sub-block.
function isTryStatementSafe(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  stmt: ESTree.TryStatement,
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  const tryOk = isBlockGuarded(scan, instance, site, stmt.block.body, boundary, activeStack, memo);
  const catchOk =
    stmt.handler === null || isBlockGuarded(scan, instance, site, stmt.handler.body.body, boundary, activeStack, memo);
  const finOk =
    stmt.finalizer === null || isBlockGuarded(scan, instance, site, stmt.finalizer.body, boundary, activeStack, memo);
  return tryOk && catchOk && finOk;
}

// Check if an expression guards its outer effects via polarity-sound logical/ternary ops, functional state updater, or guarded helper delegation.
function isExpressionGuarded(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  expr: Node,
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  const unwrapped = unwrapExpression(expr);
  if (unwrapped.type === "LogicalExpression") {
    const polarity = guardPolarityOf(scan, instance, site, unwrapped.left, createPolarityVisit());
    if ((unwrapped.operator === "&&" && polarity === "active") || (unwrapped.operator === "||" && polarity === "stale")) {
      return true;
    }
  }
  if (unwrapped.type === "ConditionalExpression") {
    return isConditionalExpressionGuarded(scan, instance, site, unwrapped, boundary, activeStack, memo);
  }
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "void") {
    return isExpressionGuarded(scan, instance, site, unwrapped.argument, boundary, activeStack, memo);
  }
  if (unwrapped.type === "CallExpression" && isGuardedStateUpdaterCall(scan, instance, site, unwrapped)) return true;
  return isExpressionDelegatedToGuardedHelpers(scan, instance, site, unwrapped, boundary, activeStack, memo);
}

// Validate a ternary `test ? consequent : alternate`: the stale branch must perform no harmful outer effect.
function isConditionalExpressionGuarded(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  expr: ESTree.ConditionalExpression,
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  const polarity = guardPolarityOf(scan, instance, site, expr.test, createPolarityVisit());
  if (polarity === "active") {
    return (
      !nodeHasHarmfulOuterEffect(scan, expr.alternate, boundary, instance) ||
      isExpressionGuarded(scan, instance, site, expr.alternate, boundary, activeStack, memo)
    );
  }
  if (polarity === "stale") {
    return (
      !nodeHasHarmfulOuterEffect(scan, expr.consequent, boundary, instance) ||
      isExpressionGuarded(scan, instance, site, expr.consequent, boundary, activeStack, memo)
    );
  }
  return false;
}

// Check if a call is a state setter (`setCall(cur => cur.room === room ? ... : cur)`) whose updater checks instance identity.
function isGuardedStateUpdaterCall(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  call: ESTree.CallExpression,
): boolean {
  const callee = unwrapChain(call.callee);
  const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? memberKey(callee) : null;
  if (name === null || !SETTER_OR_DISPATCH_NAME.test(name)) return false;
  const firstArg = call.arguments[0];
  const updater = firstArg === undefined ? null : unwrapFunction(scan.source, firstArg);
  if (updater === null || updater.body === null || updater.params[0]?.type !== "Identifier") return false;
  const paramVar = (scan.source.getDeclaredVariables(updater) as TsVariable[]).find((v) =>
    v.identifiers.includes(updater.params[0] as Identifier),
  );
  if (paramVar === undefined) return false;
  return updaterChecksInstanceIdentity(scan.source, updater.body, paramVar, collectInstanceVars(instance, site));
}

// Check whether a functional state updater body compares a property of its state parameter against the instance variable.
function updaterChecksInstanceIdentity(
  source: SourceCode,
  body: Node,
  stateParam: TsVariable,
  instanceVars: ReadonlySet<TsVariable>,
): boolean {
  let found = false;
  walkNodes(body, (node) => {
    if (node.type !== "BinaryExpression" || !EQUALITY_OPS.has(node.operator) || node.left.type === "PrivateIdentifier") {
      return false;
    }
    const leftInst = matchesInstanceOrWrapper(source, node.left, instanceVars);
    const rightInst = matchesInstanceOrWrapper(source, node.right, instanceVars);
    if (!leftInst && !rightInst) return false;
    const other = unwrapChain(leftInst ? node.right : node.left);
    if (other.type === "MemberExpression" && resolveRootVariable(source, other.object) === stateParam) {
      found = true;
      return true;
    }
    return false;
  });
  return found;
}

// Check if an expression has no direct outer mutations and every harmful outer call resolves to a guarded local helper or class method.
function isExpressionDelegatedToGuardedHelpers(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  expr: Node,
  boundary: FunctionNode,
  activeStack: Set<FunctionNode>,
  memo: Map<FunctionNode, boolean>,
): boolean {
  if (hasDirectOuterMutation(scan.source, expr, boundary, instance)) return false;
  const callees = collectHarmfulDelegatedCallees(scan, expr, boundary, instance);
  if (callees === null || callees.length === 0) return false;
  return callees.every(({ call, fn }) => {
    const delegatedInstance = instanceWithPassedParams(scan.source, fn, call, instance, site);
    const calleeMemo = delegatedInstance === instance ? memo : new Map<FunctionNode, boolean>();
    return isHandlerFunctionGuarded(scan, delegatedInstance, site, fn, fn, activeStack, calleeMemo);
  });
}

// Extend `instance.wrapperVars` with parameters of `fn` that receive an instance or wrapper variable at `call`.
function instanceWithPassedParams(
  source: SourceCode,
  fn: FunctionNode,
  call: ESTree.CallExpression,
  instance: ResourceInstance,
  site: ListenerSite,
): ResourceInstance {
  const known = collectInstanceVars(instance, site);
  const extra = new Set<TsVariable>(instance.wrapperVars);
  const declared = source.getDeclaredVariables(fn) as TsVariable[];
  let added = false;
  for (let i = 0; i < call.arguments.length; i += 1) {
    const arg = call.arguments[i];
    const param = fn.params[i];
    if (arg === undefined || param?.type !== "Identifier" || !matchesInstanceOrWrapper(source, arg, known)) continue;
    const paramVar = declared.find((v) => v.identifiers.includes(param));
    if (paramVar !== undefined && !extra.has(paramVar)) {
      extra.add(paramVar);
      added = true;
    }
  }
  return added ? { ...instance, wrapperVars: [...extra] } : instance;
}

// Collect all harmful outer calls in `root` that resolve to local helpers/methods; return null if any harmful call is unresolvable.
function collectHarmfulDelegatedCallees(
  scan: FileScan,
  root: Node,
  boundary: FunctionNode,
  instance: ResourceInstance,
): readonly { readonly call: ESTree.CallExpression; readonly fn: FunctionNode }[] | null {
  const callees: { readonly call: ESTree.CallExpression; readonly fn: FunctionNode }[] = [];
  let unresolved = false;
  const step = (node: Node): boolean => {
    if (isSkippedTypeOrUninvokedDecl(node)) return false;
    if (node.type === "CallExpression" && isHarmfulOuterCall(scan, node, boundary, instance)) {
      const target = resolveCallable(scan, node.callee);
      if (target === null) {
        unresolved = true;
        return true;
      }
      callees.push({ call: node, fn: target });
      return false;
    }
    return forEachOwnAstChild(node, step, (key) => key !== "tokens" && key !== "comments");
  };
  step(root);
  return unresolved ? null : callees;
}

// Check whether a node directly mutates outer bindings or properties without delegating.
function hasDirectOuterMutation(
  source: SourceCode,
  root: Node,
  boundary: FunctionNode,
  instance: ResourceInstance,
): boolean {
  let mutated = false;
  const step = (node: Node): boolean => {
    if (isSkippedTypeOrUninvokedDecl(node)) return false;
    if (
      (node.type === "AssignmentExpression" && isOuterMutation(source, node.left, boundary, instance)) ||
      (node.type === "UpdateExpression" && isOuterMutation(source, node.argument, boundary, instance))
    ) {
      mutated = true;
      return true;
    }
    return forEachOwnAstChild(node, step, (key) => key !== "tokens" && key !== "comments");
  };
  step(root);
  return mutated;
}

// Create an empty cycle-detection visit tracker for guard polarity evaluation.
function createPolarityVisit(): PolarityVisit {
  return { seenFns: new Set(), seenVars: new Set() };
}

// Determine the guard polarity of a conditional test: `"active"` (true only when current), `"stale"` (true when superseded), or `null`.
function guardPolarityOf(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  expr: Node,
  visit: PolarityVisit,
): GuardPolarity {
  const unwrapped = unwrapChain(expr);
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "!") {
    return invertPolarity(guardPolarityOf(scan, instance, site, unwrapped.argument, visit));
  }
  if (unwrapped.type === "LogicalExpression") {
    return logicalGuardPolarity(scan, instance, site, unwrapped, visit);
  }
  if (unwrapped.type === "BinaryExpression" && EQUALITY_OPS.has(unwrapped.operator) && unwrapped.left.type !== "PrivateIdentifier") {
    return binaryGuardPolarity(scan, instance, site, unwrapped, visit);
  }
  if (unwrapped.type === "CallExpression") return predicateCallPolarity(scan, unwrapped, instance, site, visit);
  if (unwrapped.type === "Identifier") return identifierGuardPolarity(scan, unwrapped, instance, site, visit);
  if (unwrapped.type === "MemberExpression") return memberGuardPolarity(scan.source, unwrapped, instance);
  return null;
}

// Invert guard polarity across logical negation `!`.
function invertPolarity(polarity: GuardPolarity): GuardPolarity {
  if (polarity === "active") return "stale";
  if (polarity === "stale") return "active";
  return null;
}

// Compute polarity across `&&` (preserves `"active"` only) and `||` (preserves `"stale"` only).
function logicalGuardPolarity(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  expr: ESTree.LogicalExpression,
  visit: PolarityVisit,
): GuardPolarity {
  const left = guardPolarityOf(scan, instance, site, expr.left, visit);
  const right = guardPolarityOf(scan, instance, site, expr.right, visit);
  switch (expr.operator) {
    case "&&":
      return left === "active" || right === "active" ? "active" : null;
    case "||":
      return left === "stale" || right === "stale" ? "stale" : null;
    case "??":
      return null;
  }
}

// Compute polarity of an equality check (`slot === inst`, `gen !== genRef.current`, or explicit `flag === true` / `flag === false`).
function binaryGuardPolarity(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  expr: Extract<Node, { type: "BinaryExpression" }>,
  visit: PolarityVisit,
): GuardPolarity {
  const boolLit = booleanLiteralComparisonPolarity(scan, instance, site, expr, visit);
  if (boolLit !== null) return boolLit;
  const isGuard =
    isInstanceSlotComparison(scan.source, expr.left, expr.right, instance, site) ||
    isGenerationComparison(scan, expr.left, expr.right);
  if (!isGuard) return null;
  return expr.operator === "===" || expr.operator === "==" ? "active" : "stale";
}

// Evaluate explicit boolean comparisons (`cancelled === true`, `stale() === false`, `mountedRef.current === false`).
function booleanLiteralComparisonPolarity(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  expr: Extract<Node, { type: "BinaryExpression" }>,
  visit: PolarityVisit,
): GuardPolarity {
  const leftVal = booleanLiteralValue(expr.left);
  const rightVal = booleanLiteralValue(expr.right);
  if ((leftVal === null) === (rightVal === null)) return null;
  const lit = leftVal ?? rightVal;
  if (lit === null) return null;
  const other = leftVal !== null ? expr.right : expr.left;
  const inner = guardPolarityOf(scan, instance, site, other, visit);
  if (inner === null) return null;
  const equalsTrue = (expr.operator === "===" || expr.operator === "==") ? lit : !lit;
  return equalsTrue ? inner : invertPolarity(inner);
}

// Extract the boolean value if `node` unwraps to a boolean literal (`true` or `false`), else null.
function booleanLiteralValue(node: Node): boolean | null {
  const unwrapped = unwrapExpression(node);
  return unwrapped.type === "Literal" && typeof unwrapped.value === "boolean" ? unwrapped.value : null;
}

// Compute polarity of a bare identifier guard (cycle-safe const alias resolution and mutable flag validation).
function identifierGuardPolarity(
  scan: FileScan,
  id: Identifier,
  instance: ResourceInstance,
  site: ListenerSite,
  visit: PolarityVisit,
): GuardPolarity {
  const binding = resolveVar(scan.source, id);
  if (binding === null || visit.seenVars.has(binding)) return null;
  const resolved = resolveConstExpr(scan.source, id);
  if (resolved !== id) {
    visit.seenVars.add(binding);
    const aliased = guardPolarityOf(scan, instance, site, resolved, visit);
    visit.seenVars.delete(binding);
    return aliased;
  }
  const cleanupVal = instance.cleanupFlags.vars.get(binding);
  if (cleanupVal !== undefined) return cleanupVal ? "stale" : "active";
  if (!isMutableFlagBinding(binding)) return null;
  if (ACTIVE_FLAG_NAME.test(id.name)) return "active";
  return STALE_FLAG_NAME.test(id.name) ? "stale" : null;
}

// Verify a bare flag variable is mutable (`let` or `var`), rejecting frozen `const [ended, setEnded] = useState(false)` snapshots.
function isMutableFlagBinding(binding: TsVariable): boolean {
  if (binding.defs.length === 0) return false;
  return binding.defs.some((def) => {
    if (def.node.type !== "VariableDeclarator") return false;
    const decl = parentOf(def.node);
    return decl?.type === "VariableDeclaration" && decl.kind !== "const";
  });
}

// Compute polarity of a member expression flag (cleanup object flags, ref flags, `this.#closed`, `signal.aborted`, excluding media properties).
function memberGuardPolarity(
  source: SourceCode,
  member: ESTree.MemberExpression,
  instance: ResourceInstance,
): GuardPolarity {
  const prop = memberKey(member);
  if (prop === null) return null;
  const obj = unwrapChain(member.object);
  if (obj.type === "Identifier") {
    const objVar = resolveVar(source, obj);
    const cleanupVal = objVar === null ? undefined : instance.cleanupFlags.members.get(objVar)?.get(prop);
    if (cleanupVal !== undefined) return cleanupVal ? "stale" : "active";
    if (prop === "current") return flagPolarityByName(obj.name.replace(/Ref$/u, ""));
  }
  if (isMediaObjectMember(member.object)) return null;
  return flagPolarityByName(prop.replace(/^#/u, ""));
}

// Classify a flag identifier name as `"active"`, `"stale"`, or `null`.
function flagPolarityByName(name: string): GuardPolarity {
  if (ACTIVE_FLAG_NAME.test(name)) return "active";
  return STALE_FLAG_NAME.test(name) ? "stale" : null;
}

// Compute polarity of a guard predicate call (`stale()`, `isCurrent(room)`, `this.isCurrentRoom(room)`, `isStillOurs()`).
function predicateCallPolarity(
  scan: FileScan,
  call: ESTree.CallExpression,
  instance: ResourceInstance,
  site: ListenerSite,
  visit: PolarityVisit,
): GuardPolarity {
  const fn = resolveCallable(scan, call.callee);
  if (fn !== null && fn.body !== null) {
    const bodyPolarity = predicateBodyPolarity(scan, fn, call, instance, site, visit);
    if (bodyPolarity !== null) return bodyPolarity;
  }
  const callee = unwrapChain(call.callee);
  const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? memberKey(callee) : null;
  if (name === null) return null;
  const stripped = name.replace(/^#/u, "");
  if (ACTIVE_PREDICATE_NAME.test(stripped)) return "active";
  return STALE_PREDICATE_NAME.test(stripped) ? "stale" : null;
}

// Determine the guard polarity returned by a local function or class method predicate body (cycle-safe via `visit.seenFns`).
function predicateBodyPolarity(
  scan: FileScan,
  fn: FunctionNode,
  call: ESTree.CallExpression,
  instance: ResourceInstance,
  site: ListenerSite,
  visit: PolarityVisit,
): GuardPolarity {
  if (fn.body === null || visit.seenFns.has(fn)) return null;
  visit.seenFns.add(fn);
  const delegated = instanceWithPassedParams(scan.source, fn, call, instance, site);
  const returned = returnedExpressionOf(fn.body);
  const polarity = returned === null ? null : guardPolarityOf(scan, delegated, site, returned, visit);
  visit.seenFns.delete(fn);
  return polarity;
}

// Extract the single returned expression of a predicate function (concise arrow body or single `return expr;`).
function returnedExpressionOf(body: Node): Node | null {
  if (body.type !== "BlockStatement") return body;
  for (const stmt of body.body) {
    if (stmt.type === "ReturnStatement" && stmt.argument !== null) return stmt.argument;
  }
  return null;
}

// Collect the set of variables representing the resource instance and its wrapper objects.
function collectInstanceVars(instance: ResourceInstance, site: ListenerSite): ReadonlySet<TsVariable> {
  const vars = new Set<TsVariable>();
  if (instance.instanceVar !== null) vars.add(instance.instanceVar);
  if (site.receiverVar !== null) vars.add(site.receiverVar);
  for (const extra of instance.extraReceivers) vars.add(extra);
  for (const wrapper of instance.wrapperVars) vars.add(wrapper);
  return vars;
}

// Check if `left === right` / `left !== right` compares the instance (or `event.currentTarget`) strictly against a tracked slot.
function isInstanceSlotComparison(
  source: SourceCode,
  left: Node,
  right: Node,
  instance: ResourceInstance,
  site: ListenerSite,
): boolean {
  const instanceVars = collectInstanceVars(instance, site);
  const eventParams = collectListenerEventParams(source, instance, site);
  const leftIsInst = matchesInstanceOrCurrentTarget(source, left, instanceVars, eventParams);
  const rightIsInst = matchesInstanceOrCurrentTarget(source, right, instanceVars, eventParams);
  if (!leftIsInst && !rightIsInst) return false;
  const other = leftIsInst ? right : left;
  if (isNullish(other)) return false;
  return matchesKnownSlotOrAlias(source, other, instance.slots);
}

// Collect the first parameter variable of DOM EventTarget close handlers (`ws.addEventListener("close", (event) => ...)`).
function collectListenerEventParams(
  source: SourceCode,
  instance: ResourceInstance,
  site: ListenerSite,
): ReadonlySet<TsVariable> {
  const params = new Set<TsVariable>();
  if (instance.kind === "room") return params;
  for (const handler of site.handlers) {
    const first = handler.params[0];
    if (first?.type !== "Identifier") continue;
    const paramVar = (source.getDeclaredVariables(handler) as TsVariable[]).find((v) => v.identifiers.includes(first));
    if (paramVar !== undefined) params.add(paramVar);
  }
  return params;
}

// Match an instance/wrapper variable or `event.currentTarget` (the EventTarget firing the listener).
function matchesInstanceOrCurrentTarget(
  source: SourceCode,
  node: Node,
  instanceVars: ReadonlySet<TsVariable>,
  eventParams: ReadonlySet<TsVariable>,
): boolean {
  if (matchesInstanceOrWrapper(source, node, instanceVars)) return true;
  if (eventParams.size === 0) return false;
  const unwrapped = unwrapChain(node);
  if (unwrapped.type !== "MemberExpression" || getPropertyName(unwrapped) !== "currentTarget") return false;
  const objVar = resolveVar(source, unwrapChain(unwrapped.object));
  return objVar !== null && eventParams.has(objVar);
}

// Check if `expr` reads a known mutable slot directly, via `const x = slot`, or via destructuring `const { current } = roomRef`.
function matchesKnownSlotOrAlias(source: SourceCode, expr: Node, slots: readonly SlotRef[]): boolean {
  if (slots.some((slot) => assignmentMatchesSlot(source, expr, slot))) return true;
  const unwrapped = unwrapChain(expr);
  if (unwrapped.type !== "Identifier") return false;
  const binding = resolveVar(source, unwrapped);
  const defNode = binding?.defs[0]?.node;
  if (binding === null || defNode?.type !== "VariableDeclarator" || defNode.init === null) return false;
  if (defNode.id.type === "Identifier") {
    return slots.some((slot) => assignmentMatchesSlot(source, defNode.init as Node, slot));
  }
  if (defNode.id.type === "ObjectPattern") {
    return matchesDestructuredSlot(source, defNode.id, defNode.init, binding, slots);
  }
  return false;
}

// Match `const { current } = roomRef` or `const { current: active } = roomRef` against a tracked member/classField slot.
function matchesDestructuredSlot(
  source: SourceCode,
  pattern: ESTree.ObjectPattern,
  init: Node,
  binding: TsVariable,
  slots: readonly SlotRef[],
): boolean {
  const ids = new Set<Node>(binding.identifiers);
  const prop = pattern.properties.find(
    (entry) => entry.type === "Property" && unwrapPatternIdentifier(entry.value) !== null && ids.has(unwrapPatternIdentifier(entry.value) as Node),
  );
  const propKey = prop?.type === "Property" ? getPropertyName(prop) : null;
  if (propKey === null) return false;
  const unwrappedInit = unwrapChain(init);
  if (unwrappedInit.type === "ThisExpression") {
    const cls = enclosingClass(pattern);
    return slots.some((slot) => slot.kind === "classField" && slot.propName === propKey && slot.classNode === cls);
  }
  const initVar = resolveVar(source, unwrappedInit);
  return initVar !== null && slots.some((slot) => slot.kind === "member" && slot.propName === propKey && slot.rootVar === initVar);
}

// Check if `node` refers to the instance variable or one of its wrapper variables.
function matchesInstanceOrWrapper(source: SourceCode, node: Node, instanceVars: ReadonlySet<TsVariable>): boolean {
  const unwrapped = unwrapChain(node);
  if (unwrapped.type !== "Identifier") return false;
  const binding = resolveVar(source, unwrapped);
  return binding !== null && instanceVars.has(binding);
}

// Check if a binary equality expression compares a generation counter or a unique per-attempt token (`Symbol()`, `randomUUID()`) against a mutable slot.
function isGenerationComparison(scan: FileScan, left: Node, right: Node): boolean {
  const l = unwrapChain(left);
  const r = unwrapChain(right);
  // Phase string checks (`p === "connected"`) and numeric event code checks (`event.code !== FORBIDDEN`) are NOT generation guards.
  if (l.type === "Literal" || r.type === "Literal") return false;
  if (isUniqueTokenComparison(scan, l, r)) return true;
  return (
    isGenerationOperand(scan.source, l) &&
    isGenerationOperand(scan.source, r) &&
    (isMutableCounterExpr(scan, l) || isMutableCounterExpr(scan, r))
  );
}

// Recognize unique per-attempt token guards (`const marker = Symbol(); activeRef.current = marker; if (activeRef.current !== marker) return;`).
function isUniqueTokenComparison(scan: FileScan, left: Node, right: Node): boolean {
  return isUniqueTokenAssignedToSlot(scan, left, right) || isUniqueTokenAssignedToSlot(scan, right, left);
}

// Check if `tokenExpr` is a local unique token (`Symbol()`, `randomUUID()`, `{}`) assigned into `slotExpr`.
function isUniqueTokenAssignedToSlot(scan: FileScan, tokenExpr: Node, slotExpr: Node): boolean {
  if (tokenExpr.type !== "Identifier") return false;
  const tokenVar = resolveVar(scan.source, tokenExpr);
  const defNode = tokenVar?.defs[0]?.node;
  if (
    tokenVar === null ||
    defNode?.type !== "VariableDeclarator" ||
    defNode.init === null ||
    !isFreshUniqueTokenInit(defNode.init)
  ) {
    return false;
  }
  return scan.assignments.some(
    (assign) => resolveVar(scan.source, assign.right) === tokenVar && sameSlotExpression(scan.source, assign.left, slotExpr),
  );
}

// Check whether an initializer constructs a fresh per-attempt token (`Symbol(...)`, `crypto.randomUUID()`, `Date.now()`, `{}`).
function isFreshUniqueTokenInit(init: Node): boolean {
  const unwrapped = unwrapChain(init);
  if (unwrapped.type === "ObjectExpression") return true;
  if (unwrapped.type !== "CallExpression") return false;
  const callee = unwrapChain(unwrapped.callee);
  if (callee.type === "Identifier") return callee.name === "Symbol";
  if (callee.type === "MemberExpression") {
    const prop = getPropertyName(callee);
    return prop === "randomUUID" || prop === "now";
  }
  return false;
}

// Check if two slot-like expressions (`activeRef.current`, `this.#token`, `activeToken`) refer to the same binding/property.
function sameSlotExpression(source: SourceCode, a: Node, b: Node): boolean {
  const ua = unwrapChain(a);
  const ub = unwrapChain(b);
  if (ua.type === "Identifier" && ub.type === "Identifier") return resolveVar(source, ua) === resolveVar(source, ub);
  if (ua.type !== "MemberExpression" || ub.type !== "MemberExpression" || memberKey(ua) !== memberKey(ub)) return false;
  const oa = unwrapChain(ua.object);
  const ob = unwrapChain(ub.object);
  if (oa.type === "ThisExpression" && ob.type === "ThisExpression") return enclosingClass(ua) === enclosingClass(ub);
  return oa.type === "Identifier" && ob.type === "Identifier" && resolveVar(source, oa) === resolveVar(source, ob);
}

// Check if an expression looks like a generation/token/attempt identifier or member (`token`, `S.token`, `genRef.current`, `this.#generation`).
function isGenerationOperand(source: SourceCode, expr: Node): boolean {
  if (expr.type === "Identifier") {
    if (GENERATION_NAME.test(expr.name)) return true;
    const binding = resolveVar(source, expr);
    return binding !== null && binding.defs.length > 0;
  }
  if (expr.type === "MemberExpression") {
    const prop = memberKey(expr);
    if (prop === null) return false;
    if (prop === "current" || GENERATION_NAME.test(prop.replace(/^#/u, ""))) return true;
    const obj = unwrapChain(expr.object);
    return obj.type === "Identifier" && GENERATION_NAME.test(obj.name);
  }
  return false;
}

// Check if an operand reads a generation/token/attempt ref, field, or incremented counter property.
function isMutableCounterExpr(scan: FileScan, expr: Node): boolean {
  if (expr.type === "Identifier") return isBumpedCounterIdentifier(scan, expr);
  if (expr.type !== "MemberExpression") return false;
  const prop = memberKey(expr);
  if (prop === null) return false;
  if (GENERATION_NAME.test(prop.replace(/^#/u, ""))) return true;
  const obj = unwrapChain(expr.object);
  if (prop === "current" && obj.type === "Identifier") {
    const base = obj.name.replace(/Ref$/u, "");
    return GENERATION_NAME.test(base) || isBumpedMemberCounter(scan, obj.name, "current");
  }
  return obj.type === "ThisExpression" && isBumpedMemberCounter(scan, "this", prop);
}

// Check if an identifier variable is incremented via `++` or `+=` somewhere in the file.
function isBumpedCounterIdentifier(scan: FileScan, id: Identifier): boolean {
  const targetVar = resolveVar(scan.source, id);
  if (targetVar === null) return false;
  return (
    scan.updates.some((upd) => resolveVar(scan.source, upd.argument) === targetVar) ||
    scan.assignments.some((assign) => assign.operator === "+=" && resolveVar(scan.source, assign.left) === targetVar)
  );
}

// Check if a member expression (`obj.prop` or `this.#prop`) is incremented via `++` or `+=` in the file.
function isBumpedMemberCounter(scan: FileScan, ownerName: string, propName: string): boolean {
  const matches = (target: Node): boolean => {
    const unwrapped = unwrapExpression(target);
    if (unwrapped.type !== "MemberExpression" || memberKey(unwrapped) !== propName) return false;
    const obj = unwrapExpression(unwrapped.object);
    return ownerName === "this" ? obj.type === "ThisExpression" : obj.type === "Identifier" && obj.name === ownerName;
  };
  return (
    scan.updates.some((upd) => matches(upd.argument)) ||
    scan.assignments.some((assign) => assign.operator === "+=" && matches(assign.left))
  );
}

// Exclude DOM/media resource objects (`streamRef.current?.active`, `audioRef.current?.ended`, `track.ended`) from flag guards.
function isMediaObjectMember(objExpr: Node): boolean {
  const unwrapped = unwrapChain(objExpr);
  if (unwrapped.type === "Identifier") return NON_GUARD_MEDIA_BASE.test(unwrapped.name);
  if (unwrapped.type === "MemberExpression") {
    const prop = memberKey(unwrapped);
    if (prop === "current") return isMediaObjectMember(unwrapped.object);
    return prop !== null && NON_GUARD_MEDIA_BASE.test(prop.replace(/^#/u, ""));
  }
  return false;
}

// Guard Family D: listener is detached via off/removeListener/removeAllListeners/removeEventListener or `on<event> = null` BEFORE teardown.
function isDetachedBeforeTeardown(scan: FileScan, instance: ResourceInstance, site: ListenerSite): boolean {
  const info = CLOSE_EVENTS.get(instance.kind);
  if (info === undefined) return false;
  const handlerBodies = new Set(site.handlers);
  return (
    hasDetachCallOutside(scan, instance, site, handlerBodies, info.event) ||
    (info.prop !== "" && hasNullPropertyResetOutside(scan, instance, site, handlerBodies, info.prop))
  );
}

// Check whether a valid detach call runs outside the close handler and is not preceded by teardown in the same block or `try` body.
function hasDetachCallOutside(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  handlerBodies: ReadonlySet<FunctionNode>,
  eventName: string,
): boolean {
  for (const call of scan.calls) {
    if (isInsideAny(call, handlerBodies)) continue;
    const callee = unwrapChain(call.callee);
    if (callee.type !== "MemberExpression") continue;
    const method = getPropertyName(callee);
    if (
      method !== null &&
      isMatchingDetachCall(scan, instance, site, callee.object, method, call.arguments, eventName) &&
      !isPrecededByTeardownInFlow(scan, instance, site, call)
    ) {
      return true;
    }
  }
  return false;
}

// Check whether `onclose = null` / `onstop = null` / `onend = null` / `onerror = null` runs outside the close handler before teardown.
function hasNullPropertyResetOutside(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  handlerBodies: ReadonlySet<FunctionNode>,
  propName: string,
): boolean {
  for (const assign of scan.assignments) {
    if (isInsideAny(assign, handlerBodies)) continue;
    const target = unwrapExpression(assign.left);
    if (target.type !== "MemberExpression" || getPropertyName(target) !== propName || !isNullish(assign.right)) {
      continue;
    }
    if (matchesResourceOrSlot(scan, instance, site, target.object) && !isPrecededByTeardownInFlow(scan, instance, site, assign)) {
      return true;
    }
  }
  return false;
}

// Verify `detachNode` is not preceded by teardown in the same block, in an enclosing `try` before `finally`, or in a `.disconnect().finally(...)` chain.
function isPrecededByTeardownInFlow(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  detachNode: Node,
): boolean {
  if (isInsideTeardownContinuation(scan, instance, site, detachNode)) return true;
  const block = enclosingBlock(detachNode);
  const enclosingTryBlocks = collectPrecedingTryBlocks(detachNode);
  for (const call of scan.calls) {
    if (call.range[0] >= detachNode.range[0]) continue;
    const inSameBlock = block !== null && contains(block, call) && enclosingBlock(call) === block;
    const inPrecedingTry = enclosingTryBlocks.some((tryBlock) => contains(tryBlock, call));
    if (!inSameBlock && !inPrecedingTry) continue;
    const callee = unwrapChain(call.callee);
    const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
    if (method !== null && TEARDOWN_METHODS.has(method) && matchesResourceOrSlot(scan, instance, site, (callee as ESTree.MemberExpression).object)) {
      return true;
    }
  }
  return false;
}

// Check if `detachNode` sits inside `.then(...)`/`.catch(...)`/`.finally(...)` chained on `room.disconnect()`/`ws.close()`.
function isInsideTeardownContinuation(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  detachNode: Node,
): boolean {
  for (let parent = parentOf(detachNode); parent !== null; parent = parentOf(parent)) {
    if (parent.type !== "CallExpression") continue;
    const callee = unwrapChain(parent.callee);
    if (callee.type !== "MemberExpression") continue;
    const contMethod = getPropertyName(callee);
    if (contMethod === null || !PROMISE_CONTINUATION_METHODS.has(contMethod)) continue;
    const baseCall = unwrapChain(callee.object);
    if (baseCall.type !== "CallExpression") continue;
    const baseCallee = unwrapChain(baseCall.callee);
    if (baseCallee.type !== "MemberExpression") continue;
    const baseMethod = getPropertyName(baseCallee);
    if (baseMethod !== null && TEARDOWN_METHODS.has(baseMethod) && matchesResourceOrSlot(scan, instance, site, baseCallee.object)) {
      return true;
    }
  }
  return false;
}

// Collect `try` blocks whose `finally` clause contains `detachNode`.
function collectPrecedingTryBlocks(detachNode: Node): readonly ESTree.BlockStatement[] {
  const blocks: ESTree.BlockStatement[] = [];
  for (let parent = parentOf(detachNode); parent !== null; parent = parentOf(parent)) {
    if (isFunction(parent)) break;
    if (parent.type === "TryStatement" && parent.finalizer !== null && contains(parent.finalizer, detachNode)) {
      blocks.push(parent.block);
    }
  }
  return blocks;
}

// Find the directly enclosing BlockStatement of `node`, if any.
function enclosingBlock(node: Node): ESTree.BlockStatement | null {
  let current = parentOf(node);
  while (current !== null) {
    if (current.type === "BlockStatement") return current;
    if (isFunction(current)) return null;
    current = parentOf(current);
  }
  return null;
}

// Check if `node` lies inside any of the given function nodes.
function isInsideAny(node: Node, fns: ReadonlySet<FunctionNode>): boolean {
  for (const fn of fns) {
    if (contains(fn, node)) return true;
  }
  return false;
}

// Check if a method call detaches the matching close/disconnect/stop/end listener (rejecting inline arrows and fresh `.bind(...)` wrappers).
function isMatchingDetachCall(
  scan: FileScan,
  instance: ResourceInstance,
  site: ListenerSite,
  receiver: Node,
  method: string,
  args: readonly Node[],
  eventName: string,
): boolean {
  if (!matchesResourceOrSlot(scan, instance, site, receiver)) return false;
  const firstArg = args[0];
  const secondArg = args[1];
  if (secondArg !== undefined && isFreshListenerExpression(secondArg)) return false;
  if (instance.kind === "room") {
    return method === "removeAllListeners" || (ROOM_DETACH_METHODS.has(method) && firstArg !== undefined && isDisconnectedEventArg(scan.source, firstArg));
  }
  return method === "removeEventListener" && firstArg !== undefined && resolveEventString(scan.source, firstArg) === eventName;
}

// Check if an expression allocates a fresh function identity (inline function literal or `.bind(...)` call) that cannot match a registered listener.
function isFreshListenerExpression(expr: Node): boolean {
  const unwrapped = unwrapExpression(expr);
  if (isFunction(unwrapped)) return true;
  if (unwrapped.type === "CallExpression") {
    const callee = unwrapChain(unwrapped.callee);
    return callee.type === "MemberExpression" && getPropertyName(callee) === "bind";
  }
  return false;
}

// Check if a receiver expression refers to the instance, its slot, a local alias read from its slot, or a helper/method parameter called with it.
function matchesResourceOrSlot(scan: FileScan, instance: ResourceInstance, site: ListenerSite, receiver: Node): boolean {
  const { source } = scan;
  const unwrapped = unwrapChain(receiver);
  if (
    argMatchesInstanceOrSlot(source, unwrapped, instance, site) ||
    (unwrapped.type === "MemberExpression" && argMatchesInstanceOrSlot(source, unwrapped.object, instance, site))
  ) {
    return true;
  }
  const rootParam = resolveRootParameter(source, unwrapped);
  return rootParam !== null && helperReceivesInstanceOrSlot(scan, rootParam, instance, site);
}

// Return the root variable of `expr` if it is a function parameter, else null.
function resolveRootParameter(source: SourceCode, expr: Node): TsVariable | null {
  const rootVar = resolveRootVariable(source, expr);
  return rootVar !== null && rootVar.defs.some((def) => def.type === "Parameter") ? rootVar : null;
}

// Verify that the local function or class method owning `paramVar` is actually called with the instance, wrapper, or slot.
function helperReceivesInstanceOrSlot(
  scan: FileScan,
  paramVar: TsVariable,
  instance: ResourceInstance,
  site: ListenerSite,
): boolean {
  const defNode = paramVar.defs[0]?.node;
  const helperFn = defNode === undefined ? null : isFunction(defNode) ? defNode : enclosingFunction(defNode);
  const paramIndex = helperFn === null ? -1 : findParameterIndex(helperFn, paramVar);
  if (helperFn === null || paramIndex < 0) return false;
  for (const call of scan.calls) {
    if (resolveCallable(scan, call.callee) !== helperFn) continue;
    const arg = call.arguments[paramIndex];
    if (arg !== undefined && argMatchesInstanceOrSlot(scan.source, arg, instance, site)) return true;
  }
  return false;
}

// Check if a call argument passes the instance, its wrapper, its slot, or a local copy read from its slot.
function argMatchesInstanceOrSlot(source: SourceCode, arg: Node, instance: ResourceInstance, site: ListenerSite): boolean {
  const unwrapped = unwrapChain(arg);
  const argVar = resolveVar(source, unwrapped);
  if (argVar !== null) {
    if (
      argVar === instance.instanceVar ||
      argVar === site.receiverVar ||
      instance.extraReceivers.includes(argVar) ||
      instance.wrapperVars.includes(argVar)
    ) {
      return true;
    }
    const defNode = argVar.defs[0]?.node;
    if (defNode?.type === "VariableDeclarator" && defNode.init !== null) {
      if (instance.slots.some((slot) => assignmentMatchesSlot(source, defNode.init as Node, slot))) return true;
    }
  }
  return instance.slots.some((slot) => assignmentMatchesSlot(source, unwrapped, slot));
}

// Shared low-level AST & scope utilities below.

// Resolve a call callee to a local function (`scan.localFns`) or class method/field function (`scan.classMethods`).
function resolveCallable(scan: FileScan, calleeExpr: Node): FunctionNode | null {
  const callee = unwrapChain(calleeExpr);
  if (callee.type === "Identifier") {
    const binding = resolveVar(scan.source, callee);
    return binding === null ? null : scan.localFns.get(binding) ?? null;
  }
  if (callee.type === "MemberExpression" && unwrapExpression(callee.object).type === "ThisExpression") {
    const cls = enclosingClass(callee);
    const key = memberKey(callee);
    return cls === null || key === null ? null : scan.classMethods.get(cls)?.get(key) ?? null;
  }
  return null;
}

// Check if an argument expression names LiveKit's Disconnected event (including aliased RoomEvent imports and const aliases).
function isDisconnectedEventArg(source: SourceCode, arg: Node): boolean {
  const resolved = resolveConstExpr(source, arg);
  if (staticString(resolved) === "disconnected") return true;
  if (resolved.type !== "MemberExpression" || getPropertyName(resolved) !== "Disconnected") return false;
  if (isLiveKitExportNamed(source, resolved.object, "RoomEvent")) return true;
  const owner = unwrapChain(resolved.object);
  return (
    (owner.type === "Identifier" && owner.name === "RoomEvent") ||
    (owner.type === "MemberExpression" && getPropertyName(owner) === "RoomEvent")
  );
}

// Resolve a string event name through single-assignment local `const` aliases.
function resolveEventString(source: SourceCode, arg: Node): string | null {
  return staticString(resolveConstExpr(source, arg));
}

// Follow single-assignment local `const` variable initializers up to a small fixed depth (cycle-safe).
function resolveConstExpr(source: SourceCode, expr: Node): Node {
  const seen = new Set<TsVariable>();
  let current = unwrapChain(expr);
  for (let hop = 0; hop < MAX_CONST_HOPS; hop += 1) {
    if (current.type !== "Identifier") break;
    const binding = resolveVar(source, current);
    if (binding === null || seen.has(binding)) return expr;
    seen.add(binding);
    const defNode = binding.defs.length === 1 ? binding.defs[0]?.node : undefined;
    if (defNode?.type !== "VariableDeclarator" || defNode.id.type !== "Identifier" || defNode.init === null) break;
    const decl = parentOf(defNode);
    if (decl?.type !== "VariableDeclaration" || decl.kind !== "const") break;
    current = unwrapChain(defNode.init);
  }
  return current;
}

// Resolve an expression or local const variable to an ObjectExpression.
function resolveObjectExpression(source: SourceCode, expr: Node): ESTree.ObjectExpression | null {
  const resolved = resolveConstExpr(source, expr);
  return resolved.type === "ObjectExpression" ? resolved : null;
}

// Find the index of `paramVar` among `fn.params`.
function findParameterIndex(fn: FunctionNode, paramVar: TsVariable): number {
  const paramIds = new Set<Node>(paramVar.identifiers);
  return fn.params.findIndex((param) => param.type === "Identifier" && paramIds.has(param));
}

// Compare two SlotRef values for structural equality.
function sameSlot(a: SlotRef, b: SlotRef): boolean {
  return a.kind === b.kind && a.rootVar === b.rootVar && a.propName === b.propName && a.classNode === b.classNode;
}

// Check whether an assignment target node refers to the given slot.
function assignmentMatchesSlot(source: SourceCode, lhs: Node, slot: SlotRef): boolean {
  const target = unwrapExpression(lhs);
  if (slot.kind === "variable") {
    return target.type === "Identifier" && resolveVar(source, target) === slot.rootVar;
  }
  if (target.type !== "MemberExpression" || memberKey(target) !== slot.propName) return false;
  const obj = unwrapExpression(target.object);
  if (slot.kind === "classField") {
    return obj.type === "ThisExpression" && enclosingClass(target) === slot.classNode;
  }
  return obj.type === "Identifier" && resolveVar(source, obj) === slot.rootVar;
}

// Return the enclosing useEffect/useLayoutEffect CallExpression if `fn` is its direct effect callback.
function enclosingEffectCall(source: SourceCode, fn: FunctionNode): ESTree.CallExpression | null {
  const call = parentOf(outerExpression(fn));
  if (call?.type !== "CallExpression" || call.arguments[0] !== outerExpression(fn)) return null;
  for (const hook of EFFECT_HOOK_NAMES) {
    if (reactHook(source, call.callee, hook)) return call;
  }
  return null;
}

// Check if an effect call has an explicit empty dependency array `[]`.
function hasEmptyDependencyArray(call: ESTree.CallExpression): boolean {
  const deps = call.arguments[1];
  return deps?.type === "ArrayExpression" && deps.elements.length === 0;
}

// Check whether a variable is declared inside the given function (not in an outer scope).
function isLocalToFunction(variable: TsVariable, fn: FunctionNode): boolean {
  if (variable.defs.length === 0) return false;
  return variable.defs.every((def) => def.node !== null && contains(fn, def.node) && def.node !== fn);
}

// Resolve the root Identifier variable of a member chain (e.g. `ROOM.socket` -> `ROOM`).
function resolveRootVariable(source: SourceCode, expr: Node): TsVariable | null {
  let current = unwrapChain(expr);
  while (current.type === "MemberExpression") {
    current = unwrapChain(current.object);
  }
  return current.type === "Identifier" ? resolveVar(source, current) : null;
}

// Resolve a member name for both public properties and private fields.
function memberKey(member: ESTree.MemberExpression): string | null {
  if (!member.computed && member.property.type === "PrivateIdentifier") {
    return `#${member.property.name}`;
  }
  return getPropertyName(member);
}

// Resolve an identifier node to its scope variable binding.
function resolveVar(source: SourceCode, node: Node): TsVariable | null {
  const unwrapped = unwrapExpression(node);
  return unwrapped.type === "Identifier" ? findVariable(source.getScope(unwrapped), unwrapped.name) : null;
}

// Find the enclosing class declaration or expression, if any.
function enclosingClass(node: Node): Node | null {
  let current = parentOf(node);
  while (current !== null) {
    if (current.type === "ClassDeclaration" || current.type === "ClassExpression") return current;
    current = parentOf(current);
  }
  return null;
}

// Unwrap a function or React callback wrapper to its underlying function node.
function unwrapFunction(source: SourceCode, node: Node): FunctionNode | null {
  const value = unwrapExpression(node);
  if (isFunction(value)) return value;
  if (value.type === "CallExpression" && (reactHook(source, value.callee, "useCallback") || reactHook(source, value.callee, "useEffectEvent"))) {
    const first = value.arguments[0];
    return first === undefined ? null : unwrapFunction(source, first);
  }
  return null;
}

// Check whether an AST node is a pure TypeScript type annotation node (not a runtime expression wrapper).
function isPureTypeNode(node: Node): boolean {
  return (
    node.type.startsWith("TS") &&
    node.type !== "TSAsExpression" &&
    node.type !== "TSNonNullExpression" &&
    node.type !== "TSSatisfiesExpression" &&
    node.type !== "TSTypeAssertion"
  );
}

// Walk all AST nodes under a root, skipping pure TypeScript type annotations.
function walkNodes(root: Node, visit: (node: Node) => boolean | void): void {
  const step = (node: Node): boolean => {
    if (isPureTypeNode(node)) return false;
    if (visit(node) === true) return true;
    return forEachOwnAstChild(node, step, (key) => key !== "tokens" && key !== "comments");
  };
  step(root);
}
