/** @fileoverview prefer-intl-list-format — hand-joined English lists that slice off the last item instead of using `Intl.ListFormat`. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, tsVariable, type TsVariable } from "../types.js";
import { contains, forEachAstChild, isFunction, isWrittenOrDeleted, outerExpression, parentOf, rootIdentifier, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { sameTokens } from "../utils/same-tokens.js";
import { enclosingFunction, localValue, stableFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, scopedStaticString, staticValue } from "../utils/static-string.js";

const NAME = "prefer-intl-list-format";
const MAX_ALIASES = 4;
const IDENTIFIER_RE = /^[A-Za-z_$][\w$]*$/u;

interface Connector {
  readonly locale: "en-GB" | "en-US";
  readonly type: "conjunction" | "disjunction";
}

interface HeadMatch {
  readonly array: Node;
  readonly projection: readonly string[];
  readonly coerced: boolean;
}

interface TailMatch {
  readonly array: Node;
  readonly coerced: boolean;
}

interface MutationWindow {
  readonly after: number;
  readonly before: number;
  readonly unboundedAfter: boolean;
}

interface HelperSignature {
  readonly arrayIndex: number;
  readonly sepIndex: number;
  readonly conjIndex: number;
  readonly conjPrefix: string;
  readonly conjSuffix: string;
  readonly coerced: boolean;
}

interface ReportContext {
  readonly sourceCode: SourceCode;
  report: (descriptor: {
    readonly node: Node;
    readonly messageId: "handJoined" | "handJoinedCoerced";
    readonly data: Readonly<Record<string, string>>;
  }) => void;
}

const CONNECTORS: ReadonlyMap<string, Connector> = new Map([
  [" and ", { locale: "en-GB", type: "conjunction" }],
  [", and ", { locale: "en-US", type: "conjunction" }],
  [" or ", { locale: "en-GB", type: "disjunction" }],
  [", or ", { locale: "en-US", type: "disjunction" }],
]);

const ARRAY_MUTATORS: ReadonlySet<string> = new Set([
  "copyWithin", "fill", "pop", "push", "reverse", "shift", "sort", "splice", "unshift",
]);

const PURE_WINDOW_METHODS: ReadonlySet<string> = new Set([
  "at", "join", "map", "slice", "toSpliced",
]);

const LOOP_TYPES: ReadonlySet<string> = new Set([
  "DoWhileStatement", "ForInStatement", "ForOfStatement", "ForStatement", "WhileStatement",
]);

const HELPER_CACHE = new WeakMap<Node, HelperSignature | null>();

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Use `Intl.ListFormat` instead of hand-joining English lists with `slice(0, -1).join(\", \")`.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      handJoined: "Hand-joined English list with `slice(0, -1).join(\", \")` requires manual length guards, `?? \"\"` fallbacks, or risks stray two-item commas. Use `new Intl.ListFormat(\"{{locale}}\", { style: \"long\", type: \"{{type}}\" }).format({{items}})` instead; convert non-string or nullable items before calling `format()`.",
      handJoinedCoerced: "Hand-joined English list with `slice(0, -1).join(\", \")` requires manual length guards, `?? \"\"` fallbacks, or risks stray two-item commas. Use `new Intl.ListFormat(\"{{locale}}\", { style: \"long\", type: \"{{type}}\" }).format(...)` on strings instead (for numbers use `{{items}}.map(String)`, for typed arrays `Array.from({{items}}, String)`, and filter or default `null`/`undefined` first).",
    },
  },
  createOnce(context) {
    return {
      before: () =>
        !isTestFile(context) &&
        !isGeneratedFile(context, context.sourceCode.text) &&
        (context.sourceCode.text.includes("slice") || context.sourceCode.text.includes("toSpliced")) &&
        context.sourceCode.text.includes("join"),
      TemplateLiteral(node) {
        checkTemplateLiteral(node, context);
      },
      BinaryExpression(node) {
        if (node.operator !== "+") return;
        const outer = outerExpression(node);
        const parent = parentOf(outer);
        if (parent?.type === "BinaryExpression" && parent.operator === "+" &&
          (parent.left === outer || startsWithStaticString(outer, context.sourceCode))) return;
        checkPlusChain(node, context);
      },
      CallExpression(node) {
        checkHelperCall(node, context);
      },
    };
  },
});

function checkTemplateLiteral(node: ESTree.TemplateLiteral, context: ReportContext): void {
  const parent = parentOf(node);
  if (parent?.type === "TaggedTemplateExpression" && parent.quasi === node) return;
  const source = context.sourceCode;
  for (let i = 0; i + 1 < node.expressions.length; i++) {
    const head = node.expressions[i];
    const next = node.expressions[i + 1];
    if (head === undefined || next === undefined) continue;
    const direct = CONNECTORS.get(node.quasis[i + 1]?.value.cooked ?? "");
    if (direct !== undefined) {
      checkPair(node, head, next, direct, context);
      continue;
    }
    const tail = node.expressions[i + 2];
    const midText = tail === undefined ? null : scopedStaticString(next, source);
    if (tail === undefined || midText === null) continue;
    const combined = (node.quasis[i + 1]?.value.cooked ?? "") + midText + (node.quasis[i + 2]?.value.cooked ?? "");
    const interpolated = CONNECTORS.get(combined);
    if (interpolated !== undefined) checkPair(node, head, tail, interpolated, context);
  }
}

function checkPlusChain(node: ESTree.BinaryExpression, context: ReportContext): void {
  const source = context.sourceCode;
  const operands: Node[] = [];
  flattenPlus(node, source, operands);
  for (let i = 0; i + 2 < operands.length; i++) {
    const head = operands[i];
    const mid = operands[i + 1];
    const tail = operands[i + 2];
    if (head === undefined || mid === undefined || tail === undefined) continue;
    const connector = CONNECTORS.get(scopedStaticString(mid, source) ?? "");
    if (connector !== undefined) checkPair(node, head, tail, connector, context);
  }
}

function flattenPlus(node: Node, source: SourceCode, out: Node[]): void {
  const current = unwrapExpression(node);
  if (current.type !== "BinaryExpression" || current.operator !== "+") {
    out.push(current);
    return;
  }
  flattenPlus(current.left, source, out);
  if (startsWithStaticString(current.right, source)) flattenPlus(current.right, source, out);
  else out.push(unwrapExpression(current.right));
}

function startsWithStaticString(node: Node, source: SourceCode): boolean {
  let current = unwrapExpression(node);
  while (current.type === "BinaryExpression" && current.operator === "+") current = unwrapExpression(current.left);
  return scopedStaticString(current, source) !== null;
}

function checkHelperCall(node: ESTree.CallExpression, context: ReportContext): void {
  if (node.optional) return;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "Identifier") return;
  const source = context.sourceCode;
  const fn = stableFunction(source, callee);
  if (fn === null || isIntlShadowed(node, source)) return;
  const sig = helperSignature(fn, source);
  if (sig === null || node.arguments.length !== 3 || node.arguments.some((arg) => arg.type === "SpreadElement")) return;
  const arrayArg = node.arguments[sig.arrayIndex];
  const sepArg = node.arguments[sig.sepIndex];
  const conjArg = node.arguments[sig.conjIndex];
  if (arrayArg === undefined || sepArg === undefined || conjArg === undefined || scopedStaticString(sepArg, source) !== ", ") return;
  const conj = scopedStaticString(conjArg, source);
  const connector = conj === null ? undefined : CONNECTORS.get(sig.conjPrefix + conj + sig.conjSuffix);
  if (connector === undefined) return;
  reportList(node, source.getText(arrayArg), connector, sig.coerced, context);
}

function helperSignature(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  source: SourceCode,
): HelperSignature | null {
  const cached = HELPER_CACHE.get(fn);
  if (cached !== undefined) return cached;
  const computed = computeHelperSignature(fn, source);
  HELPER_CACHE.set(fn, computed);
  return computed;
}

function computeHelperSignature(
  fn: ESTree.Function | ESTree.ArrowFunctionExpression,
  source: SourceCode,
): HelperSignature | null {
  if (fn.async || fn.generator || fn.body === null || fn.params.length !== 3) return null;
  const paramIndex = new Map<string, number>();
  fn.params.forEach((param, index) => {
    if (param.type === "Identifier") paramIndex.set(param.name, index);
  });
  if (paramIndex.size !== 3) return null;
  const candidate = helperCandidate(fn.body, paramIndex, source);
  if (candidate === null) return null;
  const matched = matchHelperExpression(candidate.expr, paramIndex, source);
  if (matched === null) return null;
  return candidate.arrayName === null || paramIndex.get(candidate.arrayName) === matched.arrayIndex ? matched : null;
}

function helperCandidate(
  body: Node,
  paramIndex: ReadonlyMap<string, number>,
  source: SourceCode,
): { readonly expr: Node; readonly arrayName: string | null } | null {
  if (body.type !== "BlockStatement") return unwrapHelperGuard(body, paramIndex, source);
  if (body.body.length === 1 && body.body[0]?.type === "ReturnStatement" && body.body[0].argument !== null) {
    return unwrapHelperGuard(body.body[0].argument, paramIndex, source);
  }
  if (body.body.length !== 2) return null;
  const [guard, ret] = body.body;
  if (guard?.type !== "IfStatement" || guard.alternate !== null || ret?.type !== "ReturnStatement" || ret.argument === null) {
    return null;
  }
  const shortGuard = shortListTest(guard.test, paramIndex);
  const guardReturn = singleReturnArg(guard.consequent);
  if (shortGuard === null || !shortGuard.isShortWhenTrue || guardReturn === null ||
    !isPlainShortReturn(guardReturn, shortGuard.arrayName, source)) return null;
  return { arrayName: shortGuard.arrayName, expr: ret.argument };
}

function unwrapHelperGuard(
  target: Node,
  paramIndex: ReadonlyMap<string, number>,
  source: SourceCode,
): { readonly expr: Node; readonly arrayName: string | null } | null {
  const expr = unwrapExpression(target);
  if (expr.type !== "ConditionalExpression") return { arrayName: null, expr };
  const shortGuard = shortListTest(expr.test, paramIndex);
  if (shortGuard === null) return null;
  const shortBranch = shortGuard.isShortWhenTrue ? expr.consequent : expr.alternate;
  const longBranch = shortGuard.isShortWhenTrue ? expr.alternate : expr.consequent;
  return isPlainShortReturn(shortBranch, shortGuard.arrayName, source)
    ? { arrayName: shortGuard.arrayName, expr: longBranch } : null;
}

function singleReturnArg(statement: Node): Node | null {
  if (statement.type === "ReturnStatement") return statement.argument;
  if (statement.type === "BlockStatement" && statement.body.length === 1 && statement.body[0]?.type === "ReturnStatement") {
    return statement.body[0].argument;
  }
  return null;
}

function shortListTest(
  test: Node,
  paramIndex: ReadonlyMap<string, number>,
): { readonly arrayName: string; readonly isShortWhenTrue: boolean } | null {
  const expr = unwrapExpression(test);
  if (expr.type !== "BinaryExpression") return null;
  const left = unwrapExpression(expr.left);
  if (left.type !== "MemberExpression" || left.optional || getPropertyName(left) !== "length") return null;
  const target = unwrapExpression(left.object);
  if (target.type !== "Identifier" || !paramIndex.has(target.name)) return null;
  const value = staticValue(expr.right)?.value;
  if ((expr.operator === "<=" && value === 1) || (expr.operator === "<" && value === 2)) {
    return { arrayName: target.name, isShortWhenTrue: true };
  }
  if ((expr.operator === ">" && value === 1) || (expr.operator === ">=" && value === 2)) {
    return { arrayName: target.name, isShortWhenTrue: false };
  }
  return null;
}

function isPlainShortReturn(node: Node, arrayName: string, source: SourceCode): boolean {
  let value = unwrapExpression(node);
  const join = methodCall(value, "join");
  const [sepArg] = join?.args ?? [];
  if (join !== null && join.args.length === 1 && sepArg !== undefined && scopedStaticString(sepArg, source) === "") {
    const target = unwrapExpression(join.receiver);
    return target.type === "Identifier" && target.name === arrayName;
  }
  if (value.type === "LogicalExpression" && value.operator === "??" && scopedStaticString(value.right, source) === "") {
    value = unwrapExpression(value.left);
  }
  if (value.type === "MemberExpression" && !value.optional && value.computed && staticValue(value.property)?.value === 0) {
    const target = unwrapExpression(value.object);
    return target.type === "Identifier" && target.name === arrayName;
  }
  const at = methodCall(value, "at");
  if (at !== null && at.args.length === 1 && staticValue(at.args[0])?.value === 0) {
    const target = unwrapExpression(at.receiver);
    return target.type === "Identifier" && target.name === arrayName;
  }
  return false;
}

function matchHelperExpression(
  node: Node,
  paramIndex: ReadonlyMap<string, number>,
  source: SourceCode,
): HelperSignature | null {
  const expr = unwrapExpression(node);
  if (expr.type === "TemplateLiteral" && expr.expressions.length === 3 &&
    expr.quasis[0]?.value.cooked === "" && expr.quasis[3]?.value.cooked === "") {
    const [headExpr, conjExpr, tailExpr] = expr.expressions;
    if (headExpr === undefined || conjExpr === undefined || tailExpr === undefined) return null;
    return matchHelperTriple(headExpr, conjExpr, tailExpr, expr.quasis[1]?.value.cooked ?? "", expr.quasis[2]?.value.cooked ?? "", paramIndex, source);
  }
  if (expr.type === "BinaryExpression" && expr.operator === "+") {
    const operands: Node[] = [];
    flattenPlus(expr, source, operands);
    if (operands.length !== 3) return null;
    const [headExpr, conjExpr, tailExpr] = operands;
    if (headExpr === undefined || conjExpr === undefined || tailExpr === undefined) return null;
    return matchHelperTriple(headExpr, conjExpr, tailExpr, "", "", paramIndex, source);
  }
  return null;
}

function matchHelperTriple(
  headExpr: Node,
  conjExpr: Node,
  tailExpr: Node,
  conjPrefix: string,
  conjSuffix: string,
  paramIndex: ReadonlyMap<string, number>,
  source: SourceCode,
): HelperSignature | null {
  const conjNode = unwrapExpression(conjExpr);
  const conjIndex = conjNode.type === "Identifier" ? paramIndex.get(conjNode.name) : undefined;
  const join = methodCall(headExpr, "join");
  const sepArg = join?.args.length === 1 ? unwrapExpression(join.args[0] as Node) : null;
  const sepIndex = sepArg?.type === "Identifier" ? paramIndex.get(sepArg.name) : undefined;
  if (conjIndex === undefined || sepIndex === undefined || join === null) return null;
  const headArray = extractHeadSlice(join.receiver, source, [], []);
  if (headArray?.type !== "Identifier") return null;
  const arrayIndex = paramIndex.get(headArray.name);
  if (arrayIndex === undefined || arrayIndex === sepIndex || arrayIndex === conjIndex || sepIndex === conjIndex) return null;
  const tail = extractTail(tailExpr, [], source, [], []);
  if (tail === null || tail.array.type !== "Identifier" || tail.array.name !== headArray.name) return null;
  return { arrayIndex, coerced: tail.coerced, conjIndex, conjPrefix, conjSuffix, sepIndex };
}

function checkPair(
  reportNode: Node,
  headExpr: Node,
  tailExpr: Node,
  connector: Connector,
  context: ReportContext,
): void {
  const source = context.sourceCode;
  if (isIntlShadowed(reportNode, source)) return;
  const decls: ESTree.VariableDeclarator[] = [];
  const boundVars: TsVariable[] = [];
  const head = extractHead(headExpr, source, decls, boundVars);
  if (head === null) return;
  const tail = extractTail(tailExpr, head.projection, source, decls, boundVars);
  if (tail === null || !sameArray(head.array, tail.array, source) ||
    isThisGetter(head.array, reportNode) ||
    isMutatedBetween(head.array, decls, boundVars, reportNode, source)) return;
  reportList(reportNode, formatItems(head.array, head.projection, source), connector, head.coerced || tail.coerced, context);
}

function extractHead(
  expr: Node,
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): HeadMatch | null {
  const join = methodCall(resolveLocalBinding(expr, source, decls, boundVars), "join");
  const [sepArg] = join?.args ?? [];
  if (join === null || join.args.length !== 1 || sepArg === undefined || scopedStaticString(sepArg, source) !== ", ") return null;
  let current = resolveLocalBinding(join.receiver, source, decls, boundVars);
  let projection: readonly string[] = [];
  let coerced = false;
  const mapped = methodCall(current, "map");
  if (mapped !== null) {
    const [callback] = mapped.args;
    const step = mapped.args.length === 1 && callback !== undefined && callback.type !== "SpreadElement"
      ? extractMapProjection(callback, source) : null;
    if (step === null) return null;
    projection = step.projection;
    coerced = step.coerced;
    current = resolveLocalBinding(mapped.receiver, source, decls, boundVars);
  }
  const array = extractHeadSlice(current, source, decls, boundVars);
  return array === null ? null : { array, coerced, projection };
}

function extractMapProjection(
  rawCallback: Node,
  source: SourceCode,
): { readonly projection: readonly string[]; readonly coerced: boolean } | null {
  const callback = unwrapExpression(rawCallback);
  if (callback.type === "Identifier" && callback.name === "String" && isUnshadowedGlobal(source, callback)) {
    return { coerced: true, projection: [] };
  }
  const returnExpr = singleReturnExpression(callback);
  if (returnExpr === null) return null;
  const unwrappedString = unwrapStringCall(returnExpr.expression, source);
  const coerced = unwrappedString !== null;
  const projection = parameterProjection(returnExpr.param, unwrappedString ?? returnExpr.expression);
  return projection === null ? null : { coerced, projection };
}

function singleReturnExpression(callback: Node): { readonly param: Node; readonly expression: Node } | null {
  if (!isFunction(callback) || callback.async || callback.generator || callback.params.length !== 1 || callback.body === null) {
    return null;
  }
  const [param] = callback.params;
  if (param === undefined) return null;
  if (callback.body.type !== "BlockStatement") return { expression: callback.body, param };
  const [only] = callback.body.body;
  return callback.body.body.length === 1 && only?.type === "ReturnStatement" && only.argument !== null
    ? { expression: only.argument, param } : null;
}

function parameterProjection(param: Node, target: Node): string[] | null {
  if (param.type === "Identifier") return memberPathFrom(target, param.name);
  if (param.type !== "ObjectPattern" || param.properties.length !== 1) return null;
  const [prop] = param.properties;
  if (prop?.type !== "Property" || prop.value.type !== "Identifier") return null;
  const key = getPropertyName(prop);
  const rest = key === null ? null : memberPathFrom(target, prop.value.name);
  return key === null || rest === null ? null : [key, ...rest];
}

function memberPathFrom(node: Node, rootName: string): string[] | null {
  const parts: string[] = [];
  let current = unwrapExpression(node);
  while (current.type === "MemberExpression") {
    const name = getPropertyName(current);
    if (name === null) return null;
    parts.push(name);
    current = unwrapExpression(current.object);
  }
  if (current.type !== "Identifier" || current.name !== rootName) return null;
  parts.reverse();
  return parts;
}

function extractHeadSlice(
  node: Node,
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): Node | null {
  const slice = methodCall(node, "slice");
  if (slice !== null) {
    const [start, end] = slice.args;
    if (slice.args.length !== 2 || start === undefined || end === undefined ||
      start.type === "SpreadElement" || end.type === "SpreadElement" || staticValue(start)?.value !== 0) return null;
    return isLastIndex(end, slice.receiver, source, decls, boundVars) ? unwrapExpression(slice.receiver) : null;
  }
  const spliced = methodCall(node, "toSpliced");
  if (spliced === null || spliced.args.length < 1 || spliced.args.length > 2) return null;
  const [start, count] = spliced.args;
  if (start === undefined || start.type === "SpreadElement" ||
    count !== undefined && (count.type === "SpreadElement" || staticValue(count)?.value !== 1)) return null;
  return isLastIndex(start, spliced.receiver, source, decls, boundVars) ? unwrapExpression(spliced.receiver) : null;
}

function extractTail(
  expr: Node,
  projection: readonly string[],
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): TailMatch | null {
  let current = stripEmptyFallback(resolveLocalBinding(expr, source, decls, boundVars), [], source, decls, boundVars);
  let coerced = false;
  const innerString = unwrapStringCall(current, source);
  if (innerString !== null) {
    coerced = true;
    current = stripEmptyFallback(resolveLocalBinding(innerString, source, decls, boundVars), [], source, decls, boundVars);
  }
  for (let i = projection.length - 1; i >= 0; i--) {
    current = stripEmptyFallback(resolveLocalBinding(current, source, decls, boundVars), projection.slice(i + 1), source, decls, boundVars);
    const member = unwrapChain(current);
    if (member.type !== "MemberExpression" || getPropertyName(member) !== projection[i]) return null;
    current = member.object;
  }
  current = stripEmptyFallback(resolveLocalBinding(current, source, decls, boundVars), projection, source, decls, boundVars);
  const array = extractLastElementArray(current, source, decls, boundVars);
  return array === null ? null : { array, coerced };
}

function stripEmptyFallback(
  node: Node,
  projection: readonly string[],
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): Node {
  if (node.type === "LogicalExpression" && node.operator === "??" &&
    isEmptyFallback(node.right, projection, source)) {
    return resolveLocalBinding(node.left, source, decls, boundVars);
  }
  return node;
}

function isEmptyFallback(node: Node, projection: readonly string[], source: SourceCode): boolean {
  let value = unwrapExpression(node);
  if (projection.length === 0) return scopedStaticString(value, source) === "";
  if (value.type === "Identifier") {
    const resolved = unmutatedLocalObject(value, source);
    if (resolved === null) return false;
    value = resolved;
  }
  if (value.type !== "ObjectExpression" || value.properties.some((prop) => prop.type === "SpreadElement")) return false;
  const [first, ...rest] = projection;
  let matched: Node | null = null;
  for (const prop of value.properties) {
    if (prop.type === "Property" && getPropertyName(prop) === first) matched = prop.value;
  }
  return matched !== null && isEmptyFallback(matched, rest, source);
}

function unmutatedLocalObject(identifier: Identifier, source: SourceCode): ESTree.ObjectExpression | null {
  const init = localValue(source, identifier);
  if (init === null) return null;
  const unwrapped = unwrapExpression(init);
  if (unwrapped.type !== "ObjectExpression") return null;
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.references.some((ref) =>
    (ref.isWrite() && ref.init !== true) ||
    isMutatedMember(ref.identifier, { arrayExpr: ref.identifier, isAncestor: false, source }))) return null;
  return unwrapped;
}

function extractLastElementArray(
  node: Node,
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): Node | null {
  const value = unwrapExpression(node);
  const at = methodCall(value, "at");
  if (at !== null && at.args.length === 1) {
    if (staticValue(at.args[0])?.value === -1) return unwrapExpression(at.receiver);
    if (staticValue(at.args[0])?.value === 0) return extractTailSlice(at.receiver, source, decls, boundVars);
  }
  if (value.type === "MemberExpression" && !value.optional && value.computed) {
    if (isLengthMinusOne(value.property, value.object, source, decls, boundVars)) return unwrapExpression(value.object);
    if (staticValue(value.property)?.value === 0) return extractTailSlice(value.object, source, decls, boundVars);
  }
  const join = methodCall(value, "join");
  const [sepArg] = join?.args ?? [];
  if (join === null || join.args.length !== 1 || sepArg === undefined || scopedStaticString(sepArg, source) !== "") return null;
  return extractTailSlice(join.receiver, source, decls, boundVars);
}

function extractTailSlice(
  node: Node,
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): Node | null {
  const slice = methodCall(node, "slice");
  if (slice === null || slice.args.length !== 1) return null;
  const [arg] = slice.args;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  return isLastIndex(arg, slice.receiver, source, decls, boundVars) ? unwrapExpression(slice.receiver) : null;
}

function isLastIndex(
  node: Node,
  arrayExpr: Node,
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): boolean {
  return staticValue(node)?.value === -1 || isLengthMinusOne(node, arrayExpr, source, decls, boundVars);
}

function isLengthMinusOne(
  node: Node,
  arrayExpr: Node,
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): boolean {
  const expr = resolveLocalBinding(node, source, decls, boundVars);
  if (expr.type !== "BinaryExpression" || expr.operator !== "-" || staticValue(expr.right)?.value !== 1) return false;
  const left = resolveLocalBinding(expr.left, source, decls, boundVars);
  return left.type === "MemberExpression" && getPropertyName(left) === "length" && sameArray(left.object, arrayExpr, source);
}

function methodCall(
  node: Node,
  methodName: string,
): { readonly receiver: Node; readonly args: readonly ESTree.Argument[] } | null {
  const call = unwrapExpression(node);
  if (call.type !== "CallExpression" || call.optional) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional || getPropertyName(callee) !== methodName) return null;
  return { args: call.arguments, receiver: callee.object };
}

function unwrapStringCall(node: Node, source: SourceCode): Node | null {
  const call = unwrapExpression(node);
  if (call.type !== "CallExpression" || call.arguments.length !== 1) return null;
  const callee = unwrapExpression(call.callee);
  const [arg] = call.arguments;
  if (arg === undefined || arg.type === "SpreadElement") return null;
  return callee.type === "Identifier" && callee.name === "String" && isUnshadowedGlobal(source, callee) ? arg : null;
}

function sameArray(left: Node, right: Node, source: SourceCode): boolean {
  const a = unwrapExpression(left);
  const b = unwrapExpression(right);
  if (!isPureMemberPath(a) || !isPureMemberPath(b) || !sameTokens(a, b, source)) return false;
  const rootA = rootIdentifier(a);
  const rootB = rootIdentifier(b);
  if (rootA === null && rootB === null) return thisOwner(a) === thisOwner(b);
  if (rootA === null || rootB === null) return false;
  return findVariable(source.getScope(rootA), rootA.name) === findVariable(source.getScope(rootB), rootB.name);
}

function isPureMemberPath(node: Node): boolean {
  const current = unwrapExpression(node);
  if (current.type === "Identifier" || current.type === "ThisExpression") return true;
  return current.type === "MemberExpression" && getPropertyName(current) !== null && isPureMemberPath(current.object);
}

function resolveLocalBinding(
  node: Node,
  source: SourceCode,
  decls: ESTree.VariableDeclarator[],
  boundVars: TsVariable[],
): Node {
  let current = unwrapExpression(node);
  for (let depth = 0; current.type === "Identifier" && depth < MAX_ALIASES; depth++) {
    const initial = stableLocalInitializer(source, current);
    if (initial === null) break;
    decls.push(initial.declaration);
    boundVars.push(initial.variable);
    current = unwrapExpression(initial.value);
  }
  return current;
}

function stableLocalInitializer(
  source: SourceCode,
  identifier: Identifier,
): { readonly variable: TsVariable; readonly declaration: ESTree.VariableDeclarator; readonly value: ESTree.Expression } | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const declaration = variable.defs[0]?.node;
  if (declaration?.type !== "VariableDeclarator" || declaration.id.type !== "Identifier" ||
    declaration.init === null || declaration.range[1] >= identifier.range[0]) return null;
  return { declaration, value: declaration.init, variable };
}

function isIntlShadowed(node: Node, source: SourceCode): boolean {
  const variable = findVariable(source.getScope(node), "Intl");
  return variable !== null && variable.defs.some((def) => (def.type as string) !== "Type");
}

function isThisGetter(arrayExpr: Node, useNode: Node): boolean {
  const propName = directThisProperty(arrayExpr);
  if (propName === null) return false;
  const owner = thisOwner(useNode);
  if (owner === null) return false;
  const parent = parentOf(owner);
  if (owner.type === "PropertyDefinition" || owner.type === "StaticBlock") {
    return parent?.type === "ClassBody" && hasClassGetter(parent, propName);
  }
  if (owner.type !== "FunctionExpression" || parent === null) return false;
  const container = parentOf(parent);
  if (parent.type === "MethodDefinition" && container?.type === "ClassBody") {
    return hasClassGetter(container, propName);
  }
  if (parent.type === "Property" && parent.value === owner && container?.type === "ObjectExpression") {
    return container.properties.some((prop) =>
      prop.type === "Property" && prop.kind === "get" && getPropertyName(prop) === propName);
  }
  return false;
}

function hasClassGetter(body: ESTree.ClassBody, propName: string): boolean {
  return body.body.some((member) =>
    member.type === "MethodDefinition" && member.kind === "get" && getPropertyName(member) === propName);
}

function thisOwner(node: Node): Node | null {
  for (let cur = parentOf(node); cur !== null; cur = parentOf(cur)) {
    if (cur.type === "FunctionDeclaration" || cur.type === "FunctionExpression" ||
      cur.type === "PropertyDefinition" || cur.type === "StaticBlock" || cur.type === "Program") return cur;
  }
  return null;
}

function directThisProperty(node: Node): string | null {
  let current = unwrapExpression(node);
  while (current.type === "MemberExpression") {
    const obj = unwrapExpression(current.object);
    if (obj.type === "ThisExpression") return getPropertyName(current);
    current = obj;
  }
  return null;
}

interface EscapeTarget {
  readonly arrayExpr: Node;
  readonly isAncestor: boolean;
  readonly source: SourceCode;
}

function isMutatedBetween(
  arrayExpr: Node,
  decls: readonly ESTree.VariableDeclarator[],
  boundVars: readonly TsVariable[],
  useNode: Node,
  source: SourceCode,
): boolean {
  if (decls.length === 0) return false;
  const window: MutationWindow = {
    after: Math.min(...decls.map((decl) => decl.range[1])),
    before: useNode.range[0],
    unboundedAfter: decls.some((decl) => crossesLoopOrFunction(decl, useNode)),
  };
  if (hasInterveningHazard(useNode, window, source)) return true;
  const useOwner = enclosingFunction(useNode);
  if (boundVars.some((variable) => hasMutationInRange(variable, window, undefined, new Set(), useOwner))) return true;
  const escape: EscapeTarget = { arrayExpr, isAncestor: false, source };
  const root = rootIdentifier(arrayExpr);
  if (root === null) return hasThisMutationInRange(useNode, window, escape);
  const arrayVar = findVariable(source.getScope(root), root.name);
  return arrayVar !== null && hasMutationInRange(arrayVar, window, escape, new Set(), useOwner);
}

function hasInterveningHazard(useNode: Node, window: MutationWindow, source: SourceCode): boolean {
  const root = enclosingFunction(useNode) ?? source.ast;
  const visit = (node: Node): boolean => {
    if (node.range[1] <= window.after || (!window.unboundedAfter && node.range[0] >= window.before)) return false;
    const startsInWindow = node.range[0] > window.after && (window.unboundedAfter || node.range[0] < window.before);
    if (startsInWindow && !contains(node, useNode) && isHazardNode(node, source)) return true;
    return forEachAstChild(node, source.visitorKeys, visit);
  };
  return visit(root);
}

function isHazardNode(node: Node, source: SourceCode): boolean {
  if (node.type === "AwaitExpression" || node.type === "YieldExpression" ||
    LOOP_TYPES.has(node.type) || node.type === "AssignmentExpression" ||
    node.type === "UpdateExpression" || (node.type === "UnaryExpression" && node.operator === "delete")) return true;
  return node.type === "CallExpression" && !isPureWindowCall(node, source);
}

function isPureWindowCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  if (unwrapStringCall(call, source) !== null) return true;
  const callee = unwrapChain(call.callee);
  if (callee.type !== "MemberExpression") return false;
  const name = getPropertyName(callee);
  if (name === null || !PURE_WINDOW_METHODS.has(name)) return false;
  if (name !== "map") return true;
  const [arg] = call.arguments;
  if (call.arguments.length !== 1 || arg === undefined || arg.type === "SpreadElement") return false;
  const cb = unwrapExpression(arg);
  if (cb.type === "Identifier") return cb.name === "String" && isUnshadowedGlobal(source, cb);
  return isFunction(cb) && !cb.async && !cb.generator;
}

function crossesLoopOrFunction(decl: Node, use: Node): boolean {
  for (let cur = parentOf(use); cur !== null && !contains(cur, decl); cur = parentOf(cur)) {
    if (isFunction(cur) || LOOP_TYPES.has(cur.type)) return true;
  }
  return false;
}

function hasMutationInRange(
  variable: TsVariable,
  window: MutationWindow,
  escape: EscapeTarget | undefined,
  seen: Set<TsVariable>,
  useOwner: ESTree.Function | ESTree.ArrowFunctionExpression | null,
): boolean {
  if (seen.has(variable)) return false;
  seen.add(variable);
  return variable.references.some((ref) => {
    if (escape !== undefined) {
      for (const alias of aliasedVariables(ref.identifier, escape)) {
        if (hasMutationInRange(alias.variable, window, { arrayExpr: alias.variable.identifiers[0] ?? ref.identifier, isAncestor: alias.isAncestor, source: escape.source }, seen, useOwner)) {
          return true;
        }
      }
    }
    const pos = ref.identifier.range[0];
    const inWindow = pos > window.after && (window.unboundedAfter || pos < window.before);
    const inNestedClosure = escape !== undefined && enclosingFunction(ref.identifier) !== useOwner;
    if (!inWindow && !inNestedClosure) return false;
    return (ref.isWrite() && ref.init !== true) || isMutatedMember(ref.identifier, escape);
  });
}

function hasThisMutationInRange(
  useNode: Node,
  window: MutationWindow,
  escape: EscapeTarget,
): boolean {
  const owner = enclosingFunction(useNode);
  if (owner === null) return false;
  const seen = new Set<TsVariable>();
  const visit = (node: Node): boolean => {
    if (node !== owner && (node.type === "FunctionDeclaration" || node.type === "FunctionExpression")) return false;
    if (node.type === "ThisExpression") {
      for (const alias of aliasedVariables(node, escape)) {
        if (hasMutationInRange(alias.variable, window, { arrayExpr: alias.variable.identifiers[0] ?? node, isAncestor: alias.isAncestor, source: escape.source }, seen, owner)) {
          return true;
        }
      }
      const pos = node.range[0];
      const inWindow = pos > window.after && (window.unboundedAfter || pos < window.before);
      const inNestedClosure = enclosingFunction(node) !== owner;
      return (inWindow || inNestedClosure) && isMutatedMember(node, escape);
    }
    return forEachAstChild(node, escape.source.visitorKeys, visit);
  };
  return visit(owner);
}

function aliasedVariables(
  startNode: Node,
  escape: EscapeTarget,
): readonly { readonly variable: TsVariable; readonly isAncestor: boolean }[] {
  let current = outerExpression(startNode);
  for (;;) {
    const parent = parentOf(current);
    if (parent === null) return [];
    if (parent.type === "ChainExpression" && parent.expression === current ||
      parent.type === "MemberExpression" && parent.object === current) {
      current = outerExpression(parent);
      continue;
    }
    if (parent.type === "VariableDeclarator" && parent.init === current &&
      isSameOrPrefix(current, escape.arrayExpr, escape.source)) {
      const isAncestor = escape.isAncestor || isStrictPrefix(current, escape.arrayExpr, escape.source);
      return escape.source.getDeclaredVariables(parent).map((v) => ({ isAncestor, variable: tsVariable(v) }));
    }
    return [];
  }
}

function isMutatedMember(
  startNode: Node,
  escape?: EscapeTarget,
): boolean {
  let current = outerExpression(startNode);
  if (escape !== undefined && isEscapingValue(current)) return true;
  for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
    if (parent.type === "ChainExpression" && parent.expression === current) {
      current = outerExpression(parent);
      continue;
    }
    if (parent.type !== "MemberExpression" || parent.object !== current) return false;
    if (isWrittenOrDeleted(parent)) return true;
    const call = parentOf(outerExpression(parent));
    const propName = getPropertyName(parent);
    if (call?.type === "CallExpression" && unwrapChain(call.callee) === parent &&
      (propName === null || ARRAY_MUTATORS.has(propName) ||
        escape !== undefined && (escape.isAncestor || isStrictPrefix(current, escape.arrayExpr, escape.source)))) return true;
    current = outerExpression(parent);
    if (escape !== undefined && isSameOrPrefix(current, escape.arrayExpr, escape.source) && isEscapingValue(current)) {
      return true;
    }
  }
  return false;
}

function isStrictPrefix(candidate: Node, target: Node, source: SourceCode): boolean {
  const unwrapped = unwrapExpression(target);
  return unwrapped.type === "MemberExpression" && isSameOrPrefix(candidate, unwrapped.object, source);
}

function isEscapingValue(node: Node): boolean {
  const outer = outerExpression(node);
  const parent = parentOf(outer);
  if (parent === null) return false;
  return ((parent.type === "CallExpression" || parent.type === "NewExpression") && parent.arguments.some((arg) => arg === outer)) ||
    (parent.type === "VariableDeclarator" && parent.init === outer) ||
    (parent.type === "AssignmentExpression" && parent.right === outer) ||
    (parent.type === "Property" && parent.value === outer) ||
    (parent.type === "ArrayExpression" && parent.elements.some((el) => el === outer));
}

function isSameOrPrefix(candidate: Node, target: Node, source: SourceCode): boolean {
  let current = unwrapExpression(target);
  for (;;) {
    if (sameTokens(candidate, current, source)) return true;
    if (current.type !== "MemberExpression") return false;
    current = unwrapExpression(current.object);
  }
}

function formatItems(arrayExpr: Node, projection: readonly string[], source: SourceCode): string {
  const base = source.getText(arrayExpr);
  if (projection.length === 0) return base;
  const access = projection.map((part) => (IDENTIFIER_RE.test(part) ? `.${part}` : `[${JSON.stringify(part)}]`)).join("");
  return `${base}.map((item) => item${access})`;
}

function reportList(
  node: Node,
  items: string,
  connector: Connector,
  coerced: boolean,
  context: ReportContext,
): void {
  context.report({
    node,
    messageId: coerced ? "handJoinedCoerced" : "handJoined",
    data: { items, locale: connector.locale, type: connector.type },
  });
}
