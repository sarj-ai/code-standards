/** @fileoverview no-raw-content-type-comparison — normalize and strip parameters from `Content-Type` headers before comparing media types. */

import { defineRule, type ESTree, type Identifier, type Node, type ObjectPropertyNode, type SourceCode, type TsVariable } from "../types.js";
import { isNullish, outerExpression, parentOf, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { behindConstants, stableFunction, stableValueBinding, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";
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
const CHAR_CLASS_OR_ESCAPE = /\[(?:\\[\s\S]|[^\\\]])*\]|\\[\s\S]/gu;
const STRIP_SEMI_RE = /;(?:\\s[*+]|\[(?: \\t|\\t )[ \t]*\][*+])?(?:\.\*|\.\+|\[\\s\\S\][*+]|\[\^(?:\\r\\n|\\n\\r|\\n)?\][*+])/u;
const OWS_CLASS_RE = /\\s|\[(?: \\t|\\t | \t|\t )\]/u;
const LEADING_OWS_RE = /\^(?:\\s|\[(?: \\t|\\t | \t|\t )\])/u;
const CAPTURE_NO_SEMI_RE = /\(\[\^[^\]]*;/u;
const CAPTURE_NO_SEMI_OR_WS_RE = /\(\[\^[^\]]*(?:;[^\]]*(?:\\s| \\t|\\t | \t|\t )|(?:\\s| \\t|\\t | \t|\t )[^\]]*;)/u;
const EXCLUDES_SEMI_RE = /\[\^[^\]]*;|\[(?:a-z|\\w)[^\]]*\]\+\s*\\?\/\s*\[(?:a-z|\\w)/iu;
const STRIPS_SPACE_RE = /\\s| \\t|\\t | \t|\t |\[(?:a-z|\\w)[^\]]*\]\+\s*\\?\//iu;
const LITERAL_SEMI_AFTER_TOKEN = /[a-z0-9.+)-];/iu;
const STRING_SEMI_AFTER_TOKEN = /[a-z0-9.+-];/iu;
const ANCHORED_WILDCARD_END = /(?:\.[*+]|\[\\s\\S\][*+]|\[\^\][*+])\$$/u;
const INLINE_MODIFIER_RE = /\(\?(?<enable>[a-z]*)(?:-(?<disable>[a-z]*))?:/uy;
const NAMED_GROUP_RE = /\(\?<[^>=!][^>]*>/uy;
const ASSERT_MODULE_RE = /^(?:node:)?assert(?:\/strict)?$/u;
const COLLECTION_PROP_NAME = /^(?:allowed|accepted|supported|types|formats|list|set)$|(?:Types|Formats|List|Set|_(?:types|formats|list|set))$|^(?:ALLOWED|ACCEPTED|SUPPORTED)(?:_[A-Z0-9_]+)?$|_(?:TYPES|FORMATS|LIST|SET)$/u;
const HEADER_TYPES: ReadonlySet<string> = new Set(["Headers", "HeadersInit", "IncomingHttpHeaders"]);
const NON_HEADER_TYPES: ReadonlySet<string> = new Set(["Map", "ReadonlyMap", "Set", "ReadonlySet", "URLSearchParams", "FormData"]);
const MAP_TYPES: ReadonlySet<string> = new Set(["Map", "ReadonlyMap", "WeakMap"]);
const COLLECTION_TYPES: ReadonlySet<string> = new Set(["Array", "ReadonlyArray", "Set", "ReadonlySet"]);
const CASE_FOLD_METHODS: ReadonlySet<string> = new Set(["toLowerCase", "toLocaleLowerCase", "toUpperCase", "toLocaleUpperCase"]);
const TRIM_START_METHODS: ReadonlySet<string> = new Set(["trimStart", "trimLeft"]);
const TRIM_END_METHODS: ReadonlySet<string> = new Set(["trimEnd", "trimRight"]);
const TRIM_METHODS: ReadonlySet<string> = new Set(["trim", "trimStart", "trimEnd", "trimLeft", "trimRight"]);
const SLICE_METHODS: ReadonlySet<string> = new Set(["slice", "substring", "substr"]);
const MATCH_METHODS: ReadonlySet<string> = new Set(["includes", "startsWith", "endsWith", "indexOf", "lastIndexOf"]);
const RAW_STATE: CtState = { lowercased: false, stripped: false, trimmedStart: false, trimmedEnd: false, wsStripped: false };

interface CtState {
  readonly lowercased: boolean;
  readonly stripped: boolean;
  readonly trimmedStart: boolean;
  readonly trimmedEnd: boolean;
  readonly wsStripped: boolean;
}

interface RegexInfo { readonly pattern: string; readonly flags: string }
type MessageId = "caseSensitive" | "rawComparison";
type CacheKey = Node | TsVariable | string;
type DelimKind = "semi" | "slash" | null;
type TruncKind = "expr" | "helper";
type IdStep =
  | { readonly kind: "next"; readonly next: Node }
  | { readonly kind: "done"; readonly state: CtState | null }
  | { readonly kind: "truncated"; readonly truncKind: TruncKind };

interface CtCache {
  readonly values: Map<CacheKey, CtState | null>;
  readonly exprTrunc: Map<CacheKey, number>;
  readonly helperTrunc: Map<CacheKey, number>;
}

interface FieldInfo {
  readonly typeAnnotation: Node | undefined;
  readonly init: Node | null;
}

interface ParamAcc {
  combined: CtState | null;
  sawNonCt: boolean;
  sawNormalized: boolean;
}

interface RuleEnv {
  readonly source: SourceCode;
  readonly ctCache: CtCache;
  readonly fnCtCache: CtCache;
  readonly fnArgsCache: Map<Node, CtCache>;
  readonly bagCache: Map<CacheKey, boolean>;
  readonly semiCache: Map<CacheKey, boolean>;
  readonly delimIndexCache: Map<CacheKey, DelimKind>;
  readonly mutatedObjCache: Map<TsVariable, boolean>;
  readonly paramStates: Map<TsVariable, CtState>;
  readonly activeFns: Set<Node>;
  callParams: Map<TsVariable, CtState> | null;
  evalCache: CtCache | null;
  helperDepth: number;
  exprDepth: number;
  ignoreParams: boolean;
  exprTruncated: boolean;
  helperTruncated: boolean;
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
    clearCtCache(env.ctCache);
  }
}

function recordCallArgs(call: ESTree.CallExpression, fn: ESTree.Function | ESTree.ArrowFunctionExpression, env: RuleEnv, accs: Map<TsVariable, ParamAcc>): void {
  const offset = thisParamOffset(fn);
  let spreadSeen = false;
  for (let i = 0; i + offset < fn.params.length; i++) {
    const arg = call.arguments[i];
    if (arg?.type === "SpreadElement") spreadSeen = true;
    recordOneParam(fn.params[i + offset], spreadSeen ? undefined : arg, env, accs);
  }
}

function recordOneParam(param: Node | undefined, arg: Node | undefined, env: RuleEnv, accs: Map<TsVariable, ParamAcc>): void {
  const variable = stableParamVariable(param, env.source);
  if (variable === null) return;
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
  return a !== null && a.lowercased === b.lowercased && a.stripped === b.stripped &&
    a.trimmedStart === b.trimmedStart && a.trimmedEnd === b.trimmedEnd && a.wsStripped === b.wsStripped;
}

function diagnoseCall(call: ESTree.CallExpression, env: RuleEnv): MessageId | null {
  const callee = unwrapChain(call.callee);
  const arg = call.arguments[0];
  if (arg === undefined || arg.type === "SpreadElement") return null;
  if (callee.type === "Identifier") {
    return (callee.name === "match" || callee.name === "doesNotMatch") && isAssertImport(callee, env.source)
      ? diagnoseAssertMatch(arg, call.arguments[1], env) : null;
  }
  if (callee.type !== "MemberExpression") return null;
  const method = staticPropertyName(callee, env.source);
  if (method === null) return null;
  if (MATCH_METHODS.has(method)) return diagnoseStringMethod(method, callee.object, arg, env);
  switch (method) {
    case "is": return isGlobalObject(callee.object, env.source) ? diagnosePair(arg, call.arguments[1], env) : null;
    case "has": return isMapReceiver(callee.object, env.source) ? null : diagnoseMembership(arg, env);
    case "test":
    case "exec": return diagnoseRegexAgainst(callee.object, arg, env);
    case "doesNotMatch": return diagnoseAssertMatch(arg, call.arguments[1], env);
    case "match": return diagnoseMatchCall(callee.object, arg, call.arguments[1], env);
    case "search": return diagnoseStringRegex(callee.object, arg, env);
    case "localeCompare": return diagnoseLocaleCompare(callee.object, arg, call.arguments[2], env);
    default: return null;
  }
}

function isAssertImport(id: Identifier, source: SourceCode): boolean {
  const def = findVariable(source.getScope(id), id.name)?.defs[0];
  const parent = def?.type === "ImportBinding" ? parentOf(def.node) : null;
  return parent?.type === "ImportDeclaration" && typeof parent.source.value === "string" && ASSERT_MODULE_RE.test(parent.source.value);
}

function diagnoseAssertMatch(subject: Node, regexArg: Node | undefined, env: RuleEnv): MessageId | null {
  if (regexArg === undefined || regexArg.type === "SpreadElement") return null;
  const state = getCtState(subject, env);
  return state === null ? null : diagnoseRegexState(state, regexArg, env.source);
}

function isMapReceiver(node: Node, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (isCtorOf(expr, MAP_TYPES)) return true;
  if (expr.type === "MemberExpression") return isMapMember(expr, source);
  if (expr.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(expr), expr.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def !== undefined && hasTypeIn(def.name, MAP_TYPES)) return true;
  const init = stableLocalInitializer(source, expr);
  return init !== null && isCtorOf(behindConstants(init, source), MAP_TYPES);
}

function isMapMember(expr: ESTree.MemberExpression, source: SourceCode): boolean {
  const field = classFieldInfo(expr, source);
  if (field !== null) {
    return hasTypeAnnotationIn(field.typeAnnotation, MAP_TYPES) ||
      (field.init !== null && isCtorOf(behindConstants(field.init, source), MAP_TYPES));
  }
  const propName = staticPropertyName(expr, source);
  if (propName === null) return false;
  const val = objectPropertyValue(expr.object, propName, source);
  return val !== null && isCtorOf(behindConstants(val, source), MAP_TYPES);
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
  if (state !== null) {
    const msg = diagnoseCtStringMethod(method, state, arg, env.source);
    if (msg !== null) return msg;
  }
  if ((method === "includes" || method === "indexOf" || method === "lastIndexOf") && isCollectionReceiver(receiver, env.source)) {
    return diagnoseMembership(arg, env);
  }
  return null;
}

function diagnoseCtStringMethod(method: string, state: CtState, arg: Node, source: SourceCode): MessageId | null {
  if (isBoundaryCheck(arg, source)) return null;
  const text = staticText(arg, source);
  if (text !== null && STRING_SEMI_AFTER_TOKEN.test(text)) {
    if (!state.wsStripped && !state.stripped) return "rawComparison";
    return state.lowercased ? null : "caseSensitive";
  }
  if (method === "endsWith" && !(state.stripped && state.trimmedEnd) && isMediaTypeTarget(arg, source)) {
    return "rawComparison";
  }
  return !state.lowercased && isComparableTarget(arg, source) ? "caseSensitive" : null;
}

function diagnoseMembership(arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(arg, env);
  return state !== null && !isExactNormalized(state) ? stateMessage(state) : null;
}

function diagnoseRegexAgainst(regexNode: Node, arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(arg, env);
  return state === null ? null : diagnoseRegexState(state, regexNode, env.source);
}

function diagnoseMatchCall(receiver: Node, arg: Node, secondArg: Node | undefined, env: RuleEnv): MessageId | null {
  const state = getCtState(receiver, env);
  return state !== null ? diagnoseStringRegexState(state, arg, env.source) : diagnoseAssertMatch(arg, secondArg, env);
}

function diagnoseStringRegex(receiver: Node, arg: Node, env: RuleEnv): MessageId | null {
  const state = getCtState(receiver, env);
  return state === null ? null : diagnoseStringRegexState(state, arg, env.source);
}

function diagnoseStringRegexState(state: CtState, arg: Node, source: SourceCode): MessageId | null {
  if (isBoundaryCheck(arg, source)) return null;
  const reMsg = diagnoseRegexState(state, arg, source);
  if (reMsg !== null) return reMsg;
  if (state.lowercased) return null;
  const text = regexInfo(arg, source) === null ? staticText(arg, source) : null;
  return text !== null && ASCII_LETTER.test(text) ? "caseSensitive" : null;
}

function diagnoseRegexState(state: CtState, regexNode: Node, source: SourceCode): MessageId | null {
  if (isBoundaryCheck(regexNode, source)) return null;
  const info = regexInfo(regexNode, source);
  if (info === null) return null;
  if (!state.lowercased && isCaseSensitiveRegex(info)) return "caseSensitive";
  const stripped = info.pattern.replace(CHAR_CLASS_OR_ESCAPE, "");
  const hasBareSemi = !state.wsStripped && !hasOwsBeforeSemi(info.pattern) && LITERAL_SEMI_AFTER_TOKEN.test(stripped);
  const endTrimmed = info.pattern.replace(/\)+$/u, "");
  const anchoredStrict = !(state.stripped && isTrimmed(state)) && info.pattern.includes("/") && endTrimmed.endsWith("$") &&
    !info.pattern.includes(";") && !ANCHORED_WILDCARD_END.test(endTrimmed);
  return hasBareSemi || anchoredStrict ? "rawComparison" : null;
}

