/**
 * @fileoverview no-canceled-effect-guard — disallow ref guards written before deferred work completes when cleanup cancels that work without resetting the ref.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import {
  contains,
  forEachAstChild,
  isErasedExpression,
  isFunction,
  isNullish,
  outerExpression,
  parentOf,
  unconditionallyTerminates,
  unwrapChain,
  unwrapExpression,
} from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { sameTokens } from "../utils/same-tokens.js";
import { localValue } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";
import { importBinding } from "./_import-binding.js";
import { type FunctionNode, isProductCode } from "./_server-reads.js";

const NAME = "no-canceled-effect-guard";
const EFFECT_MENTION_RE = /\buse(?:Layout)?Effect\b/u;
const CURRENT_MENTION_RE = /\bcurrent\b/u;
const MAX_HOPS = 10;

const TIMER_CANCEL_NAMES: ReadonlySet<string> = new Set([
  "cancelAnimationFrame",
  "cancelIdleCallback",
  "clearInterval",
  "clearTimeout",
]);

const GLOBAL_TIMER_HOSTS: ReadonlySet<string> = new Set(["globalThis", "self", "window"]);

const LISTENER_CANCEL_METHODS: ReadonlySet<string> = new Set(["off", "removeEventListener"]);

const RESOURCE_CANCEL_METHODS: ReadonlySet<string> = new Set([
  "abort",
  "cancel",
  "close",
  "disconnect",
  "terminate",
  "unobserve",
  "unsubscribe",
]);

const ASYNC_ABORT_METHODS: ReadonlySet<string> = new Set(["abort", "cancel"]);

const PROMISE_CHAIN_METHODS: ReadonlySet<string> = new Set(["catch", "finally", "then"]);

const REF_TYPE_NAMES: ReadonlySet<string> = new Set(["MutableRefObject", "RefObject"]);

const NON_NULLISH_CALL_NAMES: ReadonlySet<string> = new Set(["BigInt", "Boolean", "Number", "String", "Symbol"]);

const NOW_HOSTS: ReadonlySet<string> = new Set(["Date", "performance"]);

const CALLBACK_WRAPPER_HOOKS: ReadonlySet<string> = new Set(["useCallback", "useEffectEvent"]);

const TIMER_SCHEDULE_NAMES: ReadonlySet<string> = new Set([
  "requestAnimationFrame",
  "requestIdleCallback",
  "setInterval",
  "setTimeout",
]);

const DEFERRED_WORK_METHODS: ReadonlySet<string> = new Set([
  "addEventListener",
  "animate",
  "catch",
  "finally",
  "observe",
  "on",
  "subscribe",
  "then",
]);

const DEFERRED_NEW_CONSTRUCTORS: ReadonlySet<string> = new Set([
  "AbortController",
  "EventSource",
  "IntersectionObserver",
  "MutationObserver",
  "ResizeObserver",
  "WebSocket",
  "Worker",
]);

const EMPTY_PARAM_MAP: ReadonlyMap<TsVariable, TsVariable> = new Map();

type OrderOp = "<" | "<=" | ">" | ">=";
type ComparisonOp = "===" | "==" | "!==" | "!=" | OrderOp;
type WriteKind = "assign" | "decrement" | "increment";

interface RefAlias {
  readonly ref: TsVariable;
  readonly readPos: number;
}

interface RefWrite {
  readonly node: ESTree.AssignmentExpression | ESTree.UpdateExpression;
  readonly ref: TsVariable;
  readonly kind: WriteKind;
  readonly rhs: Node | null;
  readonly delta: number;
  readonly orderPos: number;
  readonly unconditional: boolean;
}

interface CleanupInfo {
  readonly returnStmt: ESTree.ReturnStatement;
  readonly functions: readonly FunctionNode[];
  readonly cancelsTimer: boolean;
  readonly cancelsAsyncOrSub: boolean;
  readonly canceledVars: ReadonlySet<TsVariable>;
  readonly asyncCancelVars: ReadonlySet<TsVariable>;
  readonly refWrites: readonly RefWrite[];
}

interface BranchFacts {
  readonly equalities: readonly (readonly [Node, Node])[];
  readonly nonNullish: readonly Node[];
  readonly truthy: readonly Node[];
}

interface GuardContext {
  readonly test: Node;
  readonly skipWhenTestIs: boolean;
  readonly guardRange: readonly [number, number];
  readonly scopeNode: Node;
  readonly isWorkBlock: boolean;
  readonly branchFacts: BranchFacts;
}

interface Violation {
  readonly node: ESTree.AssignmentExpression | ESTree.UpdateExpression;
  readonly refName: string;
}

interface ResolvedTypeInfo {
  readonly typeNode: Node;
  readonly optional: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Require React effects whose cleanup cancels deferred or async work to reset or defer any ref guard written before that work finishes.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      canceledEffectGuard:
        "`{{ref}}.current` is updated before the effect's deferred work finishes, but cleanup cancels that work without resetting `{{ref}}.current`. On React Strict Mode remounts, `<Activity>` restores, or dependency changes, the guard stays latched and skips re-running the unfinished work. Reset `{{ref}}.current` in the cleanup when the work has not finished, or update `{{ref}}.current` only after the work completes.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return isProductCode(context) && EFFECT_MENTION_RE.test(text) && CURRENT_MENTION_RE.test(text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        if (!isEffectHookCall(source, node)) return;
        const callbackArg = node.arguments[0];
        if (callbackArg === undefined || callbackArg.type === "SpreadElement") return;
        const effectFn = resolveLocalFn(source, callbackArg);
        if (effectFn === null || effectFn.body?.type !== "BlockStatement") return;

        const violations = new EffectGuardAnalyzer(source, effectFn, effectFn.body).analyze();
        for (const violation of violations) {
          context.report({
            node: violation.node,
            messageId: "canceledEffectGuard",
            data: { ref: violation.refName },
          });
        }
      },
    };
  },
});

class EffectGuardAnalyzer {
  readonly #source: SourceCode;
  readonly #effectFn: FunctionNode;
  readonly #effectBody: ESTree.BlockStatement;
  readonly #refAliases = new Map<TsVariable, RefAlias>();
  readonly #valueAliases = new Map<TsVariable, Node>();
  readonly #deferredReads = new Map<TsVariable, Set<string>>();
  readonly #localBoolFlags = new Map<TsVariable, Map<string, boolean>>();
  readonly #abortListeners = new Map<TsVariable, FunctionNode[]>();

  constructor(source: SourceCode, effectFn: FunctionNode, effectBody: ESTree.BlockStatement) {
    this.#source = source;
    this.#effectFn = effectFn;
    this.#effectBody = effectBody;
  }

  analyze(): readonly Violation[] {
    const rawCleanups = this.#collectRawCleanups();
    if (rawCleanups.length === 0) return [];

    const cleanupFns = new Set<FunctionNode>(rawCleanups.flatMap((entry) => entry.functions));
    this.#collectDeferredReads(cleanupFns);
    this.#collectTopLevelAliasesAndFlags();
    this.#collectAbortListeners(cleanupFns);

    const cleanups = rawCleanups
      .map((entry) => this.#inspectCleanup(entry.returnStmt, entry.functions))
      .filter((info) => info.cancelsTimer || info.cancelsAsyncOrSub);
    if (cleanups.length === 0) return [];

    const candidateRefs = this.#collectCandidateRefs(cleanupFns);
    if (candidateRefs.size === 0) return [];

    const violations: Violation[] = [];
    for (const refVar of candidateRefs) {
      const hit = this.#checkRef(refVar, cleanups, cleanupFns);
      if (hit !== null) violations.push({ node: hit, refName: refVar.name });
    }
    return violations;
  }

  #collectRawCleanups(): readonly { readonly returnStmt: ESTree.ReturnStatement; readonly functions: readonly FunctionNode[] }[] {
    const results: { readonly returnStmt: ESTree.ReturnStatement; readonly functions: readonly FunctionNode[] }[] = [];
    const visit = (node: Node): void => {
      if (isFunction(node)) return;
      if (node.type === "ReturnStatement" && node.argument !== null && !isNullish(node.argument)) {
        const fns = collectCleanupFunctions(this.#source, node.argument);
        if (fns.length > 0) results.push({ returnStmt: node, functions: fns });
        return;
      }
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(this.#effectBody);
    return results;
  }

  #collectDeferredReads(cleanupFns: ReadonlySet<FunctionNode>): void {
    const visitCallback = (node: Node): void => {
      if (node.type.startsWith("TS") && !isErasedExpression(node)) return;
      if (node.type === "MemberExpression" && !isAssignmentTarget(node)) {
        const obj = unwrapExpression(node.object);
        const propName = staticPropertyName(node, this.#source);
        if (obj.type === "Identifier" && propName !== null) {
          const variable = findVariable(this.#source.getScope(obj), obj.name);
          if (variable !== null) this.#recordDeferredRead(variable, propName);
        }
      } else if (node.type === "Identifier" && !isPropertyKey(node) && !isAssignmentTarget(node)) {
        const variable = findVariable(this.#source.getScope(node), node.name);
        if (variable !== null) this.#recordDeferredRead(variable, "");
      }
      forEachAstChild(node, this.#source.visitorKeys, visitCallback);
    };

    const visitEffect = (node: Node): void => {
      if (isFunction(node)) {
        if (!cleanupFns.has(node) && node.body !== null) visitCallback(node.body);
        return;
      }
      forEachAstChild(node, this.#source.visitorKeys, visitEffect);
    };
    visitEffect(this.#effectBody);
  }

  #recordDeferredRead(variable: TsVariable, prop: string): void {
    let props = this.#deferredReads.get(variable);
    if (props === undefined) {
      props = new Set<string>();
      this.#deferredReads.set(variable, props);
    }
    props.add(prop);
  }

  #collectTopLevelAliasesAndFlags(): void {
    const visit = (node: Node): void => {
      if (isFunction(node)) return;
      if (node.type === "VariableDeclarator" && node.init !== null) {
        this.#recordDeclaratorAlias(node);
        this.#recordLocalBoolFlag(node);
      } else if (node.type === "AssignmentExpression") {
        this.#invalidateSyncMutatedFlag(node.left);
      }
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(this.#effectBody);
  }

  #recordDeclaratorAlias(declarator: ESTree.VariableDeclarator): void {
    if (declarator.init === null) return;
    const init = unwrapExpression(declarator.init);
    if (declarator.id.type === "Identifier") {
      this.#recordIdentifierAlias(declarator.id, init, declarator.range[0]);
      return;
    }
    if (declarator.id.type === "ObjectPattern") {
      this.#recordObjectPatternAlias(declarator.id, init, declarator.range[0]);
    }
  }

  #recordIdentifierAlias(id: Identifier, init: Node, readPos: number): void {
    const aliasVar = findVariable(this.#source.getScope(id), id.name);
    if (aliasVar === null) return;
    const refVar = this.#readRefCurrent(init);
    if (refVar !== null) {
      this.#refAliases.set(aliasVar, { ref: refVar, readPos });
    } else if (isSingleInitBinding(aliasVar)) {
      this.#valueAliases.set(aliasVar, init);
    }
  }

  #recordObjectPatternAlias(pattern: ESTree.ObjectPattern, init: Node, readPos: number): void {
    if (init.type !== "Identifier") return;
    const refVar = findVariable(this.#source.getScope(init), init.name);
    if (refVar === null || !isPersistentRef(this.#source, refVar, this.#effectFn)) return;
    for (const prop of pattern.properties) {
      if (prop.type === "Property" && bindingKey(prop, this.#source) === "current" && prop.value.type === "Identifier") {
        const aliasVar = findVariable(this.#source.getScope(prop.value), prop.value.name);
        if (aliasVar !== null) this.#refAliases.set(aliasVar, { ref: refVar, readPos });
      }
    }
  }

  #recordLocalBoolFlag(declarator: ESTree.VariableDeclarator): void {
    if (declarator.id.type !== "Identifier" || declarator.init === null) return;
    const flagVar = findVariable(this.#source.getScope(declarator.id), declarator.id.name);
    if (flagVar === null) return;
    const init = unwrapExpression(declarator.init);
    const val = staticValue(init);
    if (val !== null && typeof val.value === "boolean") {
      this.#setLocalBoolFlag(flagVar, "", val.value);
      return;
    }
    if (init.type !== "ObjectExpression") return;
    for (const prop of init.properties) {
      if (prop.type !== "Property") continue;
      const key = staticPropertyName(prop, this.#source);
      const propVal = key === null ? null : staticValue(prop.value);
      if (key !== null && propVal !== null && typeof propVal.value === "boolean") {
        this.#setLocalBoolFlag(flagVar, key, propVal.value);
      }
    }
  }

  #setLocalBoolFlag(flagVar: TsVariable, prop: string, initial: boolean): void {
    let map = this.#localBoolFlags.get(flagVar);
    if (map === undefined) {
      map = new Map<string, boolean>();
      this.#localBoolFlags.set(flagVar, map);
    }
    map.set(prop, initial);
  }

  #invalidateSyncMutatedFlag(target: Node): void {
    const left = unwrapExpression(target);
    if (left.type === "Identifier") {
      const flagVar = findVariable(this.#source.getScope(left), left.name);
      if (flagVar !== null) this.#localBoolFlags.get(flagVar)?.delete("");
      return;
    }
    if (left.type !== "MemberExpression") return;
    const obj = unwrapExpression(left.object);
    const prop = staticPropertyName(left, this.#source);
    if (obj.type !== "Identifier" || prop === null) return;
    const flagVar = findVariable(this.#source.getScope(obj), obj.name);
    if (flagVar !== null) this.#localBoolFlags.get(flagVar)?.delete(prop);
  }

  #collectAbortListeners(cleanupFns: ReadonlySet<FunctionNode>): void {
    const visit = (node: Node): void => {
      if (isFunction(node) && cleanupFns.has(node)) return;
      if (node.type === "CallExpression") this.#recordAbortAddListener(node);
      else if (node.type === "AssignmentExpression" && node.operator === "=") this.#recordOnAbortAssignment(node);
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(this.#effectBody);
  }

  #recordAbortAddListener(call: ESTree.CallExpression): void {
    const callee = unwrapChain(call.callee);
    if (callee.type !== "MemberExpression" || staticPropertyName(callee, this.#source) !== "addEventListener") return;
    const [eventArg, handlerArg] = call.arguments;
    if (
      eventArg === undefined ||
      handlerArg === undefined ||
      handlerArg.type === "SpreadElement" ||
      scopedStaticString(eventArg, this.#source) !== "abort"
    ) {
      return;
    }
    const ctrlVar = this.#resolveAbortControllerOfSignal(callee.object);
    const handlerFn = ctrlVar === null ? null : resolveLocalFn(this.#source, handlerArg);
    if (ctrlVar !== null && handlerFn !== null) this.#pushAbortListener(ctrlVar, handlerFn);
  }

  #recordOnAbortAssignment(assign: ESTree.AssignmentExpression): void {
    const left = unwrapExpression(assign.left);
    if (left.type !== "MemberExpression" || staticPropertyName(left, this.#source) !== "onabort") return;
    const ctrlVar = this.#resolveAbortControllerOfSignal(left.object);
    const handlerFn = ctrlVar === null ? null : resolveLocalFn(this.#source, assign.right);
    if (ctrlVar !== null && handlerFn !== null) this.#pushAbortListener(ctrlVar, handlerFn);
  }

  #resolveAbortControllerOfSignal(signalExpr: Node): TsVariable | null {
    const resolved = this.#resolveValueAlias(unwrapChain(signalExpr));
    if (resolved.type !== "MemberExpression" || staticPropertyName(resolved, this.#source) !== "signal") return null;
    const obj = unwrapChain(resolved.object);
    return obj.type === "Identifier" ? findVariable(this.#source.getScope(obj), obj.name) : null;
  }

  #pushAbortListener(ctrlVar: TsVariable, fn: FunctionNode): void {
    let list = this.#abortListeners.get(ctrlVar);
    if (list === undefined) {
      list = [];
      this.#abortListeners.set(ctrlVar, list);
    }
    list.push(fn);
  }

  #inspectCleanup(returnStmt: ESTree.ReturnStatement, functions: readonly FunctionNode[]): CleanupInfo {
    let cancelsTimer = false;
    let cancelsAsyncOrSub = false;
    const canceledVars = new Set<TsVariable>();
    const asyncCancelVars = new Set<TsVariable>();
    const abortedControllers = new Set<TsVariable>();
    const refWrites: RefWrite[] = [];
    const seenCalls = new Set<string>();

    const walkCleanupNode = (
      node: Node,
      depth: number,
      skipResets: boolean,
      paramMap: ReadonlyMap<TsVariable, TsVariable>,
    ): void => {
      if (depth > MAX_HOPS || (node.type.startsWith("TS") && !isErasedExpression(node)) || isFunction(node)) return;

      if (node.type === "VariableDeclarator" && node.id.type === "Identifier" && node.init !== null) {
        this.#recordIdentifierAlias(node.id, unwrapExpression(node.init), node.range[0]);
      } else if (node.type === "IfStatement") {
        this.#walkCleanupIf(node, depth, skipResets, paramMap, walkCleanupNode);
        return;
      } else if (node.type === "LogicalExpression" && (node.operator === "&&" || node.operator === "||")) {
        this.#walkCleanupLogical(node, depth, skipResets, paramMap, walkCleanupNode);
        return;
      } else if (node.type === "CallExpression") {
        const hit = this.#classifyCleanupCall(node, canceledVars, asyncCancelVars, abortedControllers);
        if (hit === "timer") cancelsTimer = true;
        else if (hit === "async") cancelsAsyncOrSub = true;
        this.#walkCleanupHelperCall(node, depth, skipResets, paramMap, seenCalls, walkCleanupNode);
      } else if (node.type === "AssignmentExpression" || node.type === "UpdateExpression") {
        this.#inspectCleanupMutation(node, skipResets, paramMap, canceledVars, asyncCancelVars, refWrites, () => {
          cancelsAsyncOrSub = true;
        });
      }
      forEachAstChild(node, this.#source.visitorKeys, (child) => {
        walkCleanupNode(child, depth, skipResets, paramMap);
      });
    };

    for (const fn of functions) {
      const key = `${fn.range[0]}:`;
      if (fn.body !== null && !seenCalls.has(key)) {
        seenCalls.add(key);
        walkCleanupNode(fn.body, 0, false, EMPTY_PARAM_MAP);
      }
    }

    for (const ctrlVar of abortedControllers) {
      for (const listener of this.#abortListeners.get(ctrlVar) ?? []) {
        const key = `${listener.range[0]}:abort`;
        if (listener.body !== null && !seenCalls.has(key)) {
          seenCalls.add(key);
          walkCleanupNode(listener.body, 1, false, EMPTY_PARAM_MAP);
        }
      }
    }

    return { returnStmt, functions, cancelsTimer, cancelsAsyncOrSub, canceledVars, asyncCancelVars, refWrites };
  }

  #walkCleanupHelperCall(
    call: ESTree.CallExpression,
    depth: number,
    skipResets: boolean,
    paramMap: ReadonlyMap<TsVariable, TsVariable>,
    seenCalls: Set<string>,
    walk: (node: Node, depth: number, skipResets: boolean, params: ReadonlyMap<TsVariable, TsVariable>) => void,
  ): void {
    const helper = resolveLocalFn(this.#source, call.callee);
    if (helper === null || helper.body === null) return;
    const nextMap = this.#buildHelperParamMap(helper, call.arguments, paramMap);
    const key = `${helper.range[0]}:${[...nextMap.values()].map((v) => v.name).join(",")}`;
    if (seenCalls.has(key)) return;
    seenCalls.add(key);
    walk(helper.body, depth + 1, skipResets, nextMap);
  }

  #buildHelperParamMap(
    helper: FunctionNode,
    args: readonly Node[],
    outerMap: ReadonlyMap<TsVariable, TsVariable>,
  ): ReadonlyMap<TsVariable, TsVariable> {
    const map = new Map<TsVariable, TsVariable>();
    const declaredByName = new Map(this.#source.getDeclaredVariables(helper).map((v) => [v.name, v]));
    for (let i = 0; i < helper.params.length; i += 1) {
      const param = helper.params[i];
      const arg = args[i];
      if (param?.type !== "Identifier" || arg === undefined || arg.type === "SpreadElement") continue;
      const argNode = unwrapExpression(arg);
      if (argNode.type !== "Identifier") continue;
      const rawArgVar = findVariable(this.#source.getScope(argNode), argNode.name);
      if (rawArgVar === null) continue;
      const mappedArg = outerMap.get(rawArgVar) ?? rawArgVar;
      if (!isPersistentRef(this.#source, mappedArg, this.#effectFn)) continue;
      const paramVar = declaredByName.get(param.name);
      if (paramVar !== undefined) map.set(paramVar as TsVariable, mappedArg);
    }
    return map;
  }

  #walkCleanupIf(
    stmt: ESTree.IfStatement,
    depth: number,
    skipResets: boolean,
    paramMap: ReadonlyMap<TsVariable, TsVariable>,
    walk: (node: Node, depth: number, skipResets: boolean, params: ReadonlyMap<TsVariable, TsVariable>) => void,
  ): void {
    walk(stmt.test, depth, skipResets, paramMap);
    const staticTest = staticValue(stmt.test);
    if (staticTest !== null) {
      if (staticTest.value) walk(stmt.consequent, depth, skipResets, paramMap);
      else if (stmt.alternate !== null) walk(stmt.alternate, depth, skipResets, paramMap);
      return;
    }
    const invertedCons = this.#conditionContradictsInitialFlags(stmt.test, true);
    walk(stmt.consequent, depth, skipResets || invertedCons, paramMap);
    if (stmt.alternate !== null) {
      const invertedAlt = this.#conditionContradictsInitialFlags(stmt.test, false);
      walk(stmt.alternate, depth, skipResets || invertedAlt, paramMap);
    }
  }

  #walkCleanupLogical(
    expr: ESTree.LogicalExpression,
    depth: number,
    skipResets: boolean,
    paramMap: ReadonlyMap<TsVariable, TsVariable>,
    walk: (node: Node, depth: number, skipResets: boolean, params: ReadonlyMap<TsVariable, TsVariable>) => void,
  ): void {
    walk(expr.left, depth, skipResets, paramMap);
    const leftStatic = staticValue(expr.left);
    if (leftStatic !== null) {
      const shortCircuits = expr.operator === "&&" ? !leftStatic.value : Boolean(leftStatic.value);
      if (!shortCircuits) walk(expr.right, depth, skipResets, paramMap);
      return;
    }
    const rightRequires = expr.operator === "&&";
    const invertedRight = this.#conditionContradictsInitialFlags(expr.left, rightRequires);
    walk(expr.right, depth, skipResets || invertedRight, paramMap);
  }

  #conditionContradictsInitialFlags(node: Node, holds: boolean): boolean {
    const expr = unwrapExpression(node);
    if (expr.type === "UnaryExpression" && expr.operator === "!") {
      return this.#conditionContradictsInitialFlags(expr.argument, !holds);
    }
    if (expr.type === "LogicalExpression" && ((holds && expr.operator === "&&") || (!holds && expr.operator === "||"))) {
      return (
        this.#conditionContradictsInitialFlags(expr.left, holds) ||
        this.#conditionContradictsInitialFlags(expr.right, holds)
      );
    }
    const flagInitial = this.#readLocalBoolFlagInitial(expr);
    if (flagInitial !== null) return flagInitial !== holds;
    if (expr.type === "BinaryExpression" && expr.left.type !== "PrivateIdentifier") {
      return this.#binaryContradictsInitialFlag(expr, holds);
    }
    return false;
  }

  #binaryContradictsInitialFlag(expr: ESTree.BinaryExpression | ESTree.PrivateInExpression, holds: boolean): boolean {
    if (expr.left.type === "PrivateIdentifier") return false;
    const isEq = expr.operator === "===" || expr.operator === "==";
    const isNeq = expr.operator === "!==" || expr.operator === "!=";
    if (!isEq && !isNeq) return false;
    const expectEqual = isEq ? holds : !holds;
    const leftFlag = this.#readLocalBoolFlagInitial(expr.left);
    const rightFlag = this.#readLocalBoolFlagInitial(expr.right);
    if (leftFlag !== null) {
      const rv = staticValue(expr.right);
      return rv !== null && typeof rv.value === "boolean" && (leftFlag === rv.value) !== expectEqual;
    }
    if (rightFlag !== null) {
      const lv = staticValue(expr.left);
      return lv !== null && typeof lv.value === "boolean" && (rightFlag === lv.value) !== expectEqual;
    }
    return false;
  }

  #readLocalBoolFlagInitial(node: Node): boolean | null {
    const expr = unwrapExpression(node);
    if (expr.type === "Identifier") {
      const v = findVariable(this.#source.getScope(expr), expr.name);
      return v === null ? null : (this.#localBoolFlags.get(v)?.get("") ?? null);
    }
    if (expr.type !== "MemberExpression") return null;
    const obj = unwrapExpression(expr.object);
    const prop = staticPropertyName(expr, this.#source);
    if (obj.type !== "Identifier" || prop === null) return null;
    const v = findVariable(this.#source.getScope(obj), obj.name);
    return v === null ? null : (this.#localBoolFlags.get(v)?.get(prop) ?? null);
  }

  #classifyCleanupCall(
    call: ESTree.CallExpression,
    canceledVars: Set<TsVariable>,
    asyncCancelVars: Set<TsVariable>,
    abortedControllers: Set<TsVariable>,
  ): "timer" | "async" | null {
    const callee = unwrapChain(call.callee);
    if (callee.type === "Identifier" && TIMER_CANCEL_NAMES.has(callee.name)) {
      addArgVariables(this.#source, call.arguments, canceledVars);
      return "timer";
    }
    if (callee.type !== "MemberExpression") return null;
    const prop = staticPropertyName(callee, this.#source);
    if (prop === null) return null;

    const obj = unwrapChain(callee.object);
    if (TIMER_CANCEL_NAMES.has(prop) && obj.type === "Identifier" && GLOBAL_TIMER_HOSTS.has(obj.name)) {
      addArgVariables(this.#source, call.arguments, canceledVars);
      return "timer";
    }
    if (LISTENER_CANCEL_METHODS.has(prop)) {
      addArgVariables(this.#source, call.arguments, canceledVars);
      return "async";
    }
    if (RESOURCE_CANCEL_METHODS.has(prop)) {
      addRootVariable(this.#source, obj, canceledVars);
      if (ASYNC_ABORT_METHODS.has(prop)) addRootVariable(this.#source, obj, asyncCancelVars);
      if (prop === "abort") addRootVariable(this.#source, obj, abortedControllers);
      return "async";
    }
    return null;
  }

  #inspectCleanupMutation(
    node: ESTree.AssignmentExpression | ESTree.UpdateExpression,
    skipResets: boolean,
    paramMap: ReadonlyMap<TsVariable, TsVariable>,
    canceledVars: Set<TsVariable>,
    asyncCancelVars: Set<TsVariable>,
    refWrites: RefWrite[],
    markAsyncCancel: () => void,
  ): void {
    if (!skipResets) {
      const refWrite = this.#extractRefWrite(node, node.range[0], true, paramMap);
      if (refWrite !== null) refWrites.push(refWrite);
    }
    if (node.type !== "AssignmentExpression" || node.operator !== "=") return;

    const left = unwrapExpression(node.left);
    if (left.type === "Identifier") {
      const variable = findVariable(this.#source.getScope(left), left.name);
      if (variable !== null && this.#deferredReads.get(variable)?.has("") === true) {
        canceledVars.add(variable);
        asyncCancelVars.add(variable);
        markAsyncCancel();
      }
      return;
    }
    if (left.type !== "MemberExpression") return;
    const prop = staticPropertyName(left, this.#source);
    const obj = unwrapExpression(left.object);
    if (prop === null || obj.type !== "Identifier") return;
    const variable = findVariable(this.#source.getScope(obj), obj.name);
    if (variable !== null && this.#deferredReads.get(variable)?.has(prop) === true) {
      canceledVars.add(variable);
      asyncCancelVars.add(variable);
      markAsyncCancel();
    }
  }

  #collectCandidateRefs(cleanupFns: ReadonlySet<FunctionNode>): ReadonlySet<TsVariable> {
    const refs = new Set<TsVariable>();
    const visit = (node: Node): void => {
      if (isFunction(node) && cleanupFns.has(node)) return;
      if (node.type === "AssignmentExpression" || node.type === "UpdateExpression") {
        const write = this.#extractRefWrite(node, node.range[0], false);
        if (write !== null) refs.add(write.ref);
      } else if (node.type === "CallExpression") {
        const helper = resolveLocalFn(this.#source, node.callee);
        if (helper !== null && helper.body !== null && !contains(this.#effectFn, helper)) {
          this.#collectRefsInBody(helper.body, refs);
        }
      }
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(this.#effectBody);
    return refs;
  }

  #collectRefsInBody(body: Node, refs: Set<TsVariable>): void {
    const visit = (node: Node): void => {
      if (isFunction(node)) return;
      if (node.type === "AssignmentExpression" || node.type === "UpdateExpression") {
        const write = this.#extractRefWrite(node, node.range[0], false);
        if (write !== null) refs.add(write.ref);
      }
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(body);
  }

  #extractRefWrite(
    node: ESTree.AssignmentExpression | ESTree.UpdateExpression,
    orderPos: number,
    unconditional: boolean,
    paramMap: ReadonlyMap<TsVariable, TsVariable> = EMPTY_PARAM_MAP,
  ): RefWrite | null {
    if (node.type === "UpdateExpression") {
      const ref = this.#readRefCurrent(node.argument, paramMap);
      if (ref === null) return null;
      const kind: WriteKind = node.operator === "++" ? "increment" : "decrement";
      return { node, ref, kind, rhs: null, delta: kind === "increment" ? 1 : -1, orderPos, unconditional };
    }
    const ref = this.#readRefCurrent(node.left, paramMap);
    if (ref === null) return null;
    if (node.operator === "=" || node.operator === "||=" || node.operator === "??=") {
      return { node, ref, kind: "assign", rhs: node.right, delta: 0, orderPos, unconditional };
    }
    return this.#extractCompoundDeltaWrite(node, ref, orderPos, unconditional);
  }

  #extractCompoundDeltaWrite(
    node: ESTree.AssignmentExpression,
    ref: TsVariable,
    orderPos: number,
    unconditional: boolean,
  ): RefWrite | null {
    if (node.operator !== "+=" && node.operator !== "-=") return null;
    const val = staticValue(this.#resolveValueAlias(unwrapExpression(node.right)));
    if (val === null || typeof val.value !== "number" || val.value === 0) return null;
    const delta = node.operator === "+=" ? val.value : -val.value;
    const kind: WriteKind = delta > 0 ? "increment" : "decrement";
    return { node, ref, kind, rhs: node.right, delta, orderPos, unconditional };
  }

  #readRefCurrent(node: Node, paramMap: ReadonlyMap<TsVariable, TsVariable> = EMPTY_PARAM_MAP): TsVariable | null {
    const expr = unwrapExpression(node);
    if (expr.type !== "MemberExpression" || staticPropertyName(expr, this.#source) !== "current") return null;
    const obj = unwrapExpression(expr.object);
    if (obj.type !== "Identifier") return null;
    const variable = findVariable(this.#source.getScope(obj), obj.name);
    if (variable === null) return null;
    const mapped = paramMap.get(variable);
    if (mapped !== undefined) return mapped;
    return isPersistentRef(this.#source, variable, this.#effectFn) ? variable : null;
  }

  #checkRef(
    refVar: TsVariable,
    cleanups: readonly CleanupInfo[],
    cleanupFns: ReadonlySet<FunctionNode>,
  ): ESTree.AssignmentExpression | ESTree.UpdateExpression | null {
    for (const cleanup of cleanups) {
      const guards = this.#collectGuardsForCleanup(cleanup, refVar);
      for (const guard of guards) {
        const write = this.#findSkippingWrite(guard, refVar, cleanup, cleanupFns);
        if (write === null) continue;
        const hasValidReset = cleanup.refWrites.some(
          (rw) => rw.ref === refVar && !this.#writeCausesSkip(guard, refVar, rw, cleanup),
        );
        if (!hasValidReset) return write.node;
      }
    }
    return null;
  }

  #collectGuardsForCleanup(cleanup: CleanupInfo, refVar: TsVariable): readonly GuardContext[] {
    const rawGuards: (Omit<GuardContext, "branchFacts"> & { readonly ownFacts?: BranchFacts })[] = [];
    const chain = ancestorChainToBody(cleanup.returnStmt, this.#effectBody);
    const equalities: (readonly [Node, Node])[] = [];
    const nonNullish: Node[] = [];
    const truthy: Node[] = [];

    for (let i = 0; i < chain.length; i += 1) {
      const current = chain[i];
      const next = chain[i + 1];
      if (current === undefined || next === undefined) continue;

      if (current.type === "BlockStatement") {
        this.#collectStatementListGuards(current.body, next, current, cleanup, refVar, { equalities, nonNullish, truthy }, rawGuards);
      } else if (current.type === "SwitchCase") {
        this.#collectStatementListGuards(current.consequent, next, current, cleanup, refVar, { equalities, nonNullish, truthy }, rawGuards);
      } else if (current.type === "IfStatement") {
        const skipWhenTestIs = current.consequent !== next;
        extractConditionFacts(current.test, !skipWhenTestIs, equalities, nonNullish, truthy);
        if (this.#exprReferencesRef(current.test, refVar)) {
          rawGuards.push({
            test: current.test,
            skipWhenTestIs,
            guardRange: current.test.range,
            scopeNode: this.#effectBody,
            isWorkBlock: false,
          });
        }
      }
    }
    const finalFacts = snapshotFacts(equalities, nonNullish, truthy);
    return rawGuards.map((guard) => ({
      test: guard.test,
      skipWhenTestIs: guard.skipWhenTestIs,
      guardRange: guard.guardRange,
      scopeNode: guard.scopeNode,
      isWorkBlock: guard.isWorkBlock,
      branchFacts: guard.ownFacts ?? finalFacts,
    }));
  }

  #collectStatementListGuards(
    statements: readonly ESTree.Statement[],
    targetStmt: Node,
    scopeNode: Node,
    cleanup: CleanupInfo,
    refVar: TsVariable,
    facts: {
      readonly equalities: (readonly [Node, Node])[];
      readonly nonNullish: Node[];
      readonly truthy: Node[];
    },
    guards: (Omit<GuardContext, "branchFacts"> & { readonly ownFacts?: BranchFacts })[],
  ): void {
    for (const stmt of statements) {
      if (stmt === targetStmt) break;
      if (stmt.type !== "IfStatement") continue;

      const consTerm = unconditionallyTerminates(stmt.consequent);
      const altTerm = stmt.alternate !== null && unconditionallyTerminates(stmt.alternate);

      if (consTerm && !altTerm) {
        extractConditionFacts(stmt.test, false, facts.equalities, facts.nonNullish, facts.truthy);
        if (this.#exprReferencesRef(stmt.test, refVar)) {
          guards.push({
            test: stmt.test,
            skipWhenTestIs: true,
            guardRange: stmt.range,
            scopeNode,
            isWorkBlock: false,
          });
        }
      } else if (altTerm && !consTerm) {
        extractConditionFacts(stmt.test, true, facts.equalities, facts.nonNullish, facts.truthy);
        if (this.#exprReferencesRef(stmt.test, refVar)) {
          guards.push({
            test: stmt.test,
            skipWhenTestIs: false,
            guardRange: stmt.range,
            scopeNode,
            isWorkBlock: false,
          });
        }
      } else if (!consTerm && this.#exprReferencesRef(stmt.test, refVar)) {
        this.#maybeAddWorkBlockGuard(stmt, cleanup, facts, guards);
      }
    }
  }

  #maybeAddWorkBlockGuard(
    stmt: ESTree.IfStatement,
    cleanup: CleanupInfo,
    baseFacts: {
      readonly equalities: readonly (readonly [Node, Node])[];
      readonly nonNullish: readonly Node[];
      readonly truthy: readonly Node[];
    },
    guards: (Omit<GuardContext, "branchFacts"> & { readonly ownFacts?: BranchFacts })[],
  ): void {
    if (
      this.#nodeReferencesAnyVar(stmt.consequent, cleanup.canceledVars) &&
      this.#branchSchedulesDeferredWork(stmt.consequent)
    ) {
      guards.push({
        test: stmt.test,
        skipWhenTestIs: false,
        guardRange: stmt.test.range,
        scopeNode: stmt.consequent,
        isWorkBlock: true,
        ownFacts: extendBranchFacts(baseFacts, stmt.test, true),
      });
    }
    if (
      stmt.alternate !== null &&
      this.#nodeReferencesAnyVar(stmt.alternate, cleanup.canceledVars) &&
      this.#branchSchedulesDeferredWork(stmt.alternate)
    ) {
      guards.push({
        test: stmt.test,
        skipWhenTestIs: true,
        guardRange: stmt.test.range,
        scopeNode: stmt.alternate,
        isWorkBlock: true,
        ownFacts: extendBranchFacts(baseFacts, stmt.test, false),
      });
    }
  }

  #branchSchedulesDeferredWork(branch: Node): boolean {
    let found = false;
    const visit = (node: Node): boolean => {
      if (isFunction(node)) return false;
      if (node.type === "AwaitExpression" || this.#isDeferredWorkNode(node)) {
        found = true;
        return true;
      }
      return forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(branch);
    return found;
  }

  #isDeferredWorkNode(node: Node): boolean {
    if (node.type === "NewExpression") {
      const callee = unwrapExpression(node.callee);
      return callee.type === "Identifier" && DEFERRED_NEW_CONSTRUCTORS.has(callee.name);
    }
    if (node.type !== "CallExpression") return false;
    const callee = unwrapChain(node.callee);
    if (callee.type === "Identifier") {
      if (TIMER_SCHEDULE_NAMES.has(callee.name) || callee.name === "fetch") return true;
      const fn = resolveLocalFn(this.#source, callee);
      return fn !== null && (fn.async || this.#containsAsyncKeywordOrThen(fn));
    }
    if (callee.type !== "MemberExpression") return false;
    const prop = staticPropertyName(callee, this.#source);
    if (prop === null) return false;
    if (DEFERRED_WORK_METHODS.has(prop)) return true;
    const obj = unwrapChain(callee.object);
    return TIMER_SCHEDULE_NAMES.has(prop) && obj.type === "Identifier" && GLOBAL_TIMER_HOSTS.has(obj.name);
  }

  #findSkippingWrite(
    guard: GuardContext,
    refVar: TsVariable,
    cleanup: CleanupInfo,
    cleanupFns: ReadonlySet<FunctionNode>,
  ): RefWrite | null {
    const allSyncWrites = this.#collectSyncWrites(guard.scopeNode, refVar, guard.isWorkBlock ? null : cleanup.returnStmt);
    const liveSyncWrites = dropSupersededWrites(allSyncWrites);
    const outerSuperseded = guard.isWorkBlock && this.#hasLaterOuterUnconditionalWrite(guard.scopeNode.range[1], refVar, cleanup.returnStmt);
    if (!outerSuperseded) {
      for (const write of liveSyncWrites) {
        if (!this.#writeOrderingValid(guard, refVar, write.orderPos)) continue;
        if (this.#writeCausesSkip(guard, refVar, write, cleanup)) return write;
      }
    }

    if (cleanup.asyncCancelVars.size === 0) return null;
    const deferredWrites = this.#collectDeferredWritesBeforeAsync(guard.scopeNode, refVar, cleanupFns, cleanup.asyncCancelVars);
    for (const write of deferredWrites) {
      if (write.orderPos < guard.guardRange[0]) continue;
      if (this.#writeCausesSkip(guard, refVar, write, cleanup)) return write;
    }
    return null;
  }

  #hasLaterOuterUnconditionalWrite(
    afterPos: number,
    refVar: TsVariable,
    targetReturn: ESTree.ReturnStatement,
  ): boolean {
    const outerWrites = this.#collectSyncWrites(this.#effectBody, refVar, targetReturn);
    return outerWrites.some((w) => w.unconditional && w.orderPos >= afterPos);
  }

  #collectSyncWrites(
    scopeNode: Node,
    refVar: TsVariable,
    targetReturn: ESTree.ReturnStatement | null,
  ): readonly RefWrite[] {
    const writes: RefWrite[] = [];
    const visit = (node: Node, unconditional: boolean, helperDepth: number, overridePos: number | null): void => {
      if (isFunction(node) || (targetReturn !== null && overridePos === null && node.range[0] >= targetReturn.range[0])) {
        return;
      }
      if (node.type === "IfStatement" && targetReturn !== null && overridePos === null) {
        const branchOnSpine = contains(node, targetReturn);
        for (const branch of reachableIfChildren(node, targetReturn)) {
          visit(branch, unconditional && branchOnSpine, helperDepth, null);
        }
        return;
      }
      if (node.type === "AssignmentExpression" || node.type === "UpdateExpression") {
        const write = this.#extractRefWrite(node, overridePos ?? node.range[0], unconditional);
        if (write !== null && write.ref === refVar) writes.push(write);
      } else if (node.type === "CallExpression" && helperDepth === 0) {
        const helper = resolveLocalFn(this.#source, node.callee);
        if (helper !== null && !helper.async && helper.body !== null) {
          visit(helper.body, unconditional, 1, node.range[0]);
        }
      }
      const nextUnconditional = unconditional && !isBranchingContainer(node, targetReturn);
      forEachAstChild(node, this.#source.visitorKeys, (child) => {
        visit(child, nextUnconditional, helperDepth, overridePos);
      });
    };
    visit(scopeNode, true, 0, null);
    return writes;
  }

  #collectDeferredWritesBeforeAsync(
    scopeNode: Node,
    refVar: TsVariable,
    cleanupFns: ReadonlySet<FunctionNode>,
    asyncCancelVars: ReadonlySet<TsVariable>,
  ): readonly RefWrite[] {
    const writes: RefWrite[] = [];
    const visit = (node: Node): void => {
      if (isFunction(node)) {
        if (!cleanupFns.has(node) && node.body !== null) {
          this.#collectWritesInAsyncCallback(node, refVar, asyncCancelVars, writes);
        }
        return;
      }
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(scopeNode);
    return writes;
  }

  #collectWritesInAsyncCallback(
    fn: FunctionNode,
    refVar: TsVariable,
    asyncCancelVars: ReadonlySet<TsVariable>,
    out: RefWrite[],
  ): void {
    if (fn.body === null) return;
    const visit = (node: Node): void => {
      if (node !== fn && isFunction(node)) {
        this.#collectWritesInAsyncCallback(node, refVar, asyncCancelVars, out);
        return;
      }
      if (node.type === "AssignmentExpression" || node.type === "UpdateExpression") {
        const write = this.#extractRefWrite(node, node.range[0], false);
        if (
          write !== null &&
          write.ref === refVar &&
          !this.#isResetInEnclosingFinally(node, refVar) &&
          this.#hasCanceledAsyncWorkAfter(fn, node.range[1], asyncCancelVars)
        ) {
          out.push(write);
        }
      }
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(fn.body);
  }

  #isResetInEnclosingFinally(writeNode: Node, refVar: TsVariable): boolean {
    let cur: Node | null = writeNode;
    while (cur !== null && !isFunction(cur)) {
      if (cur.type === "TryStatement" && cur.finalizer !== null && contains(cur.block, writeNode)) {
        if (this.#subtreeWritesRef(cur.finalizer, refVar)) return true;
      }
      cur = parentOf(cur);
    }
    return false;
  }

  #subtreeWritesRef(root: Node, refVar: TsVariable): boolean {
    let found = false;
    const visit = (node: Node): boolean => {
      if (isFunction(node)) return false;
      if (node.type === "AssignmentExpression" && node.operator === "=" && this.#readRefCurrent(node.left) === refVar) {
        found = true;
        return true;
      }
      return forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(root);
    return found;
  }

  #hasCanceledAsyncWorkAfter(
    fn: FunctionNode,
    afterPos: number,
    asyncCancelVars: ReadonlySet<TsVariable>,
  ): boolean {
    if (fn.body === null) return false;
    let found = false;
    const fnMentionsCancel = this.#nodeReferencesAnyVar(fn.body, asyncCancelVars);
    const visit = (node: Node): boolean => {
      if ((node !== fn && isFunction(node)) || node.range[1] <= afterPos) return false;
      if (
        (node.type === "AwaitExpression" && fnMentionsCancel) ||
        (node.type === "CallExpression" &&
          node.range[0] >= afterPos &&
          this.#isCanceledAsyncCall(node, fnMentionsCancel, asyncCancelVars))
      ) {
        found = true;
        return true;
      }
      return forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(fn.body);
    return found;
  }

  #isCanceledAsyncCall(
    call: ESTree.CallExpression,
    enclosingMentionsCancel: boolean,
    asyncCancelVars: ReadonlySet<TsVariable>,
  ): boolean {
    const callee = unwrapChain(call.callee);
    if (callee.type === "MemberExpression") {
      const prop = staticPropertyName(callee, this.#source);
      if (prop !== null && PROMISE_CHAIN_METHODS.has(prop)) {
        return enclosingMentionsCancel || this.#nodeReferencesAnyVar(call, asyncCancelVars);
      }
    }
    const target = resolveLocalFn(this.#source, callee);
    if (target === null || target.body === null) return false;
    const isAsync = target.async || this.#containsAsyncKeywordOrThen(target);
    return isAsync && (enclosingMentionsCancel || this.#nodeReferencesAnyVar(target.body, asyncCancelVars));
  }

  #containsAsyncKeywordOrThen(fn: FunctionNode): boolean {
    if (fn.body === null) return false;
    let found = false;
    const visit = (node: Node): boolean => {
      if (node !== fn && isFunction(node)) return false;
      if (node.type === "AwaitExpression") {
        found = true;
        return true;
      }
      if (node.type === "CallExpression") {
        const callee = unwrapChain(node.callee);
        if (callee.type === "MemberExpression") {
          const prop = staticPropertyName(callee, this.#source);
          if (prop !== null && PROMISE_CHAIN_METHODS.has(prop)) {
            found = true;
            return true;
          }
        }
      }
      return forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(fn.body);
    return found;
  }

  #writeOrderingValid(guard: GuardContext, refVar: TsVariable, writePos: number): boolean {
    if (writePos >= guard.guardRange[0]) return true;
    return this.#guardUsesPreWriteAlias(guard.test, refVar, writePos);
  }

  #guardUsesPreWriteAlias(expr: Node, refVar: TsVariable, writePos: number): boolean {
    let found = false;
    const visit = (node: Node): boolean => {
      if (node.type === "Identifier" && !isPropertyKey(node)) {
        const variable = findVariable(this.#source.getScope(node), node.name);
        const alias = variable === null ? undefined : this.#refAliases.get(variable);
        if (alias !== undefined && alias.ref === refVar && alias.readPos < writePos) {
          found = true;
          return true;
        }
      }
      return forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(expr);
    return found;
  }

  #exprReferencesRef(expr: Node, refVar: TsVariable): boolean {
    let found = false;
    const visit = (node: Node): boolean => {
      if (this.#isRefRead(node, refVar)) {
        found = true;
        return true;
      }
      return forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(expr);
    return found;
  }

  #isRefRead(node: Node, refVar: TsVariable): boolean {
    const expr = unwrapExpression(node);
    if (this.#readRefCurrent(expr) === refVar) return true;
    if (expr.type === "Identifier" && !isPropertyKey(expr)) {
      const variable = findVariable(this.#source.getScope(expr), expr.name);
      return variable !== null && this.#refAliases.get(variable)?.ref === refVar;
    }
    return false;
  }

  #writeCausesSkip(guard: GuardContext, refVar: TsVariable, write: RefWrite, cleanup: CleanupInfo): boolean {
    return this.#evalConditionSkip(guard.test, guard.skipWhenTestIs, refVar, write, guard, cleanup);
  }

  #evalConditionSkip(
    node: Node,
    skipWhenTrue: boolean,
    refVar: TsVariable,
    write: RefWrite,
    guard: GuardContext,
    cleanup: CleanupInfo,
  ): boolean {
    const expr = unwrapExpression(node);
    if (expr.type === "UnaryExpression" && expr.operator === "!") {
      return this.#evalConditionSkip(expr.argument, !skipWhenTrue, refVar, write, guard, cleanup);
    }
    if (
      expr.type === "CallExpression" &&
      expr.callee.type === "Identifier" &&
      expr.callee.name === "Boolean" &&
      expr.arguments[0] !== undefined
    ) {
      return this.#evalConditionSkip(expr.arguments[0], skipWhenTrue, refVar, write, guard, cleanup);
    }
    if (expr.type === "LogicalExpression" && (expr.operator === "||" || expr.operator === "&&")) {
      return this.#evalLogicalSkip(expr, skipWhenTrue, refVar, write, guard, cleanup);
    }
    if (this.#isRefRead(expr, refVar)) {
      return this.#truthinessMatchesSkip(write, skipWhenTrue, guard.branchFacts);
    }
    if (expr.type === "BinaryExpression" && expr.left.type !== "PrivateIdentifier") {
      return this.#evalBinarySkip(expr, skipWhenTrue, refVar, write, guard.branchFacts);
    }
    return false;
  }

  #evalLogicalSkip(
    expr: ESTree.LogicalExpression,
    skipWhenTrue: boolean,
    refVar: TsVariable,
    write: RefWrite,
    guard: GuardContext,
    cleanup: CleanupInfo,
  ): boolean {
    const requiresBoth = (skipWhenTrue && expr.operator === "&&") || (!skipWhenTrue && expr.operator === "||");
    if (requiresBoth && this.#siblingContradictsSkip(expr, skipWhenTrue, refVar, guard, cleanup)) {
      return false;
    }
    return (
      this.#evalConditionSkip(expr.left, skipWhenTrue, refVar, write, guard, cleanup) ||
      this.#evalConditionSkip(expr.right, skipWhenTrue, refVar, write, guard, cleanup)
    );
  }

  #siblingContradictsSkip(
    expr: ESTree.LogicalExpression,
    skipWhenTrue: boolean,
    refVar: TsVariable,
    guard: GuardContext,
    cleanup: CleanupInfo,
  ): boolean {
    const leftHasRef = this.#exprReferencesRef(expr.left, refVar);
    const rightHasRef = this.#exprReferencesRef(expr.right, refVar);
    if (leftHasRef === rightHasRef) return false;
    const sibling = leftHasRef ? expr.right : expr.left;
    if (this.#isKnownConditionValue(sibling, !skipWhenTrue, guard.branchFacts)) return true;
    return this.#siblingRefUnlatchedOnPath(sibling, skipWhenTrue, refVar, guard, cleanup);
  }

  #siblingRefUnlatchedOnPath(
    sibling: Node,
    skipWhenTrue: boolean,
    currentRef: TsVariable,
    guard: GuardContext,
    cleanup: CleanupInfo,
  ): boolean {
    const siblingRefs = this.#collectRefsReadInExpr(sibling);
    for (const otherRef of siblingRefs) {
      if (otherRef === currentRef) continue;
      const writes = this.#collectSyncWrites(guard.scopeNode, otherRef, guard.isWorkBlock ? null : cleanup.returnStmt);
      const live = dropSupersededWrites(writes);
      const lastUncond = live.findLast((w) => w.unconditional && w.orderPos >= guard.guardRange[0]);
      if (lastUncond !== undefined && this.#evalConditionSkip(sibling, !skipWhenTrue, otherRef, lastUncond, guard, cleanup)) {
        return true;
      }
    }
    return false;
  }

  #collectRefsReadInExpr(root: Node): readonly TsVariable[] {
    const refs = new Set<TsVariable>();
    const visit = (node: Node): void => {
      const refVar = this.#readRefCurrent(node);
      if (refVar !== null) refs.add(refVar);
      else if (node.type === "Identifier" && !isPropertyKey(node)) {
        const variable = findVariable(this.#source.getScope(node), node.name);
        const alias = variable === null ? undefined : this.#refAliases.get(variable);
        if (alias !== undefined) refs.add(alias.ref);
      }
      forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(root);
    return [...refs];
  }

  #isKnownConditionValue(node: Node, expected: boolean, facts: BranchFacts): boolean {
    const expr = unwrapExpression(node);
    if (expr.type === "UnaryExpression" && expr.operator === "!") {
      return this.#isKnownConditionValue(expr.argument, !expected, facts);
    }
    if (expr.type !== "BinaryExpression" || expr.left.type === "PrivateIdentifier") return false;
    const isEq = expr.operator === "===" || expr.operator === "==";
    const isNeq = expr.operator === "!==" || expr.operator === "!=";
    if (!isEq && !isNeq) return false;
    const expectEqual = isEq ? expected : !expected;
    return expectEqual
      ? this.#exprEquals(expr.left, expr.right, facts)
      : this.#exprDefinitelyNotEqual(expr.left, expr.right, facts);
  }

  #truthinessMatchesSkip(write: RefWrite, skipWhenTruthy: boolean, facts: BranchFacts): boolean {
    if (write.kind !== "assign") {
      return write.kind === "increment" ? skipWhenTruthy : false;
    }
    if (write.rhs === null) return false;
    const resolved = this.#resolveValueAlias(unwrapExpression(write.rhs));
    if (isNullish(resolved)) return !skipWhenTruthy;
    const evaluated = staticValue(resolved);
    if (evaluated !== null) return Boolean(evaluated.value) === skipWhenTruthy;
    if (
      facts.truthy.some((item) => this.#sameExpr(item, resolved)) ||
      resolved.type === "ObjectExpression" ||
      resolved.type === "ArrayExpression" ||
      resolved.type === "NewExpression"
    ) {
      return skipWhenTruthy;
    }
    return false;
  }

  #evalBinarySkip(
    expr: ESTree.BinaryExpression | ESTree.PrivateInExpression,
    skipWhenTrue: boolean,
    refVar: TsVariable,
    write: RefWrite,
    facts: BranchFacts,
  ): boolean {
    if (expr.left.type === "PrivateIdentifier") return false;
    const leftIsRef = this.#isRefRead(expr.left, refVar);
    const rightIsRef = this.#isRefRead(expr.right, refVar);
    if (!leftIsRef && !rightIsRef) return false;

    const other = leftIsRef ? expr.right : expr.left;
    const op = normalizeComparisonOp(expr.operator, !leftIsRef);
    if (op === null) return false;

    if (write.kind !== "assign") {
      return this.#evalDeltaBinarySkip(op, write, other, skipWhenTrue, refVar);
    }
    if (write.rhs === null) return false;

    if (op === "!==" || op === "!=") {
      return this.#evalEqualitySkip(write.rhs, other, !skipWhenTrue, facts);
    }
    if (op === "===" || op === "==") {
      return this.#evalEqualitySkip(write.rhs, other, skipWhenTrue, facts);
    }
    return this.#evalOrderSkip(op, write.rhs, other, skipWhenTrue);
  }

  #evalDeltaBinarySkip(
    op: ComparisonOp,
    write: RefWrite,
    other: Node,
    skipWhenTrue: boolean,
    refVar: TsVariable,
  ): boolean {
    if (op === "===" || op === "==" || op === "!==" || op === "!=") return false;
    const otherVal = staticValue(this.#resolveValueAlias(unwrapExpression(other)));
    if (otherVal === null || typeof otherVal.value !== "number") return false;
    const initNum = refInitialNumber(refVar);
    if (initNum !== null) {
      return compareNumbers(op, initNum + write.delta, otherVal.value) === skipWhenTrue;
    }
    if (write.delta > 0 && skipWhenTrue) {
      return (op === ">" && otherVal.value === 0) || (op === ">=" && otherVal.value === 1);
    }
    return false;
  }

  #evalEqualitySkip(rhs: Node, other: Node, skipWhenEqual: boolean, facts: BranchFacts): boolean {
    if (skipWhenEqual) {
      return this.#exprEquals(rhs, other, facts);
    }
    return this.#exprDefinitelyNotEqual(rhs, other, facts);
  }

  #evalOrderSkip(op: OrderOp, rhs: Node, other: Node, skipWhenTrue: boolean): boolean {
    if (this.#sameExpr(rhs, other)) {
      const equalSatisfies = op === ">=" || op === "<=";
      return equalSatisfies === skipWhenTrue;
    }
    const lhsVal = staticValue(this.#resolveValueAlias(unwrapExpression(rhs)));
    const rhsVal = staticValue(this.#resolveValueAlias(unwrapExpression(other)));
    if (lhsVal === null || rhsVal === null || typeof lhsVal.value !== "number" || typeof rhsVal.value !== "number") {
      return false;
    }
    const holds = compareNumbers(op, lhsVal.value, rhsVal.value);
    return holds === skipWhenTrue;
  }

  #exprEquals(left: Node, right: Node, facts: BranchFacts): boolean {
    if (this.#sameExpr(left, right)) return true;
    return facts.equalities.some(
      ([a, b]) =>
        (this.#sameExpr(left, a) && this.#sameExpr(right, b)) ||
        (this.#sameExpr(left, b) && this.#sameExpr(right, a)),
    );
  }

  #exprDefinitelyNotEqual(left: Node, right: Node, facts: BranchFacts): boolean {
    if (this.#sameExpr(left, right)) return false;
    if (
      (isNullish(left) && this.#isKnownNonNullish(right, facts)) ||
      (isNullish(right) && this.#isKnownNonNullish(left, facts))
    ) {
      return true;
    }
    const lv = staticValue(this.#resolveValueAlias(unwrapExpression(left)));
    const rv = staticValue(this.#resolveValueAlias(unwrapExpression(right)));
    return lv !== null && rv !== null && lv.value !== rv.value;
  }

  #isKnownNonNullish(expr: Node, facts: BranchFacts): boolean {
    const node = this.#resolveValueAlias(unwrapExpression(expr));
    const val = staticValue(node);
    if (val !== null) return val.value != null;
    if (
      isAlwaysNonNullishExpr(this.#source, node) ||
      facts.nonNullish.some((item) => this.#sameExpr(item, node)) ||
      facts.truthy.some((item) => this.#sameExpr(item, node))
    ) {
      return true;
    }
    if (node.type === "Identifier") {
      const variable = findVariable(this.#source.getScope(node), node.name);
      if (variable !== null) {
        const resolved = resolveIdentifierTypeNode(this.#source, variable);
        if (resolved !== null && !resolved.optional && isNonNullableTsType(resolved.typeNode)) return true;
      }
    }
    return false;
  }

  #sameExpr(a: Node, b: Node): boolean {
    const left = this.#resolveValueAlias(unwrapExpression(a));
    const right = this.#resolveValueAlias(unwrapExpression(b));
    if (sameTokens(left, right, this.#source)) return true;
    const lv = staticValue(left);
    const rv = staticValue(right);
    return lv !== null && rv !== null && Object.is(lv.value, rv.value);
  }

  #resolveValueAlias(node: Node): Node {
    let cur = node;
    for (let hop = 0; hop < MAX_HOPS && cur.type === "Identifier"; hop += 1) {
      const variable = findVariable(this.#source.getScope(cur), cur.name);
      const next = variable === null ? undefined : this.#valueAliases.get(variable);
      if (next === undefined) break;
      cur = unwrapExpression(next);
    }
    return cur;
  }

  #nodeReferencesAnyVar(root: Node, vars: ReadonlySet<TsVariable>): boolean {
    if (vars.size === 0) return false;
    let found = false;
    const visit = (node: Node): boolean => {
      if (node.type === "Identifier" && !isPropertyKey(node)) {
        const variable = findVariable(this.#source.getScope(node), node.name);
        if (variable !== null && vars.has(variable)) {
          found = true;
          return true;
        }
      }
      return forEachAstChild(node, this.#source.visitorKeys, visit);
    };
    visit(root);
    return found;
  }
}

function isEffectHookCall(source: SourceCode, call: ESTree.CallExpression): boolean {
  if (call.optional) return false;
  return isReactHookRef(source, call.callee, "useEffect") || isReactHookRef(source, call.callee, "useLayoutEffect");
}

function isReactHookRef(source: SourceCode, callee: Node, hookName: string): boolean {
  if (reactHook(source, callee, hookName)) return true;
  const target = unwrapExpression(callee);
  if (target.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(target), target.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator") return false;
  const decl = def.node;
  if (decl.id.type !== "ObjectPattern" || decl.init === null) return false;
  const init = unwrapExpression(decl.init);
  if (init.type !== "Identifier") return false;
  const binding = importBinding(source, init);
  if (binding === null || binding.source !== "react" || (binding.imported !== "default" && binding.imported !== "*")) {
    return false;
  }
  return decl.id.properties.some(
    (prop) =>
      prop.type === "Property" &&
      bindingKey(prop, source) === hookName &&
      prop.value.type === "Identifier" &&
      prop.value.name === target.name,
  );
}

function isPersistentRef(
  source: SourceCode,
  variable: TsVariable,
  effectFn: FunctionNode,
  seen: Set<TsVariable> = new Set(),
): boolean {
  if (seen.has(variable) || seen.size >= MAX_HOPS) return false;
  seen.add(variable);
  const def = variable.defs.length === 1 ? variable.defs[0] : undefined;
  if (def === undefined || contains(effectFn, def.node)) return false;

  if (def.type === "Parameter") {
    const resolved = resolveIdentifierTypeNode(source, variable);
    return resolved !== null && containsRefTypeName(resolved.typeNode);
  }
  if (def.type !== "Variable" || def.node.type !== "VariableDeclarator" || def.node.init === null) {
    return false;
  }
  const init = unwrapExpression(def.node.init);
  if (init.type === "CallExpression" && !init.optional) {
    return isReactHookRef(source, init.callee, "useRef");
  }
  if (init.type === "Identifier") {
    const targetVar = findVariable(source.getScope(init), init.name);
    return targetVar !== null && isPersistentRef(source, targetVar, effectFn, seen);
  }
  return false;
}

function refInitialNumber(refVar: TsVariable): number | null {
  const def = refVar.defs.length === 1 ? refVar.defs[0] : undefined;
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator" || def.node.init === null) return null;
  const init = unwrapExpression(def.node.init);
  if (init.type !== "CallExpression" || init.arguments[0] === undefined) return null;
  const val = staticValue(init.arguments[0]);
  return val !== null && typeof val.value === "number" ? val.value : null;
}

function resolveIdentifierTypeNode(source: SourceCode, variable: TsVariable): ResolvedTypeInfo | null {
  const id = variable.identifiers[0];
  if (id === undefined) return null;
  const directAnn = readTypeAnnotation(id);
  if (directAnn !== null) {
    const optional = Boolean((id as unknown as { readonly optional?: boolean }).optional);
    return { typeNode: directAnn, optional };
  }
  return resolveDestructuredPropType(source, id);
}

function resolveDestructuredPropType(source: SourceCode, id: Identifier): ResolvedTypeInfo | null {
  let cur: Node = id;
  let parent = parentOf(cur);
  if (parent?.type === "AssignmentPattern" && parent.left === cur) {
    cur = parent;
    parent = parentOf(cur);
  }
  if (parent?.type !== "Property" || parent.value !== cur) return null;
  const propKey = bindingKey(parent, source);
  const pattern = parentOf(parent);
  if (propKey === null || pattern?.type !== "ObjectPattern") return null;
  const patternAnn = readTypeAnnotation(pattern);
  if (patternAnn === null) return null;
  return lookupMemberTypeInTypeNode(source, patternAnn, propKey, new Set());
}

function lookupMemberTypeInTypeNode(
  source: SourceCode,
  typeNode: Node,
  propKey: string,
  seen: Set<string>,
): ResolvedTypeInfo | null {
  if (typeNode.type === "TSParenthesizedType") {
    return lookupMemberTypeInTypeNode(source, typeNode.typeAnnotation, propKey, seen);
  }
  if (typeNode.type === "TSTypeLiteral") {
    return findPropertySignatureType(source, typeNode.members, propKey);
  }
  if (typeNode.type === "TSIntersectionType") {
    for (const part of typeNode.types) {
      const hit = lookupMemberTypeInTypeNode(source, part, propKey, seen);
      if (hit !== null) return hit;
    }
    return null;
  }
  if (typeNode.type === "TSTypeReference") {
    return lookupMemberInTypeRef(source, typeNode, propKey, seen);
  }
  return null;
}

function lookupMemberInTypeRef(
  source: SourceCode,
  typeRef: ESTree.TSTypeReference,
  propKey: string,
  seen: Set<string>,
): ResolvedTypeInfo | null {
  if (typeRef.typeName.type !== "Identifier") return null;
  const name = typeRef.typeName.name;
  if (name === "Readonly" && typeRef.typeArguments?.params[0] !== undefined) {
    return lookupMemberTypeInTypeNode(source, typeRef.typeArguments.params[0], propKey, seen);
  }
  if (seen.has(name)) return null;
  seen.add(name);
  return lookupDeclaredTypeMember(source, name, propKey, seen);
}

function lookupDeclaredTypeMember(
  source: SourceCode,
  typeName: string,
  propKey: string,
  seen: Set<string>,
): ResolvedTypeInfo | null {
  for (const stmt of source.ast.body) {
    const decl = stmt.type === "ExportNamedDeclaration" ? stmt.declaration : stmt;
    if (decl === null) continue;
    if (decl.type === "TSInterfaceDeclaration" && decl.id.name === typeName) {
      return findPropertySignatureType(source, decl.body.body, propKey);
    }
    if (decl.type === "TSTypeAliasDeclaration" && decl.id.name === typeName) {
      return lookupMemberTypeInTypeNode(source, decl.typeAnnotation, propKey, seen);
    }
  }
  return null;
}

function findPropertySignatureType(
  source: SourceCode,
  members: readonly Node[],
  propKey: string,
): ResolvedTypeInfo | null {
  for (const member of members) {
    if (member.type !== "TSPropertySignature") continue;
    const key = memberKeyName(member, source);
    if (key !== propKey) continue;
    const ann = readTypeAnnotation(member);
    return ann === null ? null : { typeNode: ann, optional: Boolean(member.optional) };
  }
  return null;
}

function memberKeyName(sig: ESTree.TSPropertySignature, source: SourceCode): string | null {
  if (!sig.computed) {
    if (sig.key.type === "Identifier") return sig.key.name;
    if (sig.key.type === "Literal") return String(sig.key.value);
    return null;
  }
  return scopedStaticString(sig.key, source);
}

function readTypeAnnotation(node: Node): Node | null {
  const ann = (node as unknown as { readonly typeAnnotation?: { readonly typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation;
  return ann ?? null;
}

function containsRefTypeName(node: Node): boolean {
  if (node.type === "TSParenthesizedType") return containsRefTypeName(node.typeAnnotation);
  if (node.type !== "TSTypeReference") return false;
  const name = node.typeName;
  return (
    (name.type === "Identifier" && REF_TYPE_NAMES.has(name.name)) ||
    (name.type === "TSQualifiedName" && name.right.type === "Identifier" && REF_TYPE_NAMES.has(name.right.name))
  );
}

function isNonNullableTsType(node: Node): boolean {
  switch (node.type) {
    case "TSStringKeyword":
    case "TSNumberKeyword":
    case "TSBooleanKeyword":
    case "TSBigIntKeyword":
    case "TSSymbolKeyword":
    case "TSObjectKeyword":
    case "TSTypeLiteral":
    case "TSArrayType":
    case "TSTupleType":
    case "TSFunctionType":
      return true;
    case "TSLiteralType":
      return !(node.literal.type === "Literal" && node.literal.value === null);
    case "TSParenthesizedType":
      return isNonNullableTsType(node.typeAnnotation);
    case "TSUnionType":
      return node.types.length > 0 && node.types.every(isNonNullableTsType);
    default:
      return false;
  }
}

function isAlwaysNonNullishExpr(source: SourceCode, node: Node): boolean {
  if (
    node.type === "TemplateLiteral" ||
    node.type === "ObjectExpression" ||
    node.type === "ArrayExpression" ||
    node.type === "NewExpression"
  ) {
    return true;
  }
  if (node.type !== "CallExpression" || node.optional) return false;
  const callee = unwrapExpression(node.callee);
  if (callee.type === "Identifier" && NON_NULLISH_CALL_NAMES.has(callee.name)) return true;
  if (callee.type === "MemberExpression" && staticPropertyName(callee, source) === "now") {
    const obj = unwrapExpression(callee.object);
    return obj.type === "Identifier" && NOW_HOSTS.has(obj.name);
  }
  return false;
}

function collectCleanupFunctions(source: SourceCode, expr: Node): readonly FunctionNode[] {
  const node = unwrapExpression(expr);
  if (node.type === "ConditionalExpression") {
    return [...collectCleanupFunctions(source, node.consequent), ...collectCleanupFunctions(source, node.alternate)];
  }
  if (node.type === "LogicalExpression") {
    return [...collectCleanupFunctions(source, node.left), ...collectCleanupFunctions(source, node.right)];
  }
  const fn = resolveLocalFn(source, node);
  return fn === null ? [] : [fn];
}

function resolveLocalFn(source: SourceCode, expr: Node): FunctionNode | null {
  let current = unwrapExpression(expr);
  const seen = new Set<Node>();
  for (let hop = 0; hop < MAX_HOPS; hop += 1) {
    if (isFunction(current)) return current;
    if (seen.has(current)) return null;
    seen.add(current);
    const unwrappedCallback = unwrapCallbackHook(source, current);
    if (unwrappedCallback !== null) {
      current = unwrappedCallback;
      continue;
    }
    if (current.type !== "Identifier") return null;
    const resolved = localValue(source, current);
    if (resolved === null) return null;
    current = unwrapExpression(resolved);
  }
  return null;
}

function unwrapCallbackHook(source: SourceCode, node: Node): Node | null {
  if (node.type !== "CallExpression" || node.optional) return null;
  const first = node.arguments[0];
  if (first === undefined || first.type === "SpreadElement") return null;
  for (const hook of CALLBACK_WRAPPER_HOOKS) {
    if (isReactHookRef(source, node.callee, hook)) return unwrapExpression(first);
  }
  return null;
}

function dropSupersededWrites(writes: readonly RefWrite[]): readonly RefWrite[] {
  let lastUncondPos = -1;
  for (const w of writes) {
    if (w.unconditional && w.orderPos > lastUncondPos) lastUncondPos = w.orderPos;
  }
  return lastUncondPos < 0 ? writes : writes.filter((w) => w.orderPos >= lastUncondPos);
}

function isBranchingContainer(node: Node, targetReturn: ESTree.ReturnStatement | null): boolean {
  if (node.type === "IfStatement" || node.type === "SwitchCase") {
    return targetReturn === null || !contains(node, targetReturn);
  }
  return (
    node.type === "ConditionalExpression" ||
    node.type === "LogicalExpression" ||
    node.type === "ForStatement" ||
    node.type === "ForInStatement" ||
    node.type === "ForOfStatement" ||
    node.type === "WhileStatement" ||
    node.type === "DoWhileStatement" ||
    node.type === "CatchClause"
  );
}

function ancestorChainToBody(leaf: Node, root: ESTree.BlockStatement): readonly Node[] {
  const chain: Node[] = [];
  for (let cur: Node | null = leaf; cur !== null; cur = parentOf(cur)) {
    chain.push(cur);
    if (cur === root) break;
  }
  return chain.reverse();
}

function reachableIfChildren(stmt: ESTree.IfStatement, targetReturn: ESTree.ReturnStatement): readonly Node[] {
  if (contains(stmt, targetReturn)) {
    const branches: Node[] = [stmt.test];
    if (contains(stmt.consequent, targetReturn)) branches.push(stmt.consequent);
    else if (stmt.alternate !== null && contains(stmt.alternate, targetReturn)) branches.push(stmt.alternate);
    return branches;
  }
  const branches: Node[] = [];
  if (!unconditionallyTerminates(stmt.consequent)) branches.push(stmt.consequent);
  if (stmt.alternate !== null && !unconditionallyTerminates(stmt.alternate)) branches.push(stmt.alternate);
  return branches;
}

function extendBranchFacts(
  base: {
    readonly equalities: readonly (readonly [Node, Node])[];
    readonly nonNullish: readonly Node[];
    readonly truthy: readonly Node[];
  },
  test: Node,
  holds: boolean,
): BranchFacts {
  const equalities = [...base.equalities];
  const nonNullish = [...base.nonNullish];
  const truthy = [...base.truthy];
  extractConditionFacts(test, holds, equalities, nonNullish, truthy);
  return { equalities, nonNullish, truthy };
}

function extractConditionFacts(
  node: Node,
  holds: boolean,
  equalities: (readonly [Node, Node])[],
  nonNullish: Node[],
  truthy: Node[],
): void {
  const expr = unwrapExpression(node);
  if (expr.type === "UnaryExpression" && expr.operator === "!") {
    extractConditionFacts(expr.argument, !holds, equalities, nonNullish, truthy);
    return;
  }
  if (expr.type === "LogicalExpression") {
    if ((holds && expr.operator === "&&") || (!holds && expr.operator === "||")) {
      extractConditionFacts(expr.left, holds, equalities, nonNullish, truthy);
      extractConditionFacts(expr.right, holds, equalities, nonNullish, truthy);
    }
    return;
  }
  if (expr.type === "BinaryExpression" && expr.left.type !== "PrivateIdentifier") {
    extractBinaryConditionFacts(expr, holds, equalities, nonNullish);
    return;
  }
  if (holds) {
    truthy.push(expr);
    nonNullish.push(expr);
  }
}

function extractBinaryConditionFacts(
  expr: ESTree.BinaryExpression | ESTree.PrivateInExpression,
  holds: boolean,
  equalities: (readonly [Node, Node])[],
  nonNullish: Node[],
): void {
  if (expr.left.type === "PrivateIdentifier") return;
  const isEq = expr.operator === "===" || expr.operator === "==";
  const isNeq = expr.operator === "!==" || expr.operator === "!=";
  if ((holds && isEq) || (!holds && isNeq)) {
    equalities.push([expr.left, expr.right]);
    return;
  }
  if ((holds && isNeq) || (!holds && isEq)) {
    if (isNullish(expr.left)) nonNullish.push(expr.right);
    if (isNullish(expr.right)) nonNullish.push(expr.left);
  }
}

function snapshotFacts(
  equalities: readonly (readonly [Node, Node])[],
  nonNullish: readonly Node[],
  truthy: readonly Node[],
): BranchFacts {
  return {
    equalities: [...equalities],
    nonNullish: [...nonNullish],
    truthy: [...truthy],
  };
}

function addArgVariables(source: SourceCode, args: readonly Node[], out: Set<TsVariable>): void {
  for (const arg of args) {
    if (arg.type !== "SpreadElement") addRootVariable(source, arg, out);
  }
}

function addRootVariable(source: SourceCode, expr: Node, out: Set<TsVariable>): void {
  let cur = unwrapChain(expr);
  while (cur.type === "MemberExpression") cur = unwrapChain(cur.object);
  if (cur.type === "Identifier") {
    const variable = findVariable(source.getScope(cur), cur.name);
    if (variable !== null) out.add(variable);
  }
}

function isPropertyKey(id: Identifier): boolean {
  const parent = parentOf(id);
  if (parent === null) return false;
  return (
    (parent.type === "MemberExpression" && !parent.computed && parent.property === id) ||
    (parent.type === "Property" && !parent.computed && parent.key === id)
  );
}

function isAssignmentTarget(node: Node): boolean {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  return (
    (parent?.type === "AssignmentExpression" && parent.left === outer) ||
    (parent?.type === "UpdateExpression" && parent.argument === outer)
  );
}

function isSingleInitBinding(variable: TsVariable): boolean {
  return variable.references.every((ref) => !ref.isWrite() || ref.init === true);
}

function bindingKey(prop: Node & { readonly key: Node; readonly computed: boolean }, source: SourceCode): string | null {
  const direct = getPropertyName(prop);
  if (direct !== null || !prop.computed) return direct;
  return scopedStaticString(prop.key, source);
}

function normalizeComparisonOp(op: ESTree.BinaryOperator, flip: boolean): ComparisonOp | null {
  switch (op) {
    case "===":
    case "==":
    case "!==":
    case "!=":
      return op;
    case "<":
      return flip ? ">" : "<";
    case "<=":
      return flip ? ">=" : "<=";
    case ">":
      return flip ? "<" : ">";
    case ">=":
      return flip ? "<=" : ">=";
    default:
      return null;
  }
}

function compareNumbers(op: OrderOp, left: number, right: number): boolean {
  switch (op) {
    case "<":
      return left < right;
    case "<=":
      return left <= right;
    case ">":
      return left > right;
    case ">=":
      return left >= right;
  }
}
