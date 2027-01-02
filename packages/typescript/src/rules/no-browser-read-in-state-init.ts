/**
 * @fileoverview no-browser-read-in-state-init — disallow synchronous browser-only API reads in React state initializers inside `"use client"` modules.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, tsVariable, type TsVariable } from "../types.js";
import {
  forEachAstChild,
  isErasedExpression,
  isFunction,
  isNullish,
  outerExpression,
  parentOf,
  unconditionallyTerminates,
  unwrapExpression,
} from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, localValue, typeOnlyReference } from "../utils/stable-value-binding.js";
import {
  findVariable,
  getPropertyName,
  isUnshadowedGlobal,
  scopedStaticString,
  staticPropertyName,
  staticValue,
} from "../utils/static-string.js";
import { hasDirective, importBinding } from "./_import-binding.js";
import { type FunctionNode, isProductCode } from "./_server-reads.js";

const NAME = "no-browser-read-in-state-init";

const BROWSER_GLOBALS: ReadonlySet<string> = new Set([
  "AudioContext",
  "IntersectionObserver",
  "MutationObserver",
  "ResizeObserver",
  "caches",
  "cookieStore",
  "devicePixelRatio",
  "document",
  "getComputedStyle",
  "history",
  "indexedDB",
  "innerHeight",
  "innerWidth",
  "localStorage",
  "location",
  "matchMedia",
  "navigator",
  "outerHeight",
  "outerWidth",
  "pageXOffset",
  "pageYOffset",
  "screen",
  "scrollX",
  "scrollY",
  "sessionStorage",
  "speechSynthesis",
  "visualViewport",
  "window",
]);

const GLOBAL_CONTAINERS: ReadonlySet<string> = new Set(["globalThis", "self"]);

const SYNC_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "every",
  "filter",
  "find",
  "findIndex",
  "flatMap",
  "forEach",
  "map",
  "reduce",
  "reduceRight",
  "some",
]);

const ARRAY_RETURNING_METHODS: ReadonlySet<string> = new Set([
  "concat",
  "filter",
  "flat",
  "flatMap",
  "map",
  "slice",
  "split",
  "toReversed",
  "toSorted",
]);

const OBJECT_ARRAY_METHODS: ReadonlySet<string> = new Set(["entries", "keys", "values"]);

const REACT_HOOK_SKIP_TRACE: ReadonlySet<string> = new Set([
  "useContext",
  "useDeferredValue",
  "useId",
  "useReducer",
  "useRef",
  "useState",
  "useSyncExternalStore",
  "useTransition",
]);

const HOOK_MENTION_RE = /\buse(?:State|Reducer)\b/u;
const BROWSER_MENTION_RE =
  /\b(?:AudioContext|IntersectionObserver|MutationObserver|ResizeObserver|caches|cookieStore|devicePixelRatio|document|getComputedStyle|history|indexedDB|innerHeight|innerWidth|localStorage|location|matchMedia|navigator|outerHeight|outerWidth|pageXOffset|pageYOffset|screen|scrollX|scrollY|sessionStorage|speechSynthesis|visualViewport|window)\b/u;

const MAX_ALIAS_HOPS = 12;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Disallow reading browser-only APIs synchronously inside `useState` or `useReducer` initializers in `\"use client\"` modules.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      browserReadInStateInit:
        "Reading `{{api}}` during `{{hook}}` initialization runs on the server or differs between SSR and hydration, causing an SSR error or a React hydration mismatch on initial render. Read the browser value with `useSyncExternalStore` (with a server snapshot) or start from a deterministic default and sync it in `useEffect`.",
    },
  },
  createOnce(context) {
    let mountedCache = new Map<FunctionNode, MountedFlagMap>();

    return {
      before() {
        mountedCache = new Map();
        const { ast, text } = context.sourceCode;
        return (
          isProductCode(context) &&
          hasDirective(ast, "use client") &&
          HOOK_MENTION_RE.test(text) &&
          BROWSER_MENTION_RE.test(text)
        );
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const isState = isReactHookCall(source, node.callee, "useState");
        const isReducer = !isState && isReactHookCall(source, node.callee, "useReducer");
        if (!isState && !isReducer) return;

        const api = findStateInitBrowserRead(source, node, isState);
        if (api === null) return;

        const owner = enclosingFunction(node);
        if (owner !== null && isMountedGatedLocalComponent(source, owner, mountedCache, new Set())) return;

        context.report({
          node,
          messageId: "browserReadInStateInit",
          data: { api, hook: isState ? "useState" : "useReducer" },
        });
      },
    };
  },
});

function findStateInitBrowserRead(
  source: SourceCode,
  call: ESTree.CallExpression,
  isState: boolean,
): string | null {
  const finder = new BrowserReadFinder(source, call);
  if (isState) {
    const initArg = call.arguments[0];
    return initArg === undefined || initArg.type === "SpreadElement" ? null : finder.inspectInitArg(initArg);
  }
  const initialArg = call.arguments[1];
  const initFn = call.arguments[2];
  if (initialArg !== undefined && initialArg.type !== "SpreadElement") {
    const directHit = finder.walk(initialArg);
    if (directHit !== null) return directHit;
  }
  return initFn === undefined || initFn.type === "SpreadElement" ? null : finder.inspectInitArg(initFn);
}

class BrowserReadFinder {
  readonly #source: SourceCode;
  readonly #stateCall: ESTree.CallExpression;
  readonly #stateOwner: FunctionNode | null;
  readonly #visitedNodes = new Set<Node>();
  readonly #visitedVars = new Set<TsVariable>();

  constructor(source: SourceCode, stateCall: ESTree.CallExpression) {
    this.#source = source;
    this.#stateCall = stateCall;
    this.#stateOwner = enclosingFunction(stateCall);
  }

  inspectInitArg(expr: Node): string | null {
    const node = unwrapExpression(expr);
    if (node.type === "ConditionalExpression") {
      return this.walk(node.test) ?? this.inspectInitArg(node.consequent) ?? this.inspectInitArg(node.alternate);
    }
    if (node.type === "LogicalExpression") {
      return this.inspectInitArg(node.left) ?? this.inspectInitArg(node.right);
    }
    const fn = resolveLocalCallable(this.#source, node);
    return fn !== null ? this.#inspectFunction(fn) : this.walk(node);
  }

  walk(node: Node): string | null {
    if ((node.type.startsWith("TS") && !isErasedExpression(node)) || isFunction(node)) return null;

    switch (node.type) {
      case "Identifier":
        return this.#walkIdentifier(node);
      case "MemberExpression":
        return this.#walkMemberExpression(node);
      case "BinaryExpression":
        return browserReadInOperator(this.#source, node) ?? this.walk(node.left) ?? this.walk(node.right);
      case "Property":
        return (node.computed ? this.walk(node.key) : null) ?? this.walk(node.value);
      case "VariableDeclarator":
        return this.#walkVariableDeclarator(node);
      case "LabeledStatement":
        return this.walk(node.body);
      case "BreakStatement":
      case "ContinueStatement":
      case "MetaProperty":
        return null;
      case "CallExpression":
        return this.#walkCallExpression(node);
      default:
        return this.#walkChildren(node);
    }
  }

  #inspectFunction(fn: FunctionNode): string | null {
    if (fn.body === null || this.#visitedNodes.has(fn)) return null;
    this.#visitedNodes.add(fn);
    for (const param of fn.params) {
      const paramHit = this.#walkPatternDefaults(param);
      if (paramHit !== null) return paramHit;
    }
    return this.walk(fn.body);
  }

  #walkPatternDefaults(pattern: Node): string | null {
    switch (pattern.type) {
      case "AssignmentPattern":
        return this.walk(pattern.right) ?? this.#walkPatternDefaults(pattern.left);
      case "ObjectPattern":
        for (const prop of pattern.properties) {
          const target = prop.type === "RestElement" ? prop.argument : prop.value;
          const hit = this.#walkPatternDefaults(target);
          if (hit !== null) return hit;
        }
        return null;
      case "ArrayPattern":
        for (const elem of pattern.elements) {
          if (elem !== null) {
            const hit = this.#walkPatternDefaults(elem);
            if (hit !== null) return hit;
          }
        }
        return null;
      case "RestElement":
        return this.#walkPatternDefaults(pattern.argument);
      default:
        return null;
    }
  }

  #walkIdentifier(node: Identifier): string | null {
    if (BROWSER_GLOBALS.has(node.name) && isUnshadowedGlobal(this.#source, node)) {
      return formatBareGlobalAccess(node);
    }
    return this.#inspectVariable(node);
  }

  #walkMemberExpression(node: ESTree.MemberExpression): string | null {
    const containerHit = browserReadOnGlobalContainer(this.#source, node);
    if (containerHit !== null) return containerHit;

    const objectPropHit = this.#inspectStaticObjectProperty(node);
    if (objectPropHit !== undefined) return objectPropHit;

    return this.walk(node.object) ?? (node.computed ? this.walk(node.property) : null);
  }

  #inspectStaticObjectProperty(member: ESTree.MemberExpression): string | null | undefined {
    const object = unwrapExpression(member.object);
    if (object.type !== "Identifier") return undefined;
    const propName = staticPropertyName(member, this.#source);
    if (propName === null) return undefined;
    const obj = resolveLocalObjectExpression(this.#source, object);
    if (obj === null || obj.properties.some((prop) => prop.type === "SpreadElement")) return undefined;
    for (const prop of obj.properties) {
      if (prop.type === "Property" && staticPropertyName(prop, this.#source) === propName) {
        return this.walk(prop.value);
      }
    }
    return undefined;
  }

  #walkVariableDeclarator(node: ESTree.VariableDeclarator): string | null {
    const destructureHit = browserReadInDestructure(this.#source, node);
    if (destructureHit !== null) return destructureHit;
    const defaultHit = this.#walkPatternDefaults(node.id);
    if (defaultHit !== null) return defaultHit;
    return node.init === null ? null : this.walk(node.init);
  }

  #walkCallExpression(call: ESTree.CallExpression): string | null {
    for (const arg of call.arguments) {
      const argHit = this.walk(arg);
      if (argHit !== null) return argHit;
    }
    if (isReactHookCall(this.#source, call.callee, "useMemo")) {
      const factory = call.arguments[0];
      const factoryFn = factory === undefined ? null : resolveLocalCallable(this.#source, factory);
      return factoryFn === null ? null : this.#inspectFunction(factoryFn);
    }
    return this.#walkCallTarget(call);
  }

  #walkCallTarget(call: ESTree.CallExpression): string | null {
    const callee = unwrapExpression(call.callee);
    if (isFunction(callee)) return this.#inspectFunction(callee);
    if (callee.type === "Identifier") {
      const targetFn = resolveLocalFunction(this.#source, callee);
      return targetFn !== null ? this.#inspectFunction(targetFn) : this.walk(callee);
    }
    if (callee.type === "MemberExpression") return this.#walkMemberCall(call, callee);
    return this.walk(callee);
  }

  #walkMemberCall(call: ESTree.CallExpression, callee: ESTree.MemberExpression): string | null {
    const calleeHit = this.walk(callee);
    if (calleeHit !== null) return calleeHit;

    const methodFn = resolveLocalObjectMethod(this.#source, callee);
    if (methodFn !== null) return this.#inspectFunction(methodFn);

    const methodName = staticPropertyName(callee, this.#source);
    if (methodName === null) return null;

    if (methodName === "from" && isGlobalArrayObject(this.#source, callee.object) && call.arguments[1] !== undefined) {
      const mapFn = resolveLocalCallable(this.#source, call.arguments[1]);
      if (mapFn !== null) return this.#inspectFunction(mapFn);
    }
    if (SYNC_ARRAY_METHODS.has(methodName) && isKnownArrayReceiver(this.#source, callee.object) && call.arguments[0] !== undefined) {
      const cbFn = resolveLocalCallable(this.#source, call.arguments[0]);
      if (cbFn !== null) return this.#inspectFunction(cbFn);
    }
    return null;
  }

  #inspectVariable(id: Identifier): string | null {
    const variable = findVariable(this.#source.getScope(id), id.name);
    if (variable === null || this.#visitedVars.has(variable) || variable.defs.length !== 1) return null;
    const [def] = variable.defs;
    if (def === undefined || def.type !== "Variable" || def.node.type !== "VariableDeclarator") return null;

    this.#visitedVars.add(variable);
    const declarator = def.node;
    const initHit = this.#inspectDeclaratorInit(declarator, id.name);
    if (initHit !== null) return initHit;

    const declOwner = enclosingFunction(declarator);
    if (declOwner === null || declOwner !== this.#stateOwner) return null;
    return this.#inspectPriorWrites(variable, declOwner);
  }

  #inspectDeclaratorInit(declarator: ESTree.VariableDeclarator, varName: string): string | null {
    const destructureHit = browserReadInDestructure(this.#source, declarator);
    if (destructureHit !== null) return destructureHit;
    if (declarator.init === null) return null;

    const init = unwrapExpression(declarator.init);
    if (isFunction(init) || isSkippedHookInit(this.#source, init)) return null;

    if (declarator.id.type === "ObjectPattern") {
      const obj = resolveLocalObjectExpression(this.#source, init);
      if (obj !== null) {
        const prop = findDestructuredObjectProperty(this.#source, declarator.id, obj, varName);
        if (prop !== undefined) return this.walk(prop);
      }
    }
    return this.walk(init);
  }

  #inspectPriorWrites(variable: TsVariable, declOwner: FunctionNode): string | null {
    for (const ref of variable.references) {
      if (
        !ref.isWrite() ||
        ref.init === true ||
        ref.identifier.range[1] >= this.#stateCall.range[0] ||
        enclosingFunction(ref.identifier) !== declOwner
      ) {
        continue;
      }
      const assignment = enclosingAssignmentWrite(ref.identifier);
      if (assignment === null) continue;
      const rhs = unwrapExpression(assignment.right);
      if (isFunction(rhs) || isSkippedHookInit(this.#source, rhs)) continue;
      const hit = this.walk(rhs);
      if (hit !== null) return hit;
    }
    return null;
  }

  #walkChildren(node: Node): string | null {
    let found: string | null = null;
    forEachAstChild(node, this.#source.visitorKeys, (child) => {
      found = this.walk(child);
      return found !== null;
    });
    return found;
  }
}

function formatBareGlobalAccess(id: Identifier): string {
  const wrapped = outerExpression(id);
  const parent = parentOf(wrapped);
  if (parent?.type === "MemberExpression" && parent.object === wrapped && !parent.computed && parent.property.type === "Identifier") {
    return `${id.name}.${parent.property.name}`;
  }
  if (parent?.type === "UnaryExpression" && parent.operator === "typeof" && parent.argument === wrapped) {
    return `typeof ${id.name}`;
  }
  return id.name;
}

function browserReadOnGlobalContainer(source: SourceCode, member: ESTree.MemberExpression): string | null {
  const container = resolveGlobalContainer(source, member.object);
  if (container === null) return null;
  const propName = staticPropertyName(member, source);
  return propName !== null && BROWSER_GLOBALS.has(propName) ? `${container}.${propName}` : null;
}

function browserReadInOperator(
  source: SourceCode,
  binary: ESTree.BinaryExpression | ESTree.PrivateInExpression,
): string | null {
  if (binary.operator !== "in" || binary.left.type === "PrivateIdentifier") return null;
  const container = resolveGlobalContainer(source, binary.right);
  if (container === null) return null;
  const key = scopedStaticString(binary.left, source);
  return key !== null && BROWSER_GLOBALS.has(key) ? `"${key}" in ${container}` : null;
}

function browserReadInDestructure(source: SourceCode, declarator: ESTree.VariableDeclarator): string | null {
  if (declarator.id.type !== "ObjectPattern" || declarator.init === null) return null;
  const container = resolveGlobalContainer(source, declarator.init);
  if (container === null) return null;
  for (const prop of declarator.id.properties) {
    if (prop.type !== "Property") continue;
    const key = bindingPropertyName(prop, source);
    if (key !== null && BROWSER_GLOBALS.has(key)) return `${container}.${key}`;
  }
  return null;
}

function isSkippedHookInit(source: SourceCode, expr: Node): boolean {
  const unwrapped = unwrapExpression(expr);
  if (unwrapped.type !== "CallExpression") return false;
  for (const hook of REACT_HOOK_SKIP_TRACE) {
    if (isReactHookCall(source, unwrapped.callee, hook)) return true;
  }
  return false;
}

function isGlobalArrayObject(source: SourceCode, expr: Node): boolean {
  const node = unwrapExpression(expr);
  return node.type === "Identifier" && node.name === "Array" && isUnshadowedGlobal(source, node);
}

function isKnownArrayReceiver(source: SourceCode, expr: Node, depth = 0): boolean {
  if (depth >= MAX_ALIAS_HOPS) return false;
  const node = unwrapExpression(expr);
  if (node.type === "ArrayExpression") return true;
  if (node.type === "Identifier") {
    const resolved = localValue(source, node);
    return resolved !== null && isKnownArrayReceiver(source, resolved, depth + 1);
  }
  if (node.type !== "CallExpression") return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = staticPropertyName(callee, source);
  if (method === null) return false;
  return (
    ((method === "from" || method === "of") && isGlobalArrayObject(source, callee.object)) ||
    (OBJECT_ARRAY_METHODS.has(method) && isGlobalObjectNamespace(source, callee.object)) ||
    (ARRAY_RETURNING_METHODS.has(method) && (method === "split" || isKnownArrayReceiver(source, callee.object, depth + 1)))
  );
}

function isGlobalObjectNamespace(source: SourceCode, expr: Node): boolean {
  const node = unwrapExpression(expr);
  return node.type === "Identifier" && node.name === "Object" && isUnshadowedGlobal(source, node);
}

function findDestructuredObjectProperty(
  source: SourceCode,
  pattern: ESTree.ObjectPattern,
  obj: ESTree.ObjectExpression,
  bindingName: string,
): Node | undefined {
  if (obj.properties.some((prop) => prop.type === "SpreadElement")) return undefined;
  let key: string | null = null;
  for (const prop of pattern.properties) {
    if (prop.type === "Property" && prop.value.type === "Identifier" && prop.value.name === bindingName) {
      key = bindingPropertyName(prop, source);
      break;
    }
  }
  if (key === null) return undefined;
  for (const prop of obj.properties) {
    if (prop.type === "Property" && staticPropertyName(prop, source) === key) {
      return prop.value;
    }
  }
  return undefined;
}

function enclosingAssignmentWrite(identifier: Node): ESTree.AssignmentExpression | null {
  let cur: Node = outerExpression(identifier);
  for (let parent = parentOf(cur); parent !== null; cur = parent, parent = parentOf(cur)) {
    if (parent.type === "AssignmentExpression") {
      return parent.left === cur ? parent : null;
    }
    const isPatternLink =
      parent.type === "Property" ||
      parent.type === "ObjectPattern" ||
      parent.type === "ArrayPattern" ||
      parent.type === "AssignmentPattern" ||
      parent.type === "RestElement";
    if (!isPatternLink) return null;
  }
  return null;
}

type MountedFlagKind = "falsy" | "strict-false";
type MountedFlagMap = ReadonlyMap<TsVariable, MountedFlagKind>;

function isMountedGatedLocalComponent(
  source: SourceCode,
  fn: FunctionNode,
  mountedCache: Map<FunctionNode, MountedFlagMap>,
  seen: Set<FunctionNode>,
): boolean {
  if (seen.has(fn)) return false;
  seen.add(fn);

  const variable = componentVariable(source, fn);
  if (variable === null || variableIsExported(variable)) return false;

  const jsxUses = collectComponentJsxUses(variable);
  if (jsxUses === null || jsxUses.length === 0) return false;

  return jsxUses.every((element) => isJsxUseMountedGated(source, element, mountedCache, seen));
}

function collectComponentJsxUses(variable: TsVariable): readonly ESTree.JSXElement[] | null {
  const jsxUses: ESTree.JSXElement[] = [];
  for (const ref of variable.references) {
    if (ref.isWrite() || typeOnlyReference(ref)) continue;
    const parent = parentOf(ref.identifier);
    if (parent?.type === "JSXClosingElement") continue;
    if (parent?.type !== "JSXOpeningElement" || (parent.name as Node) !== ref.identifier) return null;
    const element = parent.parent;
    if (element.type !== "JSXElement") return null;
    jsxUses.push(element);
  }
  return jsxUses;
}

function isJsxUseMountedGated(
  source: SourceCode,
  element: ESTree.JSXElement,
  mountedCache: Map<FunctionNode, MountedFlagMap>,
  seen: Set<FunctionNode>,
): boolean {
  const owner = enclosingFunction(element);
  if (owner === null) return false;

  for (let scopeFn: FunctionNode | null = owner, target: Node = element; scopeFn !== null; target = scopeFn, scopeFn = enclosingFunction(scopeFn)) {
    const flags = getMountedFlags(source, scopeFn, mountedCache);
    if (isNodeGuardedByMounted(source, target, scopeFn, flags)) return true;
  }
  return isMountedGatedLocalComponent(source, owner, mountedCache, seen);
}

function getMountedFlags(
  source: SourceCode,
  owner: FunctionNode,
  mountedCache: Map<FunctionNode, MountedFlagMap>,
): MountedFlagMap {
  const cached = mountedCache.get(owner);
  if (cached !== undefined) return cached;
  const computed = collectMountedFlags(source, owner, new Set());
  mountedCache.set(owner, computed);
  return computed;
}

function collectMountedFlags(
  source: SourceCode,
  owner: FunctionNode,
  seenHooks: Set<FunctionNode>,
): MountedFlagMap {
  const flags = new Map<TsVariable, MountedFlagKind>();
  if (owner.body === null) return flags;
  const visit = (node: Node): void => {
    if (node !== owner && isFunction(node)) return;
    if (node.type === "VariableDeclarator" && node.init !== null) {
      const entry = extractMountedFlag(source, node, owner, seenHooks);
      if (entry !== null) flags.set(entry.variable, entry.kind);
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(owner.body);
  return flags;
}

function extractMountedFlag(
  source: SourceCode,
  declarator: ESTree.VariableDeclarator,
  owner: FunctionNode,
  seenHooks: Set<FunctionNode>,
): { readonly variable: TsVariable; readonly kind: MountedFlagKind } | null {
  if (declarator.init === null) return null;
  if (declarator.id.type === "Identifier") {
    const kind = mountedHookCallKind(source, declarator.init, seenHooks);
    if (kind === null) return null;
    const variable = findVariable(source.getScope(declarator.id), declarator.id.name);
    return variable === null ? null : { variable, kind };
  }
  return clientOnlyStateFlag(source, declarator, owner);
}

function mountedHookCallKind(source: SourceCode, expr: Node, seenHooks: Set<FunctionNode>): MountedFlagKind | null {
  const call = unwrapExpression(expr);
  if (call.type !== "CallExpression" || call.optional) return null;
  if (isReactHookCall(source, call.callee, "useSyncExternalStore")) {
    const serverSnapshot = call.arguments[2];
    return serverSnapshot === undefined ? null : functionFalsyReturnKind(source, serverSnapshot);
  }
  const localHook = resolveLocalFunction(source, call.callee);
  if (localHook === null || localHook.body === null || seenHooks.has(localHook)) return null;
  seenHooks.add(localHook);

  const hookFlags = collectMountedFlags(source, localHook, seenHooks);
  if (localHook.body.type !== "BlockStatement") {
    return mountedHookReturnKind(source, localHook.body, hookFlags, seenHooks);
  }
  return combineMountedKinds(
    collectReturnArguments(source, localHook.body).map((arg) =>
      arg === null ? null : mountedHookReturnKind(source, arg, hookFlags, seenHooks),
    ),
  );
}

function mountedHookReturnKind(
  source: SourceCode,
  expr: Node,
  hookFlags: MountedFlagMap,
  seenHooks: Set<FunctionNode>,
): MountedFlagKind | null {
  return mountedFlagKind(source, expr, hookFlags) ?? mountedHookCallKind(source, expr, seenHooks);
}

function functionFalsyReturnKind(source: SourceCode, expr: Node): MountedFlagKind | null {
  const fn = resolveLocalFunction(source, expr);
  if (fn === null || fn.body === null) return null;
  if (fn.body.type !== "BlockStatement") return staticFalsyKind(fn.body);
  return combineMountedKinds(
    collectReturnArguments(source, fn.body).map((arg) => (arg === null ? "falsy" : staticFalsyKind(arg))),
  );
}

function combineMountedKinds(kinds: readonly (MountedFlagKind | null)[]): MountedFlagKind | null {
  if (kinds.length === 0 || kinds.some((kind) => kind === null)) return null;
  return kinds.every((kind) => kind === "strict-false") ? "strict-false" : "falsy";
}

function collectReturnArguments(source: SourceCode, body: ESTree.BlockStatement): readonly (Node | null)[] {
  const returns: (Node | null)[] = [];
  const visit = (node: Node): void => {
    if (isFunction(node)) return;
    if (node.type === "ReturnStatement") {
      returns.push(node.argument);
      return;
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(body);
  return returns;
}

function clientOnlyStateFlag(
  source: SourceCode,
  declarator: ESTree.VariableDeclarator,
  owner: FunctionNode,
): { readonly variable: TsVariable; readonly kind: MountedFlagKind } | null {
  if (declarator.id.type !== "ArrayPattern" || declarator.init === null) return null;
  const [flagElem, setterElem] = declarator.id.elements;
  if (flagElem?.type !== "Identifier") return null;
  const init = unwrapExpression(declarator.init);
  if (init.type !== "CallExpression" || !isReactHookCall(source, init.callee, "useState")) return null;
  const initialArg = init.arguments[0];
  const kind: MountedFlagKind | null = initialArg === undefined ? "falsy" : staticFalsyKind(initialArg);
  if (kind === null || (setterElem?.type === "Identifier" && isSetterCalledDuringRender(source, setterElem, owner))) {
    return null;
  }
  const variable = findVariable(source.getScope(flagElem), flagElem.name);
  return variable === null ? null : { variable, kind };
}

function isSetterCalledDuringRender(source: SourceCode, setterId: Identifier, owner: FunctionNode): boolean {
  const setterVar = findVariable(source.getScope(setterId), setterId.name);
  if (setterVar === null) return false;
  return setterVar.references.some((ref) => {
    if (ref.identifier === setterId || ref.isWrite()) return false;
    const call = parentOf(outerExpression(ref.identifier));
    if (call?.type !== "CallExpression" || unwrapExpression(call.callee) !== ref.identifier) return false;
    const callOwner = enclosingFunction(call);
    return (
      callOwner === owner ||
      (callOwner !== null && enclosingFunction(callOwner) === owner && isFunctionCalledInOwner(source, callOwner, owner))
    );
  });
}

function isFunctionCalledInOwner(source: SourceCode, fn: FunctionNode, owner: FunctionNode): boolean {
  const variable = componentVariable(source, fn);
  if (variable === null) return false;
  return variable.references.some((ref) => {
    if (ref.isWrite()) return false;
    const call = parentOf(outerExpression(ref.identifier));
    return call?.type === "CallExpression" && unwrapExpression(call.callee) === ref.identifier && enclosingFunction(call) === owner;
  });
}

function isNodeGuardedByMounted(
  source: SourceCode,
  target: Node,
  owner: FunctionNode,
  flags: MountedFlagMap,
): boolean {
  if (flags.size === 0) return false;
  let cur: Node = target;
  for (let parent = parentOf(cur); parent !== null && cur !== owner; cur = parent, parent = parentOf(cur)) {
    if (isGuardedByParent(source, cur, parent, flags)) return true;
  }
  return false;
}

function isGuardedByParent(
  source: SourceCode,
  cur: Node,
  parent: Node,
  flags: MountedFlagMap,
): boolean {
  if (parent.type === "LogicalExpression" && parent.right === cur) {
    return (
      (parent.operator === "&&" && isTruthyMountedTest(source, parent.left, flags)) ||
      (parent.operator === "||" && isFalsyMountedTest(source, parent.left, flags))
    );
  }
  if (parent.type === "ConditionalExpression" || parent.type === "IfStatement") {
    return (
      (parent.consequent === cur && isTruthyMountedTest(source, parent.test, flags)) ||
      (parent.alternate === cur && isFalsyMountedTest(source, parent.test, flags))
    );
  }
  return parent.type === "BlockStatement" && hasPrecedingFalsyReturn(source, parent, cur, flags);
}

function hasPrecedingFalsyReturn(
  source: SourceCode,
  block: ESTree.BlockStatement,
  cur: Node,
  flags: MountedFlagMap,
): boolean {
  // Hoisted function declarations can be called above a preceding early return.
  if (cur.type === "FunctionDeclaration") return false;
  for (const stmt of block.body) {
    if (stmt === cur) break;
    if (
      stmt.type === "IfStatement" &&
      stmt.alternate === null &&
      unconditionallyTerminates(stmt.consequent) &&
      isFalsyMountedTest(source, stmt.test, flags)
    ) {
      return true;
    }
  }
  return false;
}

function isTruthyMountedTest(source: SourceCode, node: Node, flags: MountedFlagMap): boolean {
  const expr = unwrapExpression(node);
  if (mountedFlagKind(source, expr, flags) !== null) return true;
  if (expr.type === "LogicalExpression" && expr.operator === "&&") {
    return isTruthyMountedTest(source, expr.left, flags) || isTruthyMountedTest(source, expr.right, flags);
  }
  return expr.type === "BinaryExpression" && matchesMountedBooleanCompare(source, expr, flags, true);
}

function isFalsyMountedTest(source: SourceCode, node: Node, flags: MountedFlagMap): boolean {
  const expr = unwrapExpression(node);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    return isTruthyMountedTest(source, expr.argument, flags);
  }
  if (expr.type === "LogicalExpression" && expr.operator === "||") {
    return isFalsyMountedTest(source, expr.left, flags) || isFalsyMountedTest(source, expr.right, flags);
  }
  return expr.type === "BinaryExpression" && matchesMountedBooleanCompare(source, expr, flags, false);
}

function matchesMountedBooleanCompare(
  source: SourceCode,
  expr: ESTree.BinaryExpression | ESTree.PrivateInExpression,
  flags: MountedFlagMap,
  expectTruthy: boolean,
): boolean {
  if (expr.left.type === "PrivateIdentifier") return false;
  const isEq = expr.operator === "===" || expr.operator === "==";
  const isNeq = expr.operator === "!==" || expr.operator === "!=";
  if (!isEq && !isNeq) return false;
  const expectedLiteral = isEq ? expectTruthy : !expectTruthy;
  const matchesSide = (flagSide: Node, literalSide: Node): boolean => {
    if (staticValue(literalSide)?.value !== expectedLiteral) return false;
    const kind = mountedFlagKind(source, flagSide, flags);
    return kind !== null && (expectedLiteral || kind === "strict-false");
  };
  return matchesSide(expr.left, expr.right) || matchesSide(expr.right, expr.left);
}

function componentVariable(source: SourceCode, fn: FunctionNode): TsVariable | null {
  if (fn.type === "FunctionDeclaration" && fn.id !== null) {
    const found = source.getDeclaredVariables(fn).find((v) => v.name === fn.id?.name);
    return found === undefined ? null : tsVariable(found);
  }
  let cur: Node = outerExpression(fn);
  let parent = parentOf(cur);
  if (parent?.type === "CallExpression" && parent.arguments[0] === cur) {
    cur = outerExpression(parent);
    parent = parentOf(cur);
  }
  if (parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" && parent.init === cur) {
    const idName = parent.id.name;
    const found = source.getDeclaredVariables(parent).find((v) => v.name === idName);
    return found === undefined ? null : tsVariable(found);
  }
  return null;
}

function variableIsExported(variable: TsVariable): boolean {
  const defNode = variable.defs[0]?.node;
  const decl = defNode?.type === "VariableDeclarator" ? parentOf(defNode) : defNode;
  if (decl != null && /^Export/u.test(parentOf(decl)?.type ?? "")) return true;
  return variable.references.some(({ identifier }) => /^Export/u.test(parentOf(identifier)?.type ?? ""));
}

function mountedFlagKind(source: SourceCode, node: Node, flags: MountedFlagMap): MountedFlagKind | null {
  let current = unwrapExpression(node);
  const seen = new Set<Node>();
  for (let hop = 0; hop < MAX_ALIAS_HOPS; hop += 1) {
    if (current.type !== "Identifier" || seen.has(current)) return null;
    seen.add(current);
    const variable = findVariable(source.getScope(current), current.name);
    if (variable !== null) {
      const found = flags.get(variable);
      if (found !== undefined) return found;
    }
    const resolved = localValue(source, current);
    if (resolved === null) return null;
    current = unwrapExpression(resolved);
  }
  return null;
}

function isReactHookCall(source: SourceCode, callee: Node, hookName: string): boolean {
  if (reactHook(source, callee, hookName)) return true;
  const target = unwrapExpression(callee);
  if (target.type === "Identifier") {
    return (target.name === hookName && isUnshadowedGlobal(source, target)) || isDestructuredReactHook(source, target, hookName);
  }
  if (target.type === "MemberExpression" && !target.optional && staticPropertyName(target, source) === hookName) {
    const object = unwrapExpression(target.object);
    return object.type === "Identifier" && object.name === "React" && isUnshadowedGlobal(source, object);
  }
  return false;
}

function isDestructuredReactHook(source: SourceCode, id: Identifier, hookName: string): boolean {
  const variable = findVariable(source.getScope(id), id.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator") return false;
  const declarator = def.node;
  if (declarator.id.type !== "ObjectPattern" || declarator.init === null) return false;
  const init = unwrapExpression(declarator.init);
  if (!isReactNamespaceRef(source, init)) return false;
  return declarator.id.properties.some(
    (prop) =>
      prop.type === "Property" &&
      bindingPropertyName(prop, source) === hookName &&
      prop.value.type === "Identifier" &&
      prop.value.name === id.name,
  );
}

function bindingPropertyName(prop: ESTree.BindingProperty, source: SourceCode): string | null {
  const direct = getPropertyName(prop);
  if (direct !== null || !prop.computed) return direct;
  return scopedStaticString(prop.key, source);
}

function isReactNamespaceRef(source: SourceCode, node: Node): boolean {
  if (node.type !== "Identifier") return false;
  const binding = importBinding(source, node);
  if (binding !== null) {
    return binding.source === "react" && (binding.imported === "default" || binding.imported === "*");
  }
  return node.name === "React" && isUnshadowedGlobal(source, node);
}

function resolveLocalCallable(source: SourceCode, expr: Node): FunctionNode | null {
  const direct = resolveLocalFunction(source, expr);
  if (direct !== null) return direct;
  const unwrapped = unwrapExpression(expr);
  return unwrapped.type === "MemberExpression" ? resolveLocalObjectMethod(source, unwrapped) : null;
}

function resolveLocalFunction(source: SourceCode, expr: Node): FunctionNode | null {
  let current = unwrapExpression(expr);
  const seen = new Set<Node>();
  for (let hop = 0; hop < MAX_ALIAS_HOPS; hop += 1) {
    if (isFunction(current)) return current;
    if (current.type !== "Identifier" || seen.has(current)) return null;
    seen.add(current);
    const resolved = localValue(source, current) ?? resolveDestructuredLocalValue(source, current);
    if (resolved === null) return null;
    current = unwrapExpression(resolved);
  }
  return null;
}

function resolveDestructuredLocalValue(source: SourceCode, id: Identifier): Node | null {
  const variable = findVariable(source.getScope(id), id.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator") return null;
  const declarator = def.node;
  if (declarator.id.type !== "ObjectPattern" || declarator.init === null) return null;
  const objExpr = resolveLocalObjectExpression(source, declarator.init);
  if (objExpr === null) return null;
  return findDestructuredObjectProperty(source, declarator.id, objExpr, id.name) ?? null;
}

function resolveLocalObjectMethod(source: SourceCode, member: ESTree.MemberExpression): FunctionNode | null {
  const object = unwrapExpression(member.object);
  if (object.type !== "Identifier") return null;
  const methodName = staticPropertyName(member, source);
  if (methodName === null) return null;
  const obj = resolveLocalObjectExpression(source, object);
  if (obj === null) return null;
  for (const prop of obj.properties) {
    if (prop.type === "Property" && staticPropertyName(prop, source) === methodName) {
      return resolveLocalFunction(source, prop.value);
    }
  }
  return null;
}

function resolveLocalObjectExpression(source: SourceCode, expr: Node): ESTree.ObjectExpression | null {
  let current = unwrapExpression(expr);
  const seen = new Set<Node>();
  for (let hop = 0; hop < MAX_ALIAS_HOPS; hop += 1) {
    if (current.type === "ObjectExpression") return current;
    if (current.type !== "Identifier" || seen.has(current)) return null;
    seen.add(current);
    const resolved = localValue(source, current);
    if (resolved === null) return null;
    current = unwrapExpression(resolved);
  }
  return null;
}

function resolveGlobalContainer(source: SourceCode, expr: Node): string | null {
  let current = unwrapExpression(expr);
  const seen = new Set<Node>();
  for (let hop = 0; hop < MAX_ALIAS_HOPS; hop += 1) {
    if (current.type !== "Identifier" || seen.has(current)) return null;
    seen.add(current);
    if (GLOBAL_CONTAINERS.has(current.name) && isUnshadowedGlobal(source, current)) {
      return current.name;
    }
    const resolved = localValue(source, current);
    if (resolved === null) return null;
    current = unwrapExpression(resolved);
  }
  return null;
}

function staticFalsyKind(node: Node): MountedFlagKind | null {
  if (isNullish(node)) return "falsy";
  const evaluated = staticValue(node);
  if (evaluated === null || evaluated.value) return null;
  return evaluated.value === false ? "strict-false" : "falsy";
}