function diagnoseLocaleCompare(receiver: Node, arg: Node, optionsArg: Node | undefined, env: RuleEnv): MessageId | null {
  const state = getCtState(receiver, env);
  if (state === null || !isMediaTypeTarget(arg, env.source)) return null;
  const effective = isCaseInsensitiveLocaleOptions(optionsArg, env.source) ? { ...state, lowercased: true } : state;
  return isExactNormalized(effective) ? null : stateMessage(effective);
}

function isCaseInsensitiveLocaleOptions(node: Node | undefined, source: SourceCode): boolean {
  if (node === undefined || node.type === "SpreadElement") return false;
  const sensitivity = objectPropertyValue(node, "sensitivity", source);
  const val = staticText(sensitivity ?? undefined, source);
  return val === "accent" || val === "base";
}

function isTrimmed(state: CtState): boolean {
  return state.trimmedStart && state.trimmedEnd;
}

function isExactNormalized(state: CtState): boolean {
  return state.lowercased && state.stripped && isTrimmed(state);
}

function stateMessage(state: CtState): MessageId {
  return state.stripped && isTrimmed(state) ? "caseSensitive" : "rawComparison";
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
  if (expr.type === "CallExpression") {
    const callee = unwrapChain(expr.callee);
    return callee.type === "MemberExpression" && isGlobalObject(callee.object, source) && staticPropertyName(callee, source) === "values";
  }
  if (expr.type === "MemberExpression") return isCollectionMember(expr, source);
  if (expr.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(expr), expr.name);
  const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  if (def !== undefined) {
    if (hasCollectionType(def.name)) return true;
    if (hasStringType(def.name)) return false;
  }
  const decl = def?.node;
  if (decl?.type === "VariableDeclarator" && decl.id.type === "Identifier" && decl.init !== null) {
    const classified = classifyCollectionInit(decl.init, source);
    if (classified !== null) return classified;
  }
  return MEDIA_CONST_NAME.test(expr.name);
}

