/** @fileoverview no-raw-content-type-comparison — normalize and strip parameters from `Content-Type` headers before comparing media types. */

import { defineRule, type ESTree, type Identifier, type Node, type ObjectPropertyNode, type SourceCode, type TsVariable } from "../types.js";
import { isNullish, parentOf, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { behindConstants, stableConstInitializer, stableFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, isUnshadowedGlobal, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";
import { contains } from "./_settling-helper.js";

const NAME = "no-raw-content-type-comparison";
const DESCRIPTION = "Normalize and strip parameters from `Content-Type` headers before comparing media types.";
const MAX_HELPER_DEPTH = 4;
const MAX_EXPR_DEPTH = 128;
const MAX_STATIC_DEPTH = 16;
const ASCII_LETTER = /[a-zA-Z]/u;
const MEDIA_CONST_NAME = /^[A-Z][A-Z0-9_]+$/u;
const REQUEST_NAME = /^(?:req|request)$/iu;
const BOUNDARY_NAME = /boundary/iu;
const BOUNDARY_PARAM = /boundary\s*=/iu;
const REGEX_ESCAPE = /\\(?:[dDsSwWbBnrtfv0]|x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|[pP]\{[^}]+\}|c[A-Za-z])|\(\?<[^>=!][^>]*>/gu;
const CHAR_CLASS_OR_ESCAPE = /\[(?:\\.|[^\]])*\]|\\./gu;
const STRIP_SEMI_RE = /;(?:\\s\*|\[ \\t\]\*)?(?:\.\*|\.\+|\[\\s\\S\][*+]|\[\^\][*+])/u;
const OWS_BEFORE_SEMI_RE = /(?:\\s|\[[^\]]*[ \t][^\]]*\])[*+];/u;
const CAPTURE_NO_SEMI_RE = /\(\[\^[^\]]*;/u;
const EXCLUDES_SEMI_RE = /\[\^[^\]]*;|\[(?:a-z|\\w)[^\]]*\]\+\s*\\?\/\s*\[(?:a-z|\\w)/iu;
const STRIPS_SPACE_RE = /\\s|\[(?:a-z|\\w)[^\]]*\]\+\s*\\?\//iu;
const LITERAL_SEMI_AFTER_TOKEN = /[a-z0-9.+-];/iu;
const ANCHORED_WILDCARD_END = /(?:\.[*+]|\[\\s\\S\][*+]|\[\^\][*+])\$$/u;
const INLINE_MODIFIER_RE = /^\(\?(?<enable>[a-z]*)(?:-(?<disable>[a-z]*))?:/u;
const NAMED_GROUP_RE = /^\(\?<[^>=!][^>]*>/u;
const NON_HEADER_TYPES: ReadonlySet<string> = new Set(["Map", "ReadonlyMap", "Set", "ReadonlySet", "URLSearchParams", "FormData"]);
const MAP_TYPES: ReadonlySet<string> = new Set(["Map", "ReadonlyMap", "WeakMap"]);
const COLLECTION_TYPES: ReadonlySet<string> = new Set(["Array", "ReadonlyArray", "Set", "ReadonlySet"]);
const CASE_FOLD_METHODS: ReadonlySet<string> = new Set(["toLowerCase", "toLocaleLowerCase", "toUpperCase", "toLocaleUpperCase"]);
const TRIM_METHODS: ReadonlySet<string> = new Set(["trim", "trimStart", "trimEnd", "trimLeft", "trimRight"]);
const SLICE_METHODS: ReadonlySet<string> = new Set(["slice", "substring", "substr"]);
const MATCH_METHODS: ReadonlySet<string> = new Set(["includes", "startsWith", "endsWith", "indexOf", "lastIndexOf"]);
const RAW_STATE: CtState = { lowercased: false, stripped: false, trimmed: false, wsStripped: false };

interface CtState {
  readonly lowercased: boolean;
  readonly stripped: boolean;
  readonly trimmed: boolean;
  readonly wsStripped: boolean;
}

interface RegexInfo { readonly pattern: string; readonly flags: string }
type MessageId = "caseSensitive" | "rawComparison";
type CacheKey = Node | TsVariable;
type DelimKind = "semi" | "slash" | null;

interface ParamAcc {
  combined: CtState | null;
  sawNonCt: boolean;
  sawNormalized: boolean;
}

interface RuleEnv {
  readonly source: SourceCode;
  readonly ctCache: Map<CacheKey, CtState | null>;
  readonly fnCtCache: Map<CacheKey, CtState | null>;
  readonly bagCache: Map<CacheKey, boolean>;
  readonly semiCache: Map<CacheKey, boolean>;
  readonly delimIndexCache: Map<CacheKey, DelimKind>;
  readonly paramStates: Map<TsVariable, CtState>;
  readonly activeFns: Set<Node>;
  helperDepth: number;
  exprDepth: number;
  ignoreParams: boolean;
}

function collectParamStates(calls: readonly ESTree.CallExpression[], env: RuleEnv): void {
  const sites = calls.flatMap((call) => {
    const fn = stableFunction(env.source, call.callee);
    return fn === null ? [] : [{ call, fn }];
  });
  for (let pass = 0; pass < MAX_HELPER_DEPTH; pass++) {
    const accs = new Map<TsVariable, ParamAcc>();
    for (const { call, fn } of sites) recordCallArgs(call, fn, env, accs);
    let changed = false;
    for (const [variable, acc] of accs) {
      if (acc.sawNonCt || acc.sawNormalized || acc.combined === null) continue;
      const prev = env.paramStates.get(variable) ?? null;
      if (!sameState(prev, acc.combined)) {
        env.paramStates.set(variable, acc.combined);
        changed = true;
      }
    }
    if (!changed) break;
    env.ctCache.clear();
  }
}

function recordCallArgs(call: ESTree.CallExpression, fn: ESTree.Function | ESTree.ArrowFunctionExpression, env: RuleEnv, accs: Map<TsVariable, ParamAcc>): void {
  for (let i = 0; i < fn.params.length; i++) recordOneParam(fn.params[i], call.arguments[i], env, accs);
}

function recordOneParam(param: Node | undefined, arg: Node | undefined, env: RuleEnv, accs: Map<TsVariable, ParamAcc>): void {
  const paramId = param?.type === "Identifier" ? param : param?.type === "AssignmentPattern" && param.left.type === "Identifier" ? param.left : null;
  if (paramId === null) return;
  const variable = findVariable(env.source.getScope(paramId), paramId.name);
  if (variable === null || !stableValueBinding(variable)) return;
  const state = arg !== undefined && arg.type !== "SpreadElement" ? getCtState(arg, env) : null;
  let acc = accs.get(variable);
  if (acc === undefined) {
    acc = { combined: null, sawNonCt: false, sawNormalized: false };
    accs.set(variable, acc);
  }
  if (state === null) acc.sawNonCt = true;
  else if (isExactNormalized(state)) acc.sawNormalized = true;
  else acc.combined = combineStates(acc.combined, state);
}

function sameState(a: CtState | null, b: CtState): boolean {
  return a !== null && a.lowercased === b.lowercased && a.stripped === b.stripped && a.trimmed === b.trimmed && a.wsStripped === b.wsStripped;
}

function diagnoseCall(call: ESTree.CallExpression, env: RuleEnv): MessageId | null {
  const callee = unwrapChain(call.callee);
  const arg = call.arguments[0];
  if (callee.type !== "MemberExpression" || arg === undefined || arg.type === "SpreadElement") return null;
  const method = staticPropertyName(callee, env.source);
  if (method === null) return null;
  if (method === "is" && isGlobalObject(callee.object, env.source)) return diagnosePair(arg, call.arguments[1], env);
  if (MATCH_METHODS.has(method)) return diagnoseStringMethod(method, callee.object, arg, env);
  if (method === "has") return isMapReceiver(callee.object, env.source) ? null : diagnoseMembership(arg, env);
  if (method === "test" || method === "exec") return diagnoseRegexAgainst(callee.object, arg, env);
  if (method === "match" || method === "search") return diagnoseStringRegex(callee.object, arg, env);
  if (method === "localeCompare") return diagnoseLocaleCompare(callee.object, arg, env);
  return null;
}

function isGlobalObject(node: Node, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  return expr.type === "Identifier" && expr.name === "Object" && isUnshadowedGlobal(source, expr);
}

function isMapReceiver(node: Node, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (isCtorOf(expr, MAP_TYPES)) return true;
  if (expr.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(expr), expr.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def !== undefined && hasTypeIn(def.name, MAP_TYPES)) return true;
  const init = stableConstInitializer(source, expr)?.value;
  return init !== undefined && isCtorOf(behindConstants(init, source), MAP_TYPES);
}

function diagnosePair(leftNode: Node, rightNode: Node | undefined, env: RuleEnv): MessageId | null {
  if (rightNode === undefined || rightNode.type === "SpreadElement") return null;
  const left = getCtState(leftNode, env);
  const right = getCtState(rightNode, env);
  if ((left === null) === (right === null)) return null;
  const state = left ?? right;
  const other = left !== null ? rightNode : leftNode;
  return state !== null && !isExactNormalized(state) && isMediaTypeTarget(other, env.source) ? stateMessage(state) : null;
}

function diagnoseStringMethod(method: string, receiver: Node, arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(receiver, env);
  if (state !== null && !isBoundaryCheck(arg, env.source)) {
    const text = staticText(arg, env.source);
    if (method === "startsWith" && text !== null && text.endsWith(";") && ASCII_LETTER.test(text)) {
      if (!state.wsStripped) return "rawComparison";
      if (!state.lowercased) return "caseSensitive";
      return null;
    }
    if (!state.lowercased && isComparableTarget(arg, env.source)) return "caseSensitive";
  }
  if ((method === "includes" || method === "indexOf" || method === "lastIndexOf") && isCollectionReceiver(receiver, env.source)) {
    return diagnoseMembership(arg, env);
  }
  return null;
}

function diagnoseMembership(arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(arg, env);
  return state !== null && !isExactNormalized(state) ? stateMessage(state) : null;
}

function diagnoseRegexAgainst(regexNode: Node, arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(arg, env);
  return state === null ? null : diagnoseRegexState(state, regexNode, env.source);
}

function diagnoseStringRegex(receiver: Node, arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(receiver, env);
  if (state === null || isBoundaryCheck(arg, env.source)) return null;
  const reMsg = diagnoseRegexState(state, arg, env.source);
  if (reMsg !== null) return reMsg;
  if (state.lowercased) return null;
  const text = regexInfo(arg, env.source) === null ? staticText(arg, env.source) : null;
  return text !== null && ASCII_LETTER.test(text) ? "caseSensitive" : null;
}

function diagnoseRegexState(state: CtState, regexNode: Node, source: SourceCode): MessageId | null {
  if (isBoundaryCheck(regexNode, source)) return null;
  const info = regexInfo(regexNode, source);
  if (info === null) return null;
  if (!state.lowercased && isCaseSensitiveRegex(info)) return "caseSensitive";
  const stripped = info.pattern.replace(CHAR_CLASS_OR_ESCAPE, "");
  const hasBareSemi = !state.wsStripped && LITERAL_SEMI_AFTER_TOKEN.test(stripped);
  const anchoredStrict = !(state.stripped && state.trimmed) && info.pattern.includes("/") && info.pattern.endsWith("$") &&
    !info.pattern.includes(";") && !ANCHORED_WILDCARD_END.test(info.pattern);
  return hasBareSemi || anchoredStrict ? "rawComparison" : null;
}

function diagnoseLocaleCompare(receiver: Node, arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(receiver, env);
  return state !== null && !isExactNormalized(state) && isMediaTypeTarget(arg, env.source) ? stateMessage(state) : null;
}

function isExactNormalized(state: CtState): boolean {
  return state.lowercased && state.stripped && state.trimmed;
}

function stateMessage(state: CtState): MessageId {
  return state.stripped && state.trimmed ? "caseSensitive" : "rawComparison";
}

function isBoundaryCheck(node: Node, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (
    (expr.type === "Identifier" && BOUNDARY_NAME.test(expr.name)) ||
    (expr.type === "MemberExpression" && BOUNDARY_NAME.test(staticPropertyName(expr, source) ?? ""))
  ) {
    return true;
  }
  const text = staticText(expr, source);
  if (text !== null && BOUNDARY_PARAM.test(text)) return true;
  const re = regexInfo(expr, source);
  return re !== null && BOUNDARY_PARAM.test(re.pattern);
}

function isCollectionReceiver(node: Node, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "ArrayExpression") return true;
  if (expr.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(expr), expr.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def !== undefined) {
    if (hasCollectionType(def.name)) return true;
    if (hasStringType(def.name)) return false;
  }
  const decl = def?.node;
  if (decl?.type === "VariableDeclarator" && decl.id.type === "Identifier" && decl.init !== null) {
    const init = unwrapChain(decl.init);
    if (init.type === "ArrayExpression" || isCtorOf(init, COLLECTION_TYPES)) return true;
    if (init.type === "TemplateLiteral" || staticText(init, source) !== null) return false;
  }
  return MEDIA_CONST_NAME.test(expr.name);
}

function hasCollectionType(id: Identifier): boolean {
  const ann = (id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation;
  return ann?.type === "TSArrayType" || hasTypeIn(id, COLLECTION_TYPES);
}

function hasStringType(id: Identifier): boolean {
  const ann = (id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation;
  return ann?.type === "TSStringKeyword" || (ann?.type === "TSTypeReference" && ann.typeName.type === "Identifier" && ann.typeName.name === "String");
}

function getCtState(node: Node, env: RuleEnv): CtState | null {
  const cache = env.ignoreParams ? env.fnCtCache : env.ctCache;
  let expr = unwrapChain(node);
  const trail: CacheKey[] = [];
  const seen = new Set<CacheKey>();
  while (expr.type === "Identifier") {
    const cached = cache.get(expr);
    if (cached !== undefined) return fillCtCache(trail, cached, cache);
    if (seen.has(expr)) return fillCtCache(trail, null, cache);
    seen.add(expr);
    trail.push(expr);
    const step = stepIdentifier(expr, env, cache, trail, seen);
    if (step.kind === "done") return fillCtCache(trail, step.state, cache);
    expr = step.next;
  }
  const cached = cache.get(expr);
  if (cached !== undefined) return fillCtCache(trail, cached, cache);
  if (env.exprDepth >= MAX_EXPR_DEPTH) return null;
  cache.set(expr, null);
  env.exprDepth++;
  let result: CtState | null = null;
  try {
    result = computeExprCtState(expr, env);
  } finally {
    env.exprDepth--;
  }
  cache.set(expr, result);
  return fillCtCache(trail, result, cache);
}

function fillCtCache(trail: readonly CacheKey[], result: CtState | null, cache: Map<CacheKey, CtState | null>): CtState | null {
  for (const item of trail) cache.set(item, result);
  return result;
}

function stepIdentifier(
  id: Identifier, env: RuleEnv, cache: Map<CacheKey, CtState | null>, trail: CacheKey[], seen: Set<CacheKey>,
): { readonly kind: "next"; readonly next: Node } | { readonly kind: "done"; readonly state: CtState | null } {
  const variable = findVariable(env.source.getScope(id), id.name);
  if (variable === null || !stableValueBinding(variable)) return { kind: "done", state: null };
  const varHit = cache.get(variable);
  if (varHit !== undefined) return { kind: "done", state: varHit };
  if (seen.has(variable)) return { kind: "done", state: null };
  seen.add(variable);
  trail.push(variable);
  if (!env.ignoreParams) {
    const paramState = env.paramStates.get(variable);
    if (paramState !== undefined) return { kind: "done", state: paramState };
  }
  const def = variable.defs.length === 1 ? variable.defs[0] : undefined;
  const decl = def?.node;
  if (def === undefined || decl?.type !== "VariableDeclarator" || decl.init === null || decl.range[1] >= id.range[0]) {
    return { kind: "done", state: null };
  }
  switch (decl.id.type) {
    case "Identifier": return { kind: "next", next: unwrapChain(decl.init) };
    case "ArrayPattern": return { kind: "done", state: matchesTarget(decl.id.elements[0] ?? null, def.name) ? isSplitOnSemicolon(decl.init, env) : null };
    case "ObjectPattern": return {
      kind: "done",
      state: isHeadersBag(decl.init, env) && boundPropName(decl.id, def.name, env.source)?.toLowerCase() === "content-type" ? RAW_STATE : null,
    };
    default: return { kind: "done", state: null };
  }
}

function computeExprCtState(expr: Node, env: RuleEnv): CtState | null {
  if (expr.type === "MemberExpression") return memberCtState(expr, env);
  if (expr.type === "CallExpression") return callCtState(expr, env);
  if (expr.type === "TemplateLiteral") {
    const [only, extra] = expr.expressions;
    return only !== undefined && extra === undefined && expr.quasis.every((q) => (q.value.cooked ?? "") === "") ? getCtState(only, env) : null;
  }
  if (expr.type === "BinaryExpression" && expr.operator === "+") {
    if (staticText(expr.left, env.source) === "") return getCtState(expr.right, env);
    return staticText(expr.right, env.source) === "" ? getCtState(expr.left, env) : null;
  }
  if (expr.type === "LogicalExpression") {
    return expr.operator === "&&" ? getCtState(expr.right, env) : combineStates(getCtState(expr.left, env), getCtState(expr.right, env));
  }
  if (expr.type === "ConditionalExpression") {
    const c = getCtState(expr.consequent, env);
    const a = getCtState(expr.alternate, env);
    return combineStates(c, a, c !== null && a !== null && (c.stripped || a.stripped) && isSemicolonCheck(expr.test, env));
  }
  return null;
}

function memberCtState(expr: ESTree.MemberExpression, env: RuleEnv): CtState | null {
  if (isContentTypeRead(expr, env)) return RAW_STATE;
  if (!expr.computed) return null;
  const index = staticValue(behindConstants(expr.property, env.source))?.value;
  if (index === 0) {
    const split = isSplitOnSemicolon(expr.object, env);
    if (split !== null) return split;
  }
  if (index !== 0 && index !== 1) return null;
  return matchCaptureState(expr.object, index, env);
}

function matchCaptureState(target: Node, index: 0 | 1, env: RuleEnv): CtState | null {
  const call = unwrapChain(target);
  const callee = call.type === "CallExpression" ? unwrapChain(call.callee) : null;
  const method = callee?.type === "MemberExpression" ? staticPropertyName(callee, env.source) : null;
  if (call.type !== "CallExpression" || callee?.type !== "MemberExpression") return null;
  const base = method === "match" ? getCtState(callee.object, env)
    : method === "exec" && call.arguments[0] !== undefined ? getCtState(call.arguments[0], env) : null;
  if (base === null) return null;
  const re = regexInfo(method === "match" ? call.arguments[0] : callee.object, env.source);
  if (re === null || !EXCLUDES_SEMI_RE.test(re.pattern)) return index === 0 ? base : null;
  return { ...base, stripped: true, trimmed: base.trimmed || STRIPS_SPACE_RE.test(re.pattern) };
}

function callCtState(expr: ESTree.CallExpression, env: RuleEnv): CtState | null {
  if (isContentTypeRead(expr, env)) return RAW_STATE;
  const callee = unwrapChain(expr.callee);
  if (callee.type === "Identifier") return identifierCallState(callee, expr.arguments[0], env);
  const method = callee.type === "MemberExpression" ? staticPropertyName(callee, env.source) : null;
  if (callee.type !== "MemberExpression" || method === null) return null;
  if ((method === "at" && isZeroArg(expr.arguments[0], env.source)) || (method === "shift" && expr.arguments.length === 0)) {
    const split = isSplitOnSemicolon(callee.object, env);
    if (split !== null) return split;
  }
  const base = getCtState(callee.object, env);
  return base === null ? null : transformCtState(base, method, expr.arguments, env);
}

function identifierCallState(callee: Identifier, firstArg: Node | undefined, env: RuleEnv): CtState | null {
  if (callee.name === "String" && isUnshadowedGlobal(env.source, callee) && firstArg !== undefined && firstArg.type !== "SpreadElement") {
    return getCtState(firstArg, env);
  }
  const fn = stableFunction(env.source, callee);
  return fn !== null ? functionCtState(fn, env) : null;
}

function functionCtState(fn: ESTree.Function | ESTree.ArrowFunctionExpression, env: RuleEnv): CtState | null {
  if (env.helperDepth >= MAX_HELPER_DEPTH || env.activeFns.has(fn) || fn.body === null) return null;
  const cached = env.fnCtCache.get(fn);
  if (cached !== undefined) return cached;
  env.activeFns.add(fn);
  env.helperDepth++;
  const prevIgnore = env.ignoreParams;
  env.ignoreParams = true;
  let result: CtState | null = null;
  try {
    result = fn.body.type !== "BlockStatement" ? getCtState(fn.body, env) : blockReturnCtState(fn.body, env);
  } finally {
    env.ignoreParams = prevIgnore;
    env.helperDepth--;
    env.activeFns.delete(fn);
  }
  env.fnCtCache.set(fn, result);
  return result;
}

function blockReturnCtState(body: ESTree.BlockStatement, env: RuleEnv): CtState | null {
  const entries: { readonly stmt: ESTree.ReturnStatement; readonly state: CtState }[] = [];
  contains(body, (node) => {
    if (node.type === "ReturnStatement" && node.argument !== null) {
      const state = getCtState(node.argument, env);
      if (state !== null) entries.push({ stmt: node, state });
    }
    return false;
  });
  const hasStripped = entries.some((entry) => entry.state.stripped);
  let result: CtState | null = null;
  for (const { stmt, state } of entries) {
    const adjusted = hasStripped && !state.stripped && isUnderSemicolonGuard(stmt, body, env) ? { ...state, stripped: true } : state;
    result = combineStates(result, adjusted);
  }
  return result;
}

function isUnderSemicolonGuard(node: Node, stop: Node, env: RuleEnv): boolean {
  let prev: Node = node;
  for (let cur: Node | null = parentOf(node); cur !== null; cur = parentOf(cur)) {
    if ((cur.type === "IfStatement" && isSemicolonCheck(cur.test, env)) ||
      (cur.type === "BlockStatement" && hasEarlierSemiExit(cur.body, prev, env))) return true;
    if (cur === stop) break;
    prev = cur;
  }
  return false;
}

function hasEarlierSemiExit(stmts: readonly ESTree.Statement[], target: Node, env: RuleEnv): boolean {
  for (const stmt of stmts) {
    if (stmt === target) return false;
    if (stmt.type === "IfStatement" && isSemicolonCheck(stmt.test, env) && unconditionallyTerminates(stmt.consequent)) return true;
  }
  return false;
}

function transformCtState(base: CtState, method: string, args: readonly Node[], env: RuleEnv): CtState | null {
  if (CASE_FOLD_METHODS.has(method)) return { ...base, lowercased: true };
  if (TRIM_METHODS.has(method)) return { ...base, trimmed: base.trimmed || method === "trim" };
  if (SLICE_METHODS.has(method) && isZeroArg(args[0], env.source) && args.length >= 2) {
    const cut = delimiterIndexKind(args[1], env);
    if (cut === "semi") return { ...base, stripped: true };
    return cut === "slash" ? null : base;
  }
  if (method === "replace" || method === "replaceAll") return replaceCtState(base, args[0], args[1], env.source);
  return null;
}

function replaceCtState(base: CtState, searchArg: Node | undefined, repArg: Node | undefined, source: SourceCode): CtState | null {
  const rep = staticText(repArg, source);
  if (staticText(searchArg, source) === "" && rep === "") return base;
  const re = regexInfo(searchArg, source);
  if (re === null || rep === null) return null;
  if (rep === "$1" && CAPTURE_NO_SEMI_RE.test(re.pattern)) return { ...base, stripped: true };
  if (rep !== "") return null;
  if (STRIP_SEMI_RE.test(re.pattern) && !hasUnescapedLetters(re.pattern)) {
    const trimsBoth = OWS_BEFORE_SEMI_RE.test(re.pattern) && re.flags.includes("g") && re.pattern.includes("^\\s");
    return { ...base, stripped: true, trimmed: base.trimmed || trimsBoth };
  }
  if (re.pattern.includes(";")) return base;
  return whitespaceReplaceState(base, re);
}

function whitespaceReplaceState(base: CtState, re: RegexInfo): CtState | null {
  if (hasUnescapedLetters(re.pattern) || (!re.pattern.includes("\\s") && !re.pattern.includes("[ \\t]"))) return null;
  if (!re.flags.includes("g")) return base;
  if (!re.pattern.includes("^") && !re.pattern.includes("$")) return { ...base, trimmed: true, wsStripped: true };
  return re.pattern.includes("^") && re.pattern.includes("$") ? { ...base, trimmed: true } : base;
}

function isSplitOnSemicolon(node: Node, env: RuleEnv): CtState | null {
  const expr = unwrapChain(node);
  const callee = expr.type === "CallExpression" ? unwrapChain(expr.callee) : null;
  if (expr.type !== "CallExpression" || callee?.type !== "MemberExpression" || staticPropertyName(callee, env.source) !== "split") return null;
  const sep = expr.arguments[0];
  const sepText = staticText(sep, env.source);
  const sepRe = regexInfo(sep, env.source);
  if (sepText?.includes(";") !== true && sepRe?.pattern.includes(";") !== true) return null;
  const base = getCtState(callee.object, env);
  if (base === null) return null;
  const validRe = sepRe !== null && sepRe.pattern.includes(";") && !sepRe.pattern.replace(CHAR_CLASS_OR_ESCAPE, "").includes(" ") && !hasUnescapedLetters(sepRe.pattern);
  if (sepText !== ";" && !validRe) return { ...base, stripped: false, trimmed: false };
  const consumesWs = validRe && OWS_BEFORE_SEMI_RE.test(sepRe.pattern);
  return { ...base, stripped: true, trimmed: consumesWs ? base.trimmed : false };
}

function delimiterIndexKind(node: Node | undefined, env: RuleEnv, depth = 0): DelimKind {
  if (node === undefined || node.type === "SpreadElement" || depth >= MAX_HELPER_DEPTH) return null;
  let expr = unwrapChain(node);
  const trail: CacheKey[] = [];
  const seen = new Set<CacheKey>();
  while (expr.type === "Identifier") {
    const step = stepDelimAlias(expr, env.source, env.delimIndexCache, trail, seen);
    if (step.kind === "done") return fillDelimCache(trail, step.result, env.delimIndexCache);
    expr = step.next;
  }
  const hit = env.delimIndexCache.get(expr);
  if (hit !== undefined) return fillDelimCache(trail, hit, env.delimIndexCache);
  const result = computeDelimKind(expr, env, depth);
  env.delimIndexCache.set(expr, result);
  return fillDelimCache(trail, result, env.delimIndexCache);
}

function stepDelimAlias(
  id: Identifier, source: SourceCode, cache: Map<CacheKey, DelimKind>, trail: CacheKey[], seen: Set<CacheKey>,
): { readonly kind: "next"; readonly next: Node } | { readonly kind: "done"; readonly result: DelimKind } {
  const hit = cache.get(id);
  if (hit !== undefined) return { kind: "done", result: hit };
  if (seen.has(id)) return { kind: "done", result: null };
  seen.add(id);
  trail.push(id);
  const variable = findVariable(source.getScope(id), id.name);
  if (variable !== null) {
    const varHit = cache.get(variable);
    if (varHit !== undefined) return { kind: "done", result: varHit };
    if (seen.has(variable)) return { kind: "done", result: null };
    seen.add(variable);
    trail.push(variable);
  }
  const init = stableConstInitializer(source, id)?.value;
  return init === undefined ? { kind: "done", result: null } : { kind: "next", next: unwrapChain(init) };
}

function fillDelimCache(trail: readonly CacheKey[], result: DelimKind, cache: Map<CacheKey, DelimKind>): DelimKind {
  for (const item of trail) cache.set(item, result);
  return result;
}

function computeDelimKind(expr: Node, env: RuleEnv, depth: number): DelimKind {
  if (expr.type === "ConditionalExpression") {
    const c = delimiterIndexKind(expr.consequent, env, depth + 1);
    const a = delimiterIndexKind(expr.alternate, env, depth + 1);
    if (c !== null && (a === c || isNonCutEnd(expr.alternate, env.source))) return c;
    if (a !== null && isNonCutEnd(expr.consequent, env.source)) return a;
    return null;
  }
  const callee = expr.type === "CallExpression" ? unwrapChain(expr.callee) : null;
  const method = callee?.type === "MemberExpression" ? staticPropertyName(callee, env.source) : null;
  if (expr.type !== "CallExpression" || (method !== "indexOf" && method !== "search")) return null;
  const text = staticText(expr.arguments[0], env.source);
  const pat = regexInfo(expr.arguments[0], env.source)?.pattern;
  if (text === ";" || pat?.includes(";") === true) return "semi";
  if (text === "/" || pat?.includes("/") === true) return "slash";
  return null;
}

function isNonCutEnd(node: Node, source: SourceCode): boolean {
  const expr = behindConstants(node, source);
  if ((expr.type === "Identifier" && (expr.name === "undefined" || expr.name === "Infinity")) ||
    (expr.type === "MemberExpression" && staticPropertyName(expr, source) === "length")) return true;
  const folded = staticValue(expr);
  return folded !== null && (folded.value === undefined || folded.value === Infinity);
}

function isSemicolonCheck(node: Node, env: RuleEnv): boolean {
  const root = unwrapChain(node);
  const cached = env.semiCache.get(root);
  if (cached !== undefined) return cached;
  const visited = new Set<CacheKey>();
  const linearAliases: CacheKey[] = [];
  const first = unwindSemicolonNode(root, env, visited, linearAliases);
  const found = first.hit ?? (first.node !== null && searchSemicolonTree(first.node, env, visited));
  env.semiCache.set(root, found);
  return fillBoolCache(linearAliases, found, env.semiCache);
}

function searchSemicolonTree(start: Node, env: RuleEnv, visited: Set<CacheKey>): boolean {
  const stack: Node[] = [start];
  while (stack.length > 0) {
    const popped = stack.pop();
    if (popped === undefined) break;
    const expr = popped === start ? popped : unwindBranchedNode(popped, env, visited);
    if (expr === null) continue;
    if (expr === "hit-true" || isDirectSemicolonCall(expr, env.source)) return true;
    if (expr.type === "BinaryExpression" || expr.type === "LogicalExpression") stack.push(expr.left, expr.right);
  }
  return false;
}

function unwindBranchedNode(start: Node, env: RuleEnv, visited: Set<CacheKey>): Node | "hit-true" | null {
  const step = unwindSemicolonNode(start, env, visited, null);
  if (step.hit !== undefined) return step.hit ? "hit-true" : null;
  return step.node;
}

function unwindSemicolonNode(
  start: Node, env: RuleEnv, visited: Set<CacheKey>, aliases: CacheKey[] | null,
): { readonly node: Node | null; readonly hit?: boolean } {
  let expr = unwrapNegated(start);
  while (expr.type === "Identifier" && !visited.has(expr)) {
    const cached = env.semiCache.get(expr);
    if (cached !== undefined) return { node: null, hit: cached };
    visited.add(expr);
    aliases?.push(expr);
    const variable = findVariable(env.source.getScope(expr), expr.name);
    if (variable !== null) {
      const varHit = env.semiCache.get(variable);
      if (varHit !== undefined) return { node: null, hit: varHit };
      if (visited.has(variable)) return { node: null };
      visited.add(variable);
      aliases?.push(variable);
    }
    const init = stableConstInitializer(env.source, expr)?.value;
    if (init === undefined) return { node: null };
    expr = unwrapNegated(init);
  }
  if (visited.has(expr)) return { node: null };
  visited.add(expr);
  return { node: expr };
}

function unwrapNegated(node: Node): Node {
  const expr = unwrapChain(node);
  return expr.type === "UnaryExpression" && expr.operator === "!" ? unwrapChain(expr.argument) : expr;
}

function isDirectSemicolonCall(expr: Node, source: SourceCode): boolean {
  if (expr.type !== "CallExpression") return false;
  const callee = unwrapChain(expr.callee);
  const method = callee.type === "MemberExpression" ? staticPropertyName(callee, source) : null;
  if (callee.type !== "MemberExpression" || method === null) return false;
  if (method === "indexOf" || method === "includes" || method === "search") {
    return staticText(expr.arguments[0], source) === ";" || regexInfo(expr.arguments[0], source)?.pattern.includes(";") === true;
  }
  return (method === "test" || method === "exec") && regexInfo(callee.object, source)?.pattern.includes(";") === true;
}

function isContentTypeRead(expr: Node, env: RuleEnv): boolean {
  if (expr.type === "MemberExpression") return staticPropertyName(expr, env.source)?.toLowerCase() === "content-type" && isHeadersBag(expr.object, env);
  const callee = expr.type === "CallExpression" ? unwrapChain(expr.callee) : null;
  if (expr.type !== "CallExpression" || callee?.type !== "MemberExpression" || staticText(expr.arguments[0], env.source)?.toLowerCase() !== "content-type") return false;
  const method = staticPropertyName(callee, env.source);
  const recv = unwrapChain(callee.object);
  const reqName = recv.type === "Identifier" ? recv.name : recv.type === "MemberExpression" ? staticPropertyName(recv, env.source) : null;
  return (method === "get" && isHeadersBag(recv, env)) || (method === "header" && reqName !== null && REQUEST_NAME.test(reqName));
}

function isHeadersBag(node: Node, env: RuleEnv): boolean {
  let expr = unwrapChain(node);
  const trail: CacheKey[] = [];
  const seen = new Set<CacheKey>();
  while (expr.type === "Identifier") {
    const cached = env.bagCache.get(expr);
    if (cached !== undefined) return fillBoolCache(trail, cached, env.bagCache);
    if (seen.has(expr)) return fillBoolCache(trail, false, env.bagCache);
    seen.add(expr);
    trail.push(expr);
    const step = stepHeadersBagId(expr, env, trail, seen);
    if (step.kind === "done") return fillBoolCache(trail, step.result, env.bagCache);
    expr = step.next;
  }
  const cached = env.bagCache.get(expr);
  if (cached !== undefined) return fillBoolCache(trail, cached, env.bagCache);
  const result = isNonIdHeadersBag(expr, env.source);
  env.bagCache.set(expr, result);
  return fillBoolCache(trail, result, env.bagCache);
}

function stepHeadersBagId(
  expr: Identifier, env: RuleEnv, trail: CacheKey[], seen: Set<CacheKey>,
): { readonly kind: "next"; readonly next: Node } | { readonly kind: "done"; readonly result: boolean } {
  const variable = findVariable(env.source.getScope(expr), expr.name);
  if (variable !== null) {
    const varHit = env.bagCache.get(variable);
    if (varHit !== undefined) return { kind: "done", result: varHit };
    if (seen.has(variable)) return { kind: "done", result: false };
    seen.add(variable);
    trail.push(variable);
  }
  const def = variable?.defs.length === 1 && stableValueBinding(variable) ? variable.defs[0] : undefined;
  const decl = def?.node;
  if (expr.name === "headers") {
    const nonHeader = (def !== undefined && hasTypeIn(def.name, NON_HEADER_TYPES)) || isConstructedNonHeader(decl, env.source);
    return { kind: "done", result: !nonHeader };
  }
  if (def === undefined || decl?.type !== "VariableDeclarator" || decl.init === null || decl.range[1] >= expr.range[0]) {
    return { kind: "done", result: false };
  }
  if (decl.id.type === "Identifier") return { kind: "next", next: unwrapChain(decl.init) };
  return { kind: "done", result: decl.id.type === "ObjectPattern" && boundPropName(decl.id, def.name, env.source) === "headers" };
}

function isNonIdHeadersBag(expr: Node, source: SourceCode): boolean {
  if (expr.type === "NewExpression") {
    const callee = unwrapChain(expr.callee);
    return callee.type === "Identifier" && callee.name === "Headers" && isUnshadowedGlobal(source, callee);
  }
  if (expr.type !== "MemberExpression" || staticPropertyName(expr, source) !== "headers") return false;
  const owner = behindConstants(expr.object, source);
  if (owner.type !== "ObjectExpression") return true;
  for (const prop of owner.properties) {
    if (prop.type === "Property" && staticPropertyName(prop, source) === "headers") {
      return !isCtorOf(behindConstants(prop.value, source), NON_HEADER_TYPES);
    }
  }
  return true;
}

function isConstructedNonHeader(decl: Node | undefined, source: SourceCode): boolean {
  return decl?.type === "VariableDeclarator" && decl.id.type === "Identifier" && decl.init !== null && isCtorOf(behindConstants(decl.init, source), NON_HEADER_TYPES);
}

function isCtorOf(node: Node, names: ReadonlySet<string>): boolean {
  const init = unwrapChain(node);
  const ctor = init.type === "NewExpression" ? unwrapChain(init.callee) : null;
  return ctor?.type === "Identifier" && names.has(ctor.name);
}

function hasTypeIn(id: Identifier, names: ReadonlySet<string>): boolean {
  const ann = (id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation;
  return ann?.type === "TSTypeReference" && ann.typeName.type === "Identifier" && names.has(ann.typeName.name);
}

function fillBoolCache(trail: readonly CacheKey[], result: boolean, cache: Map<CacheKey, boolean>): boolean {
  for (const item of trail) cache.set(item, result);
  return result;
}

function boundPropName(pattern: ESTree.ObjectPattern, target: Identifier, source: SourceCode): string | null {
  for (const prop of pattern.properties) {
    if (prop.type === "Property" && matchesTarget(prop.value, target)) return staticPropertyName(prop as ObjectPropertyNode, source);
  }
  return null;
}

function matchesTarget(pattern: Node | null, target: Identifier): boolean {
  return pattern === target || (pattern?.type === "AssignmentPattern" && pattern.left === target);
}

function combineStates(a: CtState | null, b: CtState | null, strippedOverride = false): CtState | null {
  if (a === null) return b;
  if (b === null) return a;
  return {
    lowercased: a.lowercased && b.lowercased,
    stripped: strippedOverride || (a.stripped && b.stripped),
    trimmed: a.trimmed && b.trimmed,
    wsStripped: a.wsStripped && b.wsStripped,
  };
}

function isMediaTypeTarget(node: Node, source: SourceCode): boolean {
  if (isNullish(node)) return false;
  const text = staticText(node, source);
  if (text !== null) return ASCII_LETTER.test(text);
  const expr = unwrapChain(node);
  if (expr.type === "Identifier") return MEDIA_CONST_NAME.test(expr.name);
  if (expr.type === "MemberExpression") return MEDIA_CONST_NAME.test(staticPropertyName(expr, source) ?? "");
  return expr.type === "TemplateLiteral" && expr.quasis.some((q) => ASCII_LETTER.test(q.value.cooked ?? ""));
}

function isComparableTarget(node: Node, source: SourceCode): boolean {
  if (isNullish(node)) return false;
  const text = staticText(node, source);
  if (text !== null) return ASCII_LETTER.test(text);
  if (staticValue(behindConstants(node, source)) !== null) return false;
  const expr = unwrapChain(node);
  return expr.type !== "TemplateLiteral" || expr.quasis.some((q) => ASCII_LETTER.test(q.value.cooked ?? "")) || expr.expressions.length > 0;
}

function isZeroArg(node: Node | undefined, source: SourceCode): boolean {
  return node !== undefined && node.type !== "SpreadElement" && staticValue(behindConstants(node, source))?.value === 0;
}

function isCaseSensitiveRegex(info: RegexInfo): boolean {
  const ciStack: boolean[] = [info.flags.includes("i")];
  const { pattern } = info;
  for (let i = 0; i < pattern.length; i++) {
    const ch = pattern[i];
    if (ch === "\\") { i = skipRegexEscape(pattern, i); continue; }
    if (ch === "[") {
      const end = scanCharClassEnd(pattern, i + 1);
      const body = pattern.slice(i + 1, end);
      if (ciStack.at(-1) !== true && !isCaseSymmetricClass(body) && hasUnescapedLetters(body)) return true;
      i = end;
      continue;
    }
    if (ch === "(") { i = enterRegexGroup(pattern, i, ciStack); continue; }
    if (ch === ")") { if (ciStack.length > 1) ciStack.pop(); continue; }
    if (ciStack.at(-1) !== true && ch !== undefined && ASCII_LETTER.test(ch)) return true;
  }
  return false;
}

function skipRegexEscape(pattern: string, slashIndex: number): number {
  const next = pattern[slashIndex + 1];
  if (next === "x") return slashIndex + 3;
  if (next === "u" && pattern[slashIndex + 2] === "{") {
    const close = pattern.indexOf("}", slashIndex + 3);
    return close === -1 ? slashIndex + 1 : close;
  }
  if (next === "u") return slashIndex + 5;
  if ((next === "p" || next === "P") && pattern[slashIndex + 2] === "{") {
    const close = pattern.indexOf("}", slashIndex + 3);
    return close === -1 ? slashIndex + 1 : close;
  }
  if (next === "k" && pattern[slashIndex + 2] === "<") {
    const close = pattern.indexOf(">", slashIndex + 3);
    return close === -1 ? slashIndex + 1 : close;
  }
  return next === "c" ? slashIndex + 2 : slashIndex + 1;
}

function scanCharClassEnd(pattern: string, start: number): number {
  for (let i = start; i < pattern.length; i++) {
    if (pattern[i] === "\\") i++;
    else if (pattern[i] === "]") return i;
  }
  return pattern.length;
}

function enterRegexGroup(pattern: string, openIndex: number, ciStack: boolean[]): number {
  const curCI = ciStack.at(-1) === true;
  const rest = pattern.slice(openIndex);
  const named = NAMED_GROUP_RE.exec(rest);
  if (named !== null) { ciStack.push(curCI); return openIndex + named[0].length - 1; }
  const mod = INLINE_MODIFIER_RE.exec(rest);
  if (mod?.groups === undefined) { ciStack.push(curCI); return openIndex; }
  const { enable = "", disable = "" } = mod.groups;
  ciStack.push(enable.includes("i") ? true : disable.includes("i") ? false : curCI);
  return openIndex + mod[0].length - 1;
}

function isCaseSymmetricClass(body: string): boolean {
  const lower = new Set<string>();
  const upper = new Set<string>();
  for (let i = 0; i < body.length; i++) {
    const ch = body[i];
    if (ch === undefined) break;
    if (ch === "\\") { i = skipRegexEscape(body, i); continue; }
    const endCh = body[i + 1] === "-" ? body[i + 2] : undefined;
    if (endCh !== undefined && ASCII_LETTER.test(ch) && ASCII_LETTER.test(endCh)) {
      addLetterRange(ch.charCodeAt(0), endCh.charCodeAt(0), lower, upper);
      i += 2;
    } else if (ch >= "a" && ch <= "z") lower.add(ch);
    else if (ch >= "A" && ch <= "Z") upper.add(ch.toLowerCase());
  }
  return lower.size === upper.size && [...lower].every((c) => upper.has(c));
}

function addLetterRange(start: number, end: number, lower: Set<string>, upper: Set<string>): void {
  for (let c = start; c <= end; c++) {
    const s = String.fromCharCode(c);
    if (s >= "a" && s <= "z") lower.add(s);
    else if (s >= "A" && s <= "Z") upper.add(s.toLowerCase());
  }
}

function hasUnescapedLetters(pattern: string): boolean {
  return ASCII_LETTER.test(pattern.replace(REGEX_ESCAPE, ""));
}

function regexInfo(node: Node | undefined, source: SourceCode): RegexInfo | null {
  if (node === undefined || node.type === "SpreadElement") return null;
  const val = behindConstants(node, source);
  if (val.type === "Literal") return (val as { regex?: RegexInfo }).regex ?? null;
  if (val.type !== "NewExpression" && val.type !== "CallExpression") return null;
  const callee = unwrapChain(val.callee);
  if (callee.type !== "Identifier" || callee.name !== "RegExp" || !isUnshadowedGlobal(source, callee)) return null;
  const pattern = staticText(val.arguments[0], source);
  const flagsArg = val.arguments[1];
  const flags = flagsArg === undefined ? "" : staticText(flagsArg, source);
  return pattern === null || flags === null ? null : { pattern, flags };
}

function staticText(node: Node | undefined, source: SourceCode, depth = 0): string | null {
  if (node === undefined || node.type === "SpreadElement" || depth >= MAX_STATIC_DEPTH) return null;
  const scoped = scopedStaticString(node, source);
  if (scoped !== null) return scoped;
  const expr = unwrapChain(node);
  if (expr.type === "TemplateLiteral") {
    let out = expr.quasis[0]?.value.cooked ?? "";
    for (let i = 0; i < expr.expressions.length; i++) {
      const part = staticText(expr.expressions[i], source, depth + 1);
      if (part === null) return null;
      out += part + (expr.quasis[i + 1]?.value.cooked ?? "");
    }
    return out;
  }
  const folded = staticValue(behindConstants(node, source));
  return typeof folded?.value === "string" ? folded.value : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: DESCRIPTION, url: docsUrl(NAME) },
    schema: [],
    messages: {
      caseSensitive:
        "HTTP `Content-Type` media types are case-insensitive; this comparison fails on uppercase headers such as `Application/JSON`. Lowercase the header first (`.toLowerCase()`), or use a case-insensitive regular expression (`/…/i`).",
      rawComparison:
        "HTTP `Content-Type` headers can include optional whitespace and parameters such as `; charset=utf-8`. Extract, trim, and lowercase the media type first (`(contentType ?? \"\").split(\";\", 1)[0]?.trim().toLowerCase() ?? \"\"`), or match with a case-insensitive regular expression allowing optional whitespace before `;` (e.g. `/^application\\/json(?:\\s*;|$)/i`).",
    },
  },
  createOnce(context) {
    let env: RuleEnv;
    let calls: ESTree.CallExpression[] = [];
    let binaries: ESTree.BinaryExpression[] = [];
    let switches: ESTree.SwitchStatement[] = [];
    return {
      before() {
        env = {
          source: context.sourceCode, ctCache: new Map(), fnCtCache: new Map(), bagCache: new Map(),
          semiCache: new Map(), delimIndexCache: new Map(), paramStates: new Map(), activeFns: new Set(),
          helperDepth: 0, exprDepth: 0, ignoreParams: false,
        };
        calls = [];
        binaries = [];
        switches = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return /header/iu.test(context.sourceCode.text) && !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      CallExpression(node) { calls.push(node); },
      BinaryExpression(node) {
        if (node.operator === "===" || node.operator === "!==" || node.operator === "==" || node.operator === "!=") binaries.push(node);
      },
      SwitchStatement(node) { switches.push(node); },
      "Program:exit"() {
        collectParamStates(calls, env);
        for (const node of calls) {
          const messageId = diagnoseCall(node, env);
          if (messageId !== null) context.report({ node, messageId });
        }
        for (const node of binaries) {
          const messageId = diagnosePair(node.left, node.right, env);
          if (messageId !== null) context.report({ node, messageId });
        }
        for (const node of switches) {
          const state = getCtState(node.discriminant, env);
          if (state === null || isExactNormalized(state)) continue;
          if (node.cases.some((c) => c.test !== null && isMediaTypeTarget(c.test, env.source))) {
            context.report({ node: node.discriminant, messageId: stateMessage(state) });
          }
        }
      },
    };
  },
});