function isCollectionMember(expr: ESTree.MemberExpression, source: SourceCode): boolean {
  const field = classFieldInfo(expr, source);
  if (field !== null) {
    const byField = classifyFieldCollection(field, source);
    if (byField !== null) return byField;
  }
  const propName = staticPropertyName(expr, source);
  if (propName === null) return false;
  const val = objectPropertyValue(expr.object, propName, source);
  const byVal = val === null ? null : classifyCollectionInit(val, source);
  return byVal ?? COLLECTION_PROP_NAME.test(propName);
}

function classifyFieldCollection(field: FieldInfo, source: SourceCode): boolean | null {
  if (hasCollectionTypeAnnotation(field.typeAnnotation)) return true;
  if (hasStringTypeAnnotation(field.typeAnnotation)) return false;
  return field.init === null ? null : classifyCollectionInit(field.init, source);
}

function classifyCollectionInit(node: Node, source: SourceCode): boolean | null {
  const init = unwrapChain(node);
  if (init.type === "ArrayExpression" || isCtorOf(init, COLLECTION_TYPES)) return true;
  if (init.type === "TemplateLiteral" || staticText(init, source) !== null) return false;
  return null;
}

function hasCollectionType(id: Identifier): boolean {
  return hasCollectionTypeAnnotation((id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation);
}

function hasCollectionTypeAnnotation(ann: Node | undefined): boolean {
  const types = unwrapNullableTypes(ann);
  return types.length > 0 && types.every((node) => {
    const inner = node.type === "TSTypeOperator" && node.operator === "readonly" ? node.typeAnnotation : node;
    return inner !== undefined && (inner.type === "TSArrayType" || inner.type === "TSTupleType" || isTypeNameIn(inner, COLLECTION_TYPES));
  });
}

function hasStringType(id: Identifier): boolean {
  return hasStringTypeAnnotation((id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation);
}

function hasStringTypeAnnotation(ann: Node | undefined): boolean {
  const types = unwrapNullableTypes(ann);
  return types.length > 0 && types.every((t) =>
    t.type === "TSStringKeyword" || (t.type === "TSTypeReference" && t.typeName.type === "Identifier" && t.typeName.name === "String"),
  );
}

function getCtState(node: Node, env: RuleEnv): CtState | null {
  const cache = env.evalCache ?? (env.ignoreParams ? env.fnCtCache : env.ctCache);
  let expr = unwrapChain(node);
  const trail: CacheKey[] = [];
  const seen = new Set<CacheKey>();
  while (expr.type === "Identifier") {
    const cached = cache.values.get(expr);
    if (cached !== undefined) return fillCtCache(trail, cached, cache.values);
    const hit = checkTruncatedHit(expr, cache, env);
    if (hit !== null) return markTrailTruncated(trail, hit, cache, env);
    if (seen.has(expr)) return fillCtCache(trail, null, cache.values);
    seen.add(expr);
    trail.push(expr);
    const step = stepIdentifier(expr, env, cache, trail, seen);
    if (step.kind === "truncated") return markTrailTruncated(trail, step.truncKind, cache, env);
    if (step.kind === "done") return fillCtCache(trail, step.state, cache.values);
    expr = step.next;
  }
  return evalExprCtState(expr, trail, cache, env);
}

function evalExprCtState(expr: Node, trail: readonly CacheKey[], cache: CtCache, env: RuleEnv): CtState | null {
  const cached = cache.values.get(expr);
  if (cached !== undefined) return fillCtCache(trail, cached, cache.values);
  const hit = checkTruncatedHit(expr, cache, env);
  if (hit !== null) return markTrailTruncated(trail, hit, cache, env);
  if (env.exprDepth >= MAX_EXPR_DEPTH) {
    env.exprTruncated = true;
    recordTruncDepth(cache.exprTrunc, expr, trail, env.exprDepth);
    return null;
  }
  const entryExprDepth = env.exprDepth;
  const entryHelperDepth = env.helperDepth;
  const prevExprTrunc = env.exprTruncated;
  const prevHelperTrunc = env.helperTruncated;
  env.exprTruncated = false;
  env.helperTruncated = false;
  cache.values.set(expr, null);
  env.exprDepth++;
  let result: CtState | null = null;
  let didExprTrunc = false;
  let didHelperTrunc = false;
  try {
    result = computeExprCtState(expr, env);
    didExprTrunc = env.exprTruncated;
    didHelperTrunc = env.helperTruncated;
  } finally {
    env.exprDepth--;
    env.exprTruncated = prevExprTrunc || didExprTrunc;
    env.helperTruncated = prevHelperTrunc || didHelperTrunc;
  }
  if (didExprTrunc || didHelperTrunc) {
    cache.values.delete(expr);
    if (didExprTrunc) recordTruncDepth(cache.exprTrunc, expr, trail, entryExprDepth);
    if (didHelperTrunc) recordTruncDepth(cache.helperTrunc, expr, trail, entryHelperDepth);
    return result;
  }
  cache.values.set(expr, result);
  return fillCtCache(trail, result, cache.values);
}

function fillCtCache(trail: readonly CacheKey[], result: CtState | null, cache: Map<CacheKey, CtState | null>): CtState | null {
  for (const item of trail) cache.set(item, result);
  return result;
}

function stepIdentifier(
  id: Identifier, env: RuleEnv, cache: CtCache, trail: CacheKey[], seen: Set<CacheKey>,
): IdStep {
  const variable = findVariable(env.source.getScope(id), id.name);
  if (variable === null || !stableValueBinding(variable)) return { kind: "done", state: null };
  const varHit = cache.values.get(variable);
  if (varHit !== undefined) return { kind: "done", state: varHit };
  const truncKind = checkTruncatedHit(variable, cache, env);
  if (truncKind !== null) return { kind: "truncated", truncKind };
  if (seen.has(variable)) return { kind: "done", state: null };
  seen.add(variable);
  trail.push(variable);
  if (env.callParams !== null) {
    const bound = env.callParams.get(variable);
    if (bound !== undefined) return { kind: "done", state: bound };
  } else if (!env.ignoreParams) {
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
    case "ObjectPattern": return stepObjectPatternBinding(decl.id, decl.init, def.name, env);
    default: return { kind: "done", state: null };
  }
}

function stepObjectPatternBinding(
  pattern: ESTree.ObjectPattern, init: Node, target: Identifier, env: RuleEnv,
): IdStep {
  const propName = boundPropName(pattern, target, env.source);
  if (propName === null) return { kind: "done", state: null };
  if (propName.toLowerCase() === "content-type" && isHeadersBag(init, env)) return { kind: "done", state: RAW_STATE };
  const val = objectPropertyValue(init, propName, env.source);
  return val !== null && !hasObjectMutationOrEscape(init, env)
    ? { kind: "next", next: unwrapChain(val) } : { kind: "done", state: null };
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
  if (expr.computed) {
    const index = staticValue(behindConstants(expr.property, env.source))?.value;
    if (index === 0) {
      const split = isSplitOnSemicolon(expr.object, env);
      if (split !== null) return split;
    }
    if (index === 1 && isHeadersFindContentType(expr.object, env)) return RAW_STATE;
    if (index === 0 || index === 1) {
      const captured = matchCaptureState(expr.object, index, env);
      if (captured !== null) return captured;
    }
  }
  const propName = staticPropertyName(expr, env.source);
  if (propName === null) return null;
  const val = objectPropertyValue(expr.object, propName, env.source);
  return val !== null && !hasObjectMutationOrEscape(expr.object, env) ? getCtState(val, env) : null;
}

function isHeadersFindContentType(node: Node, env: RuleEnv): boolean {
  const call = behindConstants(node, env.source);
  if (call.type !== "CallExpression") return false;
  const callee = unwrapChain(call.callee);
  return callee.type === "MemberExpression" && staticPropertyName(callee, env.source) === "find" &&
    isHeadersTupleCollection(callee.object, env) && isContentTypeEntryPredicate(call.arguments[0], env.source);
}

function isHeadersTupleCollection(node: Node, env: RuleEnv, depth = 0): boolean {
  if (depth >= MAX_HELPER_DEPTH) return false;
  const expr = behindConstants(node, env.source);
  if (isHeadersBag(expr, env)) return true;
  if (expr.type === "ArrayExpression") {
    return expr.elements.length === 1 && expr.elements[0]?.type === "SpreadElement" && isHeadersBag(expr.elements[0].argument, env);
  }
  if (expr.type !== "CallExpression") return false;
  const callee = unwrapChain(expr.callee);
  if (callee.type !== "MemberExpression") return false;
  const method = staticPropertyName(callee, env.source);
  const arg0 = expr.arguments[0];
  if (method === "entries") return (isGlobalObject(callee.object, env.source) && arg0 !== undefined && arg0.type !== "SpreadElement" && isHeadersBag(arg0, env)) || isHeadersBag(callee.object, env);
  if (method === "from" && arg0 !== undefined && arg0.type !== "SpreadElement") {
    const recv = unwrapChain(callee.object);
    return recv.type === "Identifier" && recv.name === "Array" && isUnshadowedGlobal(env.source, recv) && isHeadersTupleCollection(arg0, env, depth + 1);
  }
  return false;
}

function isContentTypeEntryPredicate(cb: Node | undefined, source: SourceCode): boolean {
  if (cb === undefined || cb.type === "SpreadElement") return false;
  const fn = stableFunction(source, cb);
  const firstParam = fn?.params[0];
  if (fn === null || firstParam === undefined || fn.body === null) return false;
  const key = entryPredicateParam(firstParam);
  if (key === null) return false;
  const ret = predicateReturnExpr(fn.body);
  if (ret?.type !== "BinaryExpression" || (ret.operator !== "===" && ret.operator !== "==")) return false;
  const leftIsCt = staticText(ret.left, source)?.toLowerCase() === "content-type";
  const rightIsCt = staticText(ret.right, source)?.toLowerCase() === "content-type";
  if (leftIsCt === rightIsCt) return false;
  return matchesKeyExpr(leftIsCt ? ret.right : ret.left, key.name, key.isTuple, source);
}

function entryPredicateParam(param: Node): { readonly name: string; readonly isTuple: boolean } | null {
  if (param.type === "Identifier") return { name: param.name, isTuple: true };
  if (param.type !== "ArrayPattern") return null;
  const first = param.elements[0];
  const id = first?.type === "Identifier" ? first : first?.type === "AssignmentPattern" && first.left.type === "Identifier" ? first.left : null;
  return id === null ? null : { name: id.name, isTuple: false };
}

function predicateReturnExpr(body: Node): Node | null {
  if (body.type !== "BlockStatement") return unwrapChain(body);
  const last = body.body.at(-1);
  return body.body.length === 1 && last?.type === "ReturnStatement" && last.argument !== null ? unwrapChain(last.argument) : null;
}

function matchesKeyExpr(node: Node, paramName: string, isTuple: boolean, source: SourceCode): boolean {
  let cur = unwrapChain(node);
  for (let i = 0; i < 4 && cur.type === "CallExpression"; i++) {
    const callee = unwrapChain(cur.callee);
    const m = callee.type === "MemberExpression" ? staticPropertyName(callee, source) : null;
    if (callee.type !== "MemberExpression" || m === null || (!CASE_FOLD_METHODS.has(m) && !TRIM_METHODS.has(m))) break;
    cur = unwrapChain(callee.object);
  }
  if (!isTuple) return cur.type === "Identifier" && cur.name === paramName;
  if (cur.type !== "MemberExpression" || !cur.computed) return false;
  const obj = unwrapChain(cur.object);
  return obj.type === "Identifier" && obj.name === paramName && isZeroArg(cur.property, source);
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
  const stripsSpace = STRIPS_SPACE_RE.test(re.pattern);
  return { ...base, stripped: true, trimmedStart: base.trimmedStart || stripsSpace, trimmedEnd: stripsSpace };
}

function callCtState(expr: ESTree.CallExpression, env: RuleEnv): CtState | null {
  if (isContentTypeRead(expr, env)) return RAW_STATE;
  const callee = unwrapChain(expr.callee);
  if (callee.type === "Identifier") return identifierCallState(callee, expr.arguments, env);
  const method = callee.type === "MemberExpression" ? staticPropertyName(callee, env.source) : null;
  if (callee.type !== "MemberExpression" || method === null) return null;
  if ((method === "at" && isZeroArg(expr.arguments[0], env.source)) || (method === "shift" && expr.arguments.length === 0)) {
    const split = isSplitOnSemicolon(callee.object, env);
    if (split !== null) return split;
  }
  if (method === "at" && isOneArg(expr.arguments[0], env.source) && isHeadersFindContentType(callee.object, env)) return RAW_STATE;
  const base = getCtState(callee.object, env);
  return base === null ? null : transformCtState(base, method, expr.arguments, env);
}

function identifierCallState(callee: Identifier, args: readonly Node[], env: RuleEnv): CtState | null {
  const firstArg = args[0];
  if (callee.name === "String" && isUnshadowedGlobal(env.source, callee) && firstArg !== undefined && firstArg.type !== "SpreadElement") {
    return getCtState(firstArg, env);
  }
  const fn = stableFunction(env.source, callee);
  if (fn === null) return null;
  if (env.helperDepth >= MAX_HELPER_DEPTH || env.activeFns.has(fn) || fn.body === null) {
    if (env.helperDepth >= MAX_HELPER_DEPTH) env.helperTruncated = true;
    return null;
  }
  const bound = bindCallArgStates(fn, args, env);
  return bound.map.size > 0 ? evalFunctionWithArgs(fn, bound.map, bound.key, env) : functionCtState(fn, env);
}

function bindCallArgStates(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression, args: readonly Node[], env: RuleEnv,
): { readonly map: Map<TsVariable, CtState>; readonly key: string } {
  const map = new Map<TsVariable, CtState>();
  const parts: string[] = [];
  const offset = thisParamOffset(fn);
  for (let i = 0; i < args.length && i + offset < fn.params.length; i++) {
    const arg = args[i];
    if (arg === undefined || arg.type === "SpreadElement") break;
    const variable = stableParamVariable(fn.params[i + offset], env.source);
    if (variable === null) continue;
    const state = getCtState(arg, env);
    if (state !== null) {
      map.set(variable, state);
      parts.push(`${i}:${encodeCtState(state)}`);
    }
  }
  return { map, key: parts.join(",") };
}

function encodeCtState(state: CtState): number {
  return (state.lowercased ? 1 : 0) | (state.stripped ? 2 : 0) | (state.trimmedStart ? 4 : 0) |
    (state.trimmedEnd ? 8 : 0) | (state.wsStripped ? 16 : 0);
}

function evalFunctionWithArgs(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression, bound: Map<TsVariable, CtState>, argKey: string, env: RuleEnv,
): CtState | null {
  let fnCache = env.fnArgsCache.get(fn);
  if (fnCache === undefined) {
    fnCache = createCtCache();
    env.fnArgsCache.set(fn, fnCache);
  }
  const cached = fnCache.values.get(argKey);
  if (cached !== undefined) return cached;
  if (checkTruncatedHit(argKey, fnCache, env) !== null) return null;
  const entryExprDepth = env.exprDepth;
  const entryHelperDepth = env.helperDepth;
  const prevCallParams = env.callParams;
  const prevEvalCache = env.evalCache;
  const prevIgnore = env.ignoreParams;
  const prevExprTrunc = env.exprTruncated;
  const prevHelperTrunc = env.helperTruncated;
  env.callParams = bound;
  env.evalCache = createCtCache();
  env.ignoreParams = true;
  env.exprTruncated = false;
  env.helperTruncated = false;
  env.activeFns.add(fn);
  env.helperDepth++;
  let result: CtState | null = null;
  let didExprTrunc = false;
  let didHelperTrunc = false;
  try {
    result = fn.body !== null && fn.body.type !== "BlockStatement" ? getCtState(fn.body, env) : fn.body !== null ? blockReturnCtState(fn.body, env) : null;
    didExprTrunc = env.exprTruncated;
    didHelperTrunc = env.helperTruncated;
  } finally {
    env.callParams = prevCallParams;
    env.evalCache = prevEvalCache;
    env.ignoreParams = prevIgnore;
    env.exprTruncated = prevExprTrunc || didExprTrunc;
    env.helperTruncated = prevHelperTrunc || didHelperTrunc;
    env.helperDepth--;
    env.activeFns.delete(fn);
  }
  if (didExprTrunc || didHelperTrunc) {
    if (didExprTrunc) recordMinDepth(fnCache.exprTrunc, argKey, entryExprDepth);
    if (didHelperTrunc) recordMinDepth(fnCache.helperTrunc, argKey, entryHelperDepth);
    return result;
  }
  fnCache.values.set(argKey, result);
  return result;
}

function functionCtState(fn: ESTree.Function | ESTree.ArrowFunctionExpression, env: RuleEnv): CtState | null {
  const cached = env.fnCtCache.values.get(fn);
  if (cached !== undefined) return cached;
  if (checkTruncatedHit(fn, env.fnCtCache, env) !== null) return null;
  const entryExprDepth = env.exprDepth;
  const entryHelperDepth = env.helperDepth;
  const prevIgnore = env.ignoreParams;
  const prevCallParams = env.callParams;
  const prevEvalCache = env.evalCache;
  const prevExprTrunc = env.exprTruncated;
  const prevHelperTrunc = env.helperTruncated;
  env.activeFns.add(fn);
  env.helperDepth++;
  env.ignoreParams = true;
  env.callParams = null;
  env.evalCache = null;
  env.exprTruncated = false;
  env.helperTruncated = false;
  let result: CtState | null = null;
  let didExprTrunc = false;
  let didHelperTrunc = false;
  try {
    result = fn.body !== null && fn.body.type !== "BlockStatement" ? getCtState(fn.body, env) : fn.body !== null ? blockReturnCtState(fn.body, env) : null;
    didExprTrunc = env.exprTruncated;
    didHelperTrunc = env.helperTruncated;
  } finally {
    env.ignoreParams = prevIgnore;
    env.callParams = prevCallParams;
    env.evalCache = prevEvalCache;
    env.exprTruncated = prevExprTrunc || didExprTrunc;
    env.helperTruncated = prevHelperTrunc || didHelperTrunc;
    env.helperDepth--;
    env.activeFns.delete(fn);
  }
  if (didExprTrunc || didHelperTrunc) {
    if (didExprTrunc) recordMinDepth(env.fnCtCache.exprTrunc, fn, entryExprDepth);
    if (didHelperTrunc) recordMinDepth(env.fnCtCache.helperTrunc, fn, entryHelperDepth);
    return result;
  }
  env.fnCtCache.values.set(fn, result);
  return result;
}

function blockReturnCtState(body: ESTree.BlockStatement, env: RuleEnv): CtState | null {
  const entries: { readonly stmt: ESTree.ReturnStatement; readonly state: CtState }[] = [];
  contains(body, (node) => {
    if (node.type === "ReturnStatement" && node.argument !== null && !isFalsyNullishGuardReturn(node, body, env.source)) {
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

function isFalsyNullishGuardReturn(stmt: ESTree.ReturnStatement, stop: Node, source: SourceCode): boolean {
  const arg = stmt.argument === null ? null : unwrapChain(stmt.argument);
  if (arg?.type !== "Identifier") return false;
  const target = findVariable(source.getScope(arg), arg.name);
  if (target === null) return false;
  let prev: Node = stmt;
  for (let cur: Node | null = parentOf(stmt); cur !== null; cur = parentOf(cur)) {
    if (cur.type === "IfStatement" && (
      (cur.consequent === prev && isFalsyNullishTest(cur.test, target, source)) ||
      (cur.alternate === prev && matchesVariable(cur.test, target, source))
    )) return true;
    if (cur === stop) break;
    prev = cur;
  }
  return false;
}

function isFalsyNullishTest(node: Node, target: TsVariable, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  if (expr.type === "UnaryExpression" && expr.operator === "!") return matchesVariable(expr.argument, target, source);
  if (expr.type === "BinaryExpression" && (expr.operator === "===" || expr.operator === "==")) {
    return (matchesVariable(expr.left, target, source) && isNullishOrEmpty(expr.right, source)) ||
      (matchesVariable(expr.right, target, source) && isNullishOrEmpty(expr.left, source));
  }
  if (expr.type === "LogicalExpression") {
    return expr.operator === "&&"
      ? isFalsyNullishTest(expr.left, target, source) || isFalsyNullishTest(expr.right, target, source)
      : expr.operator === "||" && isFalsyNullishTest(expr.left, target, source) && isFalsyNullishTest(expr.right, target, source);
  }
  return false;
}

function matchesVariable(node: Node, target: TsVariable, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  return expr.type === "Identifier" && findVariable(source.getScope(expr), expr.name) === target;
}

function isNullishOrEmpty(node: Node, source: SourceCode): boolean {
  return isNullish(node) || staticText(node, source) === "";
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
  if (method === "toString" && args.length === 0) return base;
  if (CASE_FOLD_METHODS.has(method)) return { ...base, lowercased: true };
  if (method === "trim") return { ...base, trimmedStart: true, trimmedEnd: true };
  if (TRIM_START_METHODS.has(method)) return { ...base, trimmedStart: true };
  if (TRIM_END_METHODS.has(method)) return { ...base, trimmedEnd: true };
  if (SLICE_METHODS.has(method)) return sliceCtState(base, args, env);
  if (method === "replace" || method === "replaceAll") return replaceCtState(base, args[0], args[1], env.source);
  return null;
}

function sliceCtState(base: CtState, args: readonly Node[], env: RuleEnv): CtState | null {
  if (args.length === 0 || (args.length === 1 && isZeroArg(args[0], env.source))) return base;
  if (!isZeroArg(args[0], env.source) || args.length < 2) return null;
  const cut = delimiterIndexKind(args[1], env);
  if (cut === "semi") return { ...base, stripped: true, trimmedEnd: false };
  return cut === "slash" ? null : base;
}

function replaceCtState(base: CtState, searchArg: Node | undefined, repArg: Node | undefined, source: SourceCode): CtState | null {
  const rep = staticText(repArg, source);
  if (staticText(searchArg, source) === "" && rep === "") return base;
  const re = regexInfo(searchArg, source);
  if (re === null || rep === null) return null;
  if (rep === "$1" && CAPTURE_NO_SEMI_RE.test(re.pattern)) {
    return {
      ...base,
      stripped: true,
      trimmedStart: base.trimmedStart || LEADING_OWS_RE.test(re.pattern),
      trimmedEnd: CAPTURE_NO_SEMI_OR_WS_RE.test(re.pattern),
    };
  }
  if (rep !== "") return null;
  if (STRIP_SEMI_RE.test(re.pattern) && !hasUnescapedLetters(re.pattern)) {
    const consumesWs = hasOwsBeforeSemi(re.pattern);
    const trimsBoth = consumesWs && re.flags.includes("g") && LEADING_OWS_RE.test(re.pattern);
    return { ...base, stripped: true, trimmedStart: base.trimmedStart || trimsBoth, trimmedEnd: trimsBoth || (consumesWs && base.trimmedEnd) };
  }
  if (re.pattern.includes(";")) return base;
  return whitespaceReplaceState(base, re);
}

function whitespaceReplaceState(base: CtState, re: RegexInfo): CtState | null {
  if (hasUnescapedLetters(re.pattern) || !OWS_CLASS_RE.test(re.pattern)) return null;
  const hasStart = re.pattern.includes("^");
  const hasEnd = re.pattern.includes("$");
  if (!hasStart && !hasEnd) return re.flags.includes("g") ? { ...base, trimmedStart: true, trimmedEnd: true, wsStripped: true } : base;
  if (hasStart && hasEnd) return re.flags.includes("g") ? { ...base, trimmedStart: true, trimmedEnd: true } : base;
  return hasStart ? { ...base, trimmedStart: true } : { ...base, trimmedEnd: true };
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
  if (sepText !== ";" && !validRe) return { ...base, stripped: false, trimmedEnd: false };
  const consumesWs = validRe && hasOwsBeforeSemi(sepRe.pattern);
  return { ...base, stripped: true, trimmedEnd: consumesWs ? base.trimmedEnd : false };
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
  const init = stableLocalInitializer(source, id);
  return init === null ? { kind: "done", result: null } : { kind: "next", next: unwrapChain(init) };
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
    const init = stableLocalInitializer(env.source, expr);
    if (init === null) return { node: null };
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
  if (method === "getHeader") return !isNonHeaderReceiver(recv, env.source);
  const reqName = recv.type === "Identifier" ? recv.name : recv.type === "MemberExpression" ? staticPropertyName(recv, env.source) : null;
  if (method === "get") return isHeadersBag(recv, env) || (reqName !== null && REQUEST_NAME.test(reqName) && !isNonHeaderReceiver(recv, env.source));
  return method === "header" && reqName !== null && REQUEST_NAME.test(reqName);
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
  if (def === undefined || hasTypeIn(def.name, NON_HEADER_TYPES)) return { kind: "done", result: false };
  if (hasTypeIn(def.name, HEADER_TYPES)) return { kind: "done", result: true };
  if (decl?.type === "VariableDeclarator" && decl.init !== null && decl.range[1] < expr.range[0]) {
    if (decl.id.type === "Identifier") return { kind: "next", next: unwrapChain(decl.init) };
    if (decl.id.type === "ObjectPattern") return { kind: "done", result: boundPropName(decl.id, def.name, env.source) === "headers" };
  }
  return { kind: "done", result: def.type === "Parameter" && destructuredPropName(def.name, env.source) === "headers" };
}

function isNonIdHeadersBag(expr: Node, source: SourceCode): boolean {
  const inner = expr.type === "AwaitExpression" ? unwrapChain(expr.argument) : expr;
  if (inner.type === "CallExpression") {
    const callee = unwrapChain(inner.callee);
    return callee.type === "Identifier" && callee.name === "headers";
  }
  if (inner.type === "NewExpression") {
    const callee = unwrapChain(inner.callee);
    return callee.type === "Identifier" && callee.name === "Headers" && isUnshadowedGlobal(source, callee);
  }
  if (inner.type !== "MemberExpression" || staticPropertyName(inner, source) !== "headers") return false;
  const val = objectPropertyValue(inner.object, "headers", source);
  return val === null || !isCtorOf(behindConstants(val, source), NON_HEADER_TYPES);
}

function isNonHeaderReceiver(recv: Node, source: SourceCode): boolean {
  if (isCtorOf(recv, NON_HEADER_TYPES)) return true;
  if (recv.type !== "Identifier") return false;
  const variable = findVariable(source.getScope(recv), recv.name);
  const def = variable?.defs.length === 1 && stableValueBinding(variable) ? variable.defs[0] : undefined;
  return (def !== undefined && hasTypeIn(def.name, NON_HEADER_TYPES)) || isConstructedNonHeader(def?.node, source);
}

function isConstructedNonHeader(decl: Node | undefined, source: SourceCode): boolean {
  return decl?.type === "VariableDeclarator" && decl.id.type === "Identifier" && decl.init !== null && isCtorOf(behindConstants(decl.init, source), NON_HEADER_TYPES);
}

function destructuredPropName(id: Identifier, source: SourceCode): string | null {
  const parent = parentOf(id);
  const prop = parent?.type === "AssignmentPattern" && parent.left === id ? parentOf(parent) : parent;
  return prop?.type === "Property" && parentOf(prop)?.type === "ObjectPattern"
    ? staticPropertyName(prop as ObjectPropertyNode, source) : null;
}

function classFieldInfo(member: ESTree.MemberExpression, source: SourceCode): FieldInfo | null {
  if (unwrapChain(member.object).type !== "ThisExpression") return null;
  const isPrivate = !member.computed && member.property.type === "PrivateIdentifier";
  const name = isPrivate ? (member.property as ESTree.PrivateIdentifier).name : staticPropertyName(member, source);
  if (name === null) return null;
  for (let cur = parentOf(member); cur !== null; cur = parentOf(cur)) {
    if (cur.type === "ClassDeclaration" || cur.type === "ClassExpression") {
      return findClassMemberInfo(cur.body.body, name, isPrivate, source);
    }
  }
  return null;
}

function findClassMemberInfo(elements: readonly Node[], name: string, isPrivate: boolean, source: SourceCode): FieldInfo | null {
  for (const el of elements) {
    if (el.type === "PropertyDefinition") {
      const match = isPrivate
        ? el.key.type === "PrivateIdentifier" && el.key.name === name
        : (getPropertyName(el) ?? (el.computed ? scopedStaticString(el.key, source) : null)) === name;
      if (match) return { typeAnnotation: (el as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation, init: el.value };
    } else if (!isPrivate && el.type === "MethodDefinition" && el.kind === "constructor" && el.value.type === "FunctionExpression") {
      const ctorMatch = findCtorParamProp(el.value.params, name);
      if (ctorMatch !== null) return ctorMatch;
    }
  }
  return null;
}

function findCtorParamProp(params: readonly Node[], name: string): FieldInfo | null {
  for (const param of params) {
    if (param.type !== "TSParameterProperty") continue;
    const inner = param.parameter;
    const id = inner.type === "Identifier" ? inner : inner.type === "AssignmentPattern" && inner.left.type === "Identifier" ? inner.left : null;
    if (id !== null && id.name === name) {
      return {
        typeAnnotation: (id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation,
        init: inner.type === "AssignmentPattern" ? inner.right : null,
      };
    }
  }
  return null;
}

function objectPropertyValue(objectNode: Node, propName: string, source: SourceCode): Node | null {
  const owner = behindConstants(objectNode, source);
  if (owner.type !== "ObjectExpression") return null;
  let value: Node | null = null;
  for (const prop of owner.properties) {
    if (prop.type === "SpreadElement") value = null;
    else if (prop.type === "Property" && staticPropertyName(prop, source) === propName) value = prop.value;
  }
  return value;
}

function hasObjectMutationOrEscape(objectNode: Node, env: RuleEnv): boolean {
  let cur = unwrapChain(objectNode);
  for (let depth = 0; cur.type === "Identifier" && depth < 8; depth++) {
    const variable = findVariable(env.source.getScope(cur), cur.name);
    if (variable === null || !stableValueBinding(variable)) return true;
    const escaped = isVariableMutatedOrEscaped(variable, env.mutatedObjCache);
    if (escaped) return true;
    const init = stableLocalInitializer(env.source, cur);
    if (init === null) break;
    cur = unwrapChain(init);
  }
  return false;
}

function isVariableMutatedOrEscaped(variable: TsVariable, cache: Map<TsVariable, boolean>): boolean {
  const cached = cache.get(variable);
  if (cached !== undefined) return cached;
  const escaped = variable.references.some((ref) => !isPureObjectReadRef(ref));
  cache.set(variable, escaped);
  return escaped;
}

function isPureObjectReadRef(ref: { readonly init?: boolean; readonly isTypeReference: boolean; readonly isValueReference: boolean; readonly identifier: Node }): boolean {
  if (ref.init === true || (ref.isTypeReference && !ref.isValueReference)) return true;
  const use = outerExpression(ref.identifier);
  const parent = parentOf(use);
  if (parent === null) return false;
  if (parent.type === "MemberExpression" && parent.object === use) {
    if (writtenMember(parent)) return false;
    const outer = outerExpression(parent);
    const grand = parentOf(outer);
    const callOwner = grand?.type === "ChainExpression" ? parentOf(grand) : grand;
    const callTarget = grand?.type === "ChainExpression" ? grand : outer;
    return !(callOwner?.type === "CallExpression" && callOwner.callee === callTarget);
  }
  return parent.type === "VariableDeclarator" && parent.init === use && parent.id.type === "ObjectPattern";
}

function isGlobalObject(node: Node, source: SourceCode): boolean {
  const expr = unwrapChain(node);
  return expr.type === "Identifier" && expr.name === "Object" && isUnshadowedGlobal(source, expr);
}

function thisParamOffset(fn: ESTree.Function | ESTree.ArrowFunctionExpression): number {
  return fn.params[0]?.type === "Identifier" && fn.params[0].name === "this" ? 1 : 0;
}

function stableParamVariable(param: Node | undefined, source: SourceCode): TsVariable | null {
  const id = param?.type === "Identifier" ? param : param?.type === "AssignmentPattern" && param.left.type === "Identifier" ? param.left : null;
  if (id === null) return null;
  const variable = findVariable(source.getScope(id), id.name);
  return variable !== null && stableValueBinding(variable) ? variable : null;
}

function stableLocalInitializer(source: SourceCode, id: Identifier): Node | null {
  const variable = findVariable(source.getScope(id), id.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const decl = variable.defs[0]?.node;
  return decl?.type === "VariableDeclarator" && decl.id.type === "Identifier" && decl.init !== null && decl.range[1] < id.range[0]
    ? decl.init : null;
}

function isCtorOf(node: Node, names: ReadonlySet<string>): boolean {
  const init = unwrapChain(node);
  const ctor = init.type === "NewExpression" ? unwrapChain(init.callee) : null;
  return ctor?.type === "Identifier" && names.has(ctor.name);
}

function hasTypeIn(id: Identifier, names: ReadonlySet<string>): boolean {
  return hasTypeAnnotationIn((id as { typeAnnotation?: { typeAnnotation?: Node } }).typeAnnotation?.typeAnnotation, names);
}

function hasTypeAnnotationIn(ann: Node | undefined, names: ReadonlySet<string>): boolean {
  const types = unwrapNullableTypes(ann);
  return types.length > 0 && types.every((t) => isTypeNameIn(t, names));
}

function unwrapNullableTypes(ann: Node | undefined): readonly Node[] {
  if (ann === undefined) return [];
  if (ann.type === "TSParenthesizedType") return unwrapNullableTypes(ann.typeAnnotation);
  if (ann.type === "TSUnionType") {
    return ann.types.flatMap((t) =>
      t.type === "TSNullKeyword" || t.type === "TSUndefinedKeyword" || t.type === "TSVoidKeyword" ? [] : unwrapNullableTypes(t),
    );
  }
  return [ann];
}

function isTypeNameIn(node: Node, names: ReadonlySet<string>): boolean {
  if (node.type !== "TSTypeReference") return false;
  switch (node.typeName.type) {
    case "Identifier": return names.has(node.typeName.name);
    case "TSQualifiedName": return names.has(node.typeName.right.name);
    case "ThisExpression": return false;
  }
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
    trimmedStart: a.trimmedStart && b.trimmedStart,
    trimmedEnd: a.trimmedEnd && b.trimmedEnd,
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

function isOneArg(node: Node | undefined, source: SourceCode): boolean {
  return node !== undefined && node.type !== "SpreadElement" && staticValue(behindConstants(node, source))?.value === 1;
}

function hasOwsBeforeSemi(pattern: string): boolean {
  for (let i = 0; i < pattern.length; i++) {
    const ch = pattern[i];
    if (ch === "\\") {
      if (pattern[i + 1] === "s" && isQuantifiedSemi(pattern, i + 2)) return true;
      i++;
    } else if (ch === "[") {
      const end = scanCharClassEnd(pattern, i + 1);
      if (end < pattern.length && hasOwsCharClass(pattern.slice(i + 1, end)) && isQuantifiedSemi(pattern, end + 1)) return true;
      i = end;
    }
  }
  return false;
}

function isQuantifiedSemi(pattern: string, index: number): boolean {
  const q = pattern[index];
  if (q !== "*" && q !== "+") return false;
  let next = index + 1;
  if (pattern[next] === "?") next++;
  while (next < pattern.length) {
    if (pattern[next] === ")") {
      next++;
      if (pattern[next] === "?" || pattern[next] === "*") next++;
    } else if (pattern.startsWith("(?:", next)) {
      next += 3;
    } else if (pattern[next] === "(" && pattern[next + 1] !== "?") {
      next++;
    } else {
      break;
    }
  }
  return pattern[next] === ";";
}

function createCtCache(): CtCache {
  return { values: new Map(), exprTrunc: new Map(), helperTrunc: new Map() };
}

function clearCtCache(cache: CtCache): void {
  cache.values.clear();
  cache.exprTrunc.clear();
  cache.helperTrunc.clear();
}

function checkTruncatedHit(key: CacheKey, cache: CtCache, env: RuleEnv): TruncKind | null {
  const et = cache.exprTrunc.get(key);
  if (et !== undefined && et <= env.exprDepth) {
    env.exprTruncated = true;
    return "expr";
  }
  const ht = cache.helperTrunc.get(key);
  if (ht !== undefined && ht <= env.helperDepth) {
    env.helperTruncated = true;
    return "helper";
  }
  return null;
}

function markTrailTruncated(trail: readonly CacheKey[], kind: TruncKind, cache: CtCache, env: RuleEnv): null {
  if (kind === "expr") recordTruncDepth(cache.exprTrunc, null, trail, env.exprDepth);
  else recordTruncDepth(cache.helperTrunc, null, trail, env.helperDepth);
  return null;
}

function recordTruncDepth(map: Map<CacheKey, number>, expr: Node | null, trail: readonly CacheKey[], depth: number): void {
  if (expr !== null) recordMinDepth(map, expr, depth);
  for (const item of trail) recordMinDepth(map, item, depth);
}

function recordMinDepth(map: Map<CacheKey, number>, key: CacheKey, depth: number): void {
  const prev = map.get(key);
  if (prev === undefined || depth < prev) map.set(key, depth);
}

function hasOwsCharClass(body: string): boolean {
  return body.includes(" ") || body.includes("\t") || body.includes("\\t") || body.includes("\\s");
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
  NAMED_GROUP_RE.lastIndex = openIndex;
  const named = NAMED_GROUP_RE.exec(pattern);
  if (named !== null) { ciStack.push(curCI); return openIndex + named[0].length - 1; }
  INLINE_MODIFIER_RE.lastIndex = openIndex;
  const mod = INLINE_MODIFIER_RE.exec(pattern);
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
        "HTTP `Content-Type` headers can include optional whitespace and parameters such as `; charset=utf-8`. Extract, trim, and lowercase the media type first (`contentType.split(\";\", 1)[0]?.trim().toLowerCase()`), or match with a case-insensitive regular expression allowing optional whitespace before `;` (e.g. `/^\\s*application\\/json\\s*(?:;|$)/i`).",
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
          source: context.sourceCode, ctCache: createCtCache(), fnCtCache: createCtCache(), fnArgsCache: new Map(),
          bagCache: new Map(), semiCache: new Map(), delimIndexCache: new Map(), mutatedObjCache: new Map(),
          paramStates: new Map(), activeFns: new Set(), callParams: null, evalCache: null,
          helperDepth: 0, exprDepth: 0, ignoreParams: false, exprTruncated: false, helperTruncated: false,
        };
        calls = [];
        binaries = [];
        switches = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return /header|content-type/iu.test(context.sourceCode.text) && !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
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
