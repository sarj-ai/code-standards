/** @fileoverview no-rounding-after-unit-choice — a number rounded after its unit was chosen shows a full unit of the smaller kind. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { statementsOf } from "../utils/loop-flow.js";
import { isGeneratedFile } from "../utils/paths.js";
import { textWithoutSpaces } from "../utils/same-tokens.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticValue } from "../utils/static-string.js";

const NAME = "no-rounding-after-unit-choice";
/** How many of a unit make the next one: hours, seconds and minutes, thousands, bytes. */
const FULL_UNITS: ReadonlySet<number> = new Set([24, 60, 1000, 1024]);
const HUNDRED = 100;
const ROUNDING_PREFILTER = /\b(?:toFixed|round|ceil)\b/u;
const BIG_MATH_METHODS = ["round", "ceil", "floor", "trunc"] as const;
const BITWISE_INT_OPS: ReadonlySet<string> = new Set(["|", ">>", ">>>", "<<", "&", "^"]);
const COMPARISON_OPS: ReadonlySet<string> = new Set(["<", "<=", ">", ">=", "===", "!==", "==", "!="]);
type BigMathMethod = (typeof BIG_MATH_METHODS)[number];
type FormatMethod = "toFixed" | BigMathMethod;
type RuleMessageId = "split" | "threshold" | "precision" | "integerCheck";
type BoundOperator = "<" | ">=";
type ReplaceMethod = "replace" | "replaceAll";
type DisplayRequirement = "any" | "string";
type AnyBinaryExpression = Extract<Node, { type: "BinaryExpression" }>;

/** The code for values below a limit, and the code for the others. */
interface Branches { readonly small: readonly Node[]; readonly big: readonly Node[]; readonly hasExtraConjuncts: boolean }
interface Condition extends Branches { readonly test: Node; readonly operator: BoundOperator }
interface Choice extends Branches { readonly limit: number; readonly testDivisor: number }
interface PrecisionCandidate {
  readonly limit: number;
  readonly testDivisor: number;
  readonly dSmall: number;
  readonly dBig: number;
  readonly bigMethod: FormatMethod;
}
interface IntegerCandidate { readonly dSmall: number; readonly dBig: number }
interface FormatInfo { readonly digits: number; readonly method: FormatMethod }
interface LocaleDigits { readonly min: number; readonly max: number }
interface ReportContext {
  readonly sourceCode: SourceCode;
  report(descriptor: { readonly node: Node; readonly messageId: RuleMessageId; readonly data: Record<string, string> }): void;
}
interface BigWalkOptions {
  readonly smallNode: ESTree.CallExpression;
  readonly value: Node;
  readonly divisor: number;
  readonly limit: number;
  readonly hasExtraConjuncts: boolean;
  readonly integerMode: boolean;
  readonly source: SourceCode;
}
interface SlotSignature {
  readonly propKey: string | null;
  readonly arrayIndex: number | null;
  readonly callCallee: string | null;
  readonly callArgIndex: number | null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not round a number after its unit was chosen or split off.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      split: "The rest is rounded after the bigger unit was split off, so {{value}} gives 1 and {{shown}}. Round the total to the smallest unit shown, then split the rounded total.{{hint}}",
      threshold: "The unit is chosen before the number is rounded, so {{value}}, which is less than {{limit}}, shows as `{{shown}}`. Choose the unit by the rounded number. If the bigger unit is rounded too, give it the original number; if it is cut with `Math.floor` or `%`, give it the rounded one.{{hint}}",
      precision: "Precision is chosen before rounding, so {{value}}, which is less than {{limit}}, formats as `{{shown}}` instead of `{{expected}}`. Check the rounded value against {{limit}} before choosing the number of decimal places. If the coarser branch rounds too, give it the original number; if it cuts with `Math.floor` or `Math.trunc`, give it the rounded one.",
      integerCheck: "Decimal places are chosen by checking whether the number is whole before rounding, so {{value}} formats as `{{shown}}` instead of `{{expected}}`. Round the number at that precision before checking whether it is whole, or strip trailing zeros after `toFixed`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const text = context.sourceCode.text;
        return !isGeneratedFile(context, text) && ROUNDING_PREFILTER.test(text);
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const { argument, digits } = roundingOf(node);
        if (argument === undefined) return;
        const { value, divisor } = quotientOf(argument, source);
        // Digits that vary, as in `toFixed(n < limit ? a : b)`, count as two at most and are not shown.
        const step = divisor / 10 ** (digits ?? 2);
        const isRest = value.type === "BinaryExpression" && value.operator === "%";
        const around = parentOf(outerWithChain(node));
        const unit = around?.type === "BinaryExpression" && around.operator === "/" ? divisor * (numberOf(around.right, source) ?? 1) : divisor;
        const total = isRest ? value.left : value;
        const choice = isRest ? null : lowestChoice(node, value, source);
        const limit = isRest ? numberOf(value.right, source) : choice?.limit;
        if (limit != null && isFullUnit(limit / unit, unit) && !wasRoundedTo(total, step, source) && !isCorrected(node, limit / unit, source)) {
          const example = (most: number): string => String(Number((most - (step < 4 ? step / 4 : Math.floor(step / 4))).toFixed(6)));
          const hint = step <= 1 ? " If only whole numbers arrive here, this rounding is not needed." : "";
          const shown = (limit / unit).toFixed(digits ?? 0);
          if (choice === null) {
            if (isSplitOff(total, limit, node, source)) {
              context.report({ node, messageId: "split", data: { value: example(2 * limit), shown, hint } });
              return;
            }
          } else if (namesNextUnit(choice, limit / unit, unit, node, value, source)) {
            context.report({ node, messageId: "threshold", data: { value: example(limit), limit: String(limit), shown: shown + unitAfter(node, source), hint } });
            return;
          }
        }
        if (!isRest && !reportPrecision(node, value, divisor, digits, choice, context)) {
          reportIntegerCheck(node, value, divisor, digits, context);
        }
      },
    };
  },
});

function isFullUnit(full: number, unit: number): boolean {
  return FULL_UNITS.has(full) || (full === HUNDRED && unit < 1);
}

function outerWithChain(node: Node): Node {
  let current = outerExpression(node);
  const parent = parentOf(current);
  if (parent?.type === "ChainExpression" && parent.expression === current) current = outerExpression(parent);
  return current;
}

function reportPrecision(
  node: ESTree.CallExpression,
  value: Node,
  divisor: number,
  digits: number | null,
  choice: Choice | null,
  context: ReportContext,
): boolean {
  const source = context.sourceCode;
  if (node.callee.type !== "MemberExpression" || getPropertyName(node.callee) !== "toFixed" || isCoercedToNumber(node, source)) return false;
  const candidate = digits === null
    ? inlinePrecisionCandidate(node, value, divisor, source)
    : branchPrecisionCandidate(node, digits, value, divisor, choice, source);
  if (candidate === null) return false;
  const { limit, testDivisor, dSmall, dBig, bigMethod } = candidate;
  const scaledLimit = limit / divisor;
  if (!isValidPrecisionCutoff(scaledLimit, dSmall, dBig, bigMethod)) return false;
  const step = divisor / 10 ** dSmall;
  if (wasRoundedTo(value, step, source)) return false;
  const exactLimit = Number(scaledLimit.toFixed(dSmall));
  const shown = exactLimit.toFixed(dSmall);
  const expected = bigMethod === "toFixed" ? exactLimit.toFixed(dBig) : String(Math[bigMethod](exactLimit));
  if (shown === expected || stripsTrailingZeros(node, shown, expected, dBig, source)) return false;
  const displayLimit = limit / testDivisor;
  const displayStep = step / testDivisor;
  const probe = displayLimit - (displayStep < 4 ? displayStep / 4 : Math.floor(displayStep / 4));
  const fracDigits = displayStep < 4 ? Math.min(20, Math.max(6, Math.ceil(-Math.log10(displayStep / 4)) + 1)) : 6;
  const probeRounded = Number(probe.toFixed(fracDigits));
  if (!(probeRounded < displayLimit) || ((probeRounded * testDivisor) / divisor).toFixed(dSmall) !== shown) return false;
  context.report({
    node,
    messageId: "precision",
    data: { value: String(probeRounded), limit: String(displayLimit), shown, expected },
  });
  return true;
}

function isValidPrecisionCutoff(scaledLimit: number, dSmall: number, dBig: number, bigMethod: FormatMethod): boolean {
  if (!Number.isFinite(scaledLimit) || scaledLimit <= 0) return false;
  const tol = Math.abs(scaledLimit) * 1e-12;
  if (Math.abs(Number(scaledLimit.toFixed(dSmall)) - scaledLimit) > tol || Math.abs(Number(scaledLimit.toFixed(dBig)) - scaledLimit) > tol) {
    return false;
  }
  return bigMethod === "toFixed" || Math.abs(Math.round(scaledLimit) - scaledLimit) <= tol;
}

function reportIntegerCheck(
  node: ESTree.CallExpression,
  value: Node,
  divisor: number,
  digits: number | null,
  context: ReportContext,
): void {
  const source = context.sourceCode;
  if (node.callee.type !== "MemberExpression" || getPropertyName(node.callee) !== "toFixed" || isCoercedToNumber(node, source)) return;
  const candidate = digits === null
    ? inlineIntegerCandidate(node, value, divisor, source)
    : branchIntegerCandidate(node, digits, value, divisor, source);
  if (candidate === null) return;
  const { dSmall, dBig } = candidate;
  const step = divisor / 10 ** dSmall;
  if (wasRoundedTo(value, step, source)) return;
  const shown = (2).toFixed(dSmall);
  const expected = (2).toFixed(dBig);
  if (shown === expected || stripsTrailingZeros(node, shown, expected, dBig, source)) return;
  const localStep = 1 / 10 ** dSmall;
  const fracDigits = Math.min(20, Math.max(6, Math.ceil(-Math.log10(localStep / 4)) + 1));
  const probeRounded = Number((2 - localStep / 4).toFixed(fracDigits));
  if (!(probeRounded < 2) || probeRounded.toFixed(dSmall) !== shown) return;
  context.report({
    node,
    messageId: "integerCheck",
    data: { value: String(probeRounded), shown, expected },
  });
}

function enclosingValueRoot(node: Node): Node {
  let current = outerWithChain(node);
  while (true) {
    const parent = parentOf(current);
    if (parent?.type === "ConditionalExpression" && (parent.consequent === current || parent.alternate === current)) {
      current = outerWithChain(parent);
    } else {
      break;
    }
  }
  return current;
}

function isDirectNumberCoercion(node: Node): boolean {
  const outer = outerWithChain(node);
  const parent = parentOf(outer);
  if (parent === null) return false;
  if (parent.type === "UnaryExpression" && (parent.operator === "+" || parent.operator === "-")) return true;
  if (parent.type !== "CallExpression" || parent.arguments[0] !== outer) return false;
  if (parent.callee.type === "Identifier") return parent.callee.name === "Number" || parent.callee.name === "parseFloat";
  return parent.callee.type === "MemberExpression" && parent.callee.object.type === "Identifier" &&
    parent.callee.object.name === "Number" && getPropertyName(parent.callee) === "parseFloat";
}

function isCoercedToNumber(node: Node, source: SourceCode): boolean {
  if (isDirectNumberCoercion(node)) return true;
  const root = enclosingValueRoot(node);
  if (root !== outerWithChain(node) && isDirectNumberCoercion(root)) return true;
  return allAssignedReadsMatch(root, source, isDirectNumberCoercion);
}

function stripsTrailingZeros(node: Node, shown: string, expected: string, dBig: number, source: SourceCode): boolean {
  const matches = (target: Node): boolean => isZeroStrippedChain(target, shown, expected, dBig, source);
  if (matches(node)) return true;
  const root = enclosingValueRoot(node);
  if (root !== outerWithChain(node) && matches(root)) return true;
  return allAssignedReadsMatch(root, source, (id) => isDirectNumberCoercion(id) || matches(id));
}

function allAssignedReadsMatch(root: Node, source: SourceCode, check: (id: Node) => boolean): boolean {
  const parent = parentOf(root);
  if (parent?.type !== "VariableDeclarator" || parent.init !== root) return false;
  const vars = source.getDeclaredVariables(parent);
  return vars.length > 0 && vars.every(({ references }) => {
    const reads = references.filter((ref) => !ref.isWrite());
    return reads.length > 0 && reads.every(({ identifier }) => check(identifier));
  });
}

function isZeroStrippedChain(start: Node, shown: string, expected: string, dBig: number, source: SourceCode): boolean {
  let current: Node = outerWithChain(start);
  let text = shown;
  let changed = false;
  while (true) {
    const step = nextReplaceStep(current, source);
    if (step === null) break;
    text = applyStringReplace(text, step.method, step.pattern, step.replacement);
    changed = true;
    current = outerWithChain(step.call);
  }
  if (!changed) return false;
  if (text === expected) return true;
  const dot = text.indexOf(".");
  const remainingDigits = dot === -1 ? 0 : text.length - dot - 1;
  return remainingDigits <= dBig && Number(text) === Number(shown);
}

function nextReplaceStep(
  current: Node,
  source: SourceCode,
): { readonly call: ESTree.CallExpression; readonly method: ReplaceMethod; readonly pattern: RegExp | string; readonly replacement: string } | null {
  const member = parentOf(current);
  const prop = member?.type === "MemberExpression" && member.object === current ? getPropertyName(member) : null;
  if (prop !== "replace" && prop !== "replaceAll") return null;
  const call = parentOf(member!);
  if (call?.type !== "CallExpression" || call.callee !== member) return null;
  const [arg0, arg1] = call.arguments;
  if (arg0 === undefined || arg1 === undefined) return null;
  const pattern = staticValue(earlierConstValue(unwrapExpression(arg0), source))?.value;
  const replacement = staticValue(earlierConstValue(unwrapExpression(arg1), source))?.value;
  if ((!(pattern instanceof RegExp) && typeof pattern !== "string") || typeof replacement !== "string") return null;
  return { call, method: prop, pattern, replacement };
}

function applyStringReplace(text: string, method: ReplaceMethod, pattern: RegExp | string, replacement: string): string {
  if (method === "replace") return text.replace(pattern, replacement);
  if (typeof pattern === "string" || pattern.global) return text.replaceAll(pattern, replacement);
  return text.replace(pattern, replacement);
}

function inlinePrecisionCandidate(
  node: ESTree.CallExpression,
  value: Node,
  divisor: number,
  source: SourceCode,
): PrecisionCandidate | null {
  const [firstArg] = node.arguments;
  if (firstArg === undefined) return null;
  const root = earlierConstValue(unwrapExpression(firstArg), source);
  if (root.type !== "ConditionalExpression") return null;
  let best: PrecisionCandidate | null = null;
  const visit = (expr: Node, guards: readonly { readonly test: Node; readonly expected: boolean }[]): void => {
    const current = earlierConstValue(unwrapExpression(expr), source);
    if (current.type !== "ConditionalExpression") return;
    const check = (test: Node, op: BoundOperator, smallExpr: Node, bigExpr: Node): void => {
      const bound = matchBound(test, op, value, source);
      if (bound === null) return;
      const testDivisor = quotientOf(bound.tested, source).divisor;
      const limit = (numberOf(bound.limitNode, source) ?? Infinity) * testDivisor;
      if (!Number.isFinite(limit) || limit <= 0) return;
      const below = limit * (1 - 1e-9);
      if (guards.some((g) => evaluateTest(g.test, value, below, source) === !g.expected)) return;
      const dSmall = digitsAt(smallExpr, value, below, source);
      const dBig = digitsAt(bigExpr, value, limit, source);
      if (dSmall === null || dBig === null || dSmall <= dBig || dBig < 0 || !isValidPrecisionCutoff(limit / divisor, dSmall, dBig, "toFixed")) return;
      if (best === null || limit < best.limit) best = { limit, testDivisor, dSmall, dBig, bigMethod: "toFixed" };
    };
    for (const part of conjuncts(current.test, source)) check(part, "<", current.consequent, current.alternate);
    for (const part of disjuncts(current.test, source)) check(part, ">=", current.alternate, current.consequent);
    visit(current.consequent, [...guards, { test: current.test, expected: true }]);
    visit(current.alternate, [...guards, { test: current.test, expected: false }]);
  };
  visit(root, []);
  return best;
}

function inlineIntegerCandidate(
  node: ESTree.CallExpression,
  value: Node,
  divisor: number,
  source: SourceCode,
): IntegerCandidate | null {
  const [firstArg] = node.arguments;
  if (firstArg === undefined) return null;
  const root = earlierConstValue(unwrapExpression(firstArg), source);
  if (root.type !== "ConditionalExpression") return null;
  let found: IntegerCandidate | null = null;
  const visit = (expr: Node): void => {
    if (found !== null) return;
    const current = earlierConstValue(unwrapExpression(expr), source);
    if (current.type !== "ConditionalExpression") return;
    const check = (test: Node, wantIntegerWhenTrue: boolean, smallExpr: Node, bigExpr: Node): void => {
      if (found !== null) return;
      const match = matchIntegerCheck(test, value, divisor, source);
      if (match === null || match.isIntegerWhenTrue !== wantIntegerWhenTrue) return;
      const dSmall = staticDigits(smallExpr, source);
      const dBig = staticDigits(bigExpr, source);
      if (dSmall !== null && dBig !== null && dSmall >= 1 && dBig >= 0 && dSmall > dBig) found = { dSmall, dBig };
    };
    for (const part of conjuncts(current.test, source)) check(part, false, current.consequent, current.alternate);
    for (const part of disjuncts(current.test, source)) check(part, true, current.alternate, current.consequent);
    visit(current.consequent);
    visit(current.alternate);
  };
  visit(root);
  return found;
}

function branchPrecisionCandidate(
  node: ESTree.CallExpression,
  dSmall: number,
  value: Node,
  divisor: number,
  choice: Choice | null,
  source: SourceCode,
): PrecisionCandidate | null {
  if (dSmall < 1 || choice === null || !Number.isFinite(choice.limit) || choice.limit <= 0) return null;
  const { limit, testDivisor, big, hasExtraConjuncts } = choice;
  const formats: FormatInfo[] = [];
  collectBigFormats(big, { smallNode: node, value, divisor, limit, hasExtraConjuncts, integerMode: false, source }, formats);
  const [first] = formats;
  if (first === undefined) return null;
  let widest = first;
  for (const item of formats) if (item.digits > widest.digits) widest = item;
  if (widest.digits >= dSmall) return null;
  return { limit, testDivisor, dSmall, dBig: widest.digits, bigMethod: widest.method };
}

function branchIntegerCandidate(
  node: ESTree.CallExpression,
  dSmall: number,
  value: Node,
  divisor: number,
  source: SourceCode,
): IntegerCandidate | null {
  if (dSmall < 1) return null;
  for (const { test, operator, big, hasExtraConjuncts } of conditionsAround(node, source)) {
    const match = matchIntegerCheck(test, value, divisor, source);
    if (match === null || match.isIntegerWhenTrue !== (operator === ">=")) continue;
    const formats: FormatInfo[] = [];
    collectBigFormats(big, { smallNode: node, value, divisor, limit: 2 * divisor, hasExtraConjuncts, integerMode: true, source }, formats);
    const [first] = formats;
    if (first === undefined) continue;
    let widest = first;
    for (const item of formats) if (item.digits > widest.digits) widest = item;
    if (widest.digits < dSmall) return { dSmall, dBig: widest.digits };
  }
  return null;
}

function collectBigFormats(nodes: readonly Node[], options: BigWalkOptions, out: FormatInfo[]): void {
  for (const root of nodes) {
    if (walkBigNode(root, options, out)) break;
  }
}

function walkBigNode(node: Node, options: BigWalkOptions, out: FormatInfo[]): boolean {
  const { source } = options;
  if (node.type === "IfStatement") return walkBigIf(node, options, out);
  if (node.type === "ConditionalExpression") return walkBigConditional(node, options, out);
  if (node.type === "BlockStatement") {
    collectBigFormats(node.body, options, out);
    return unconditionallyTerminates(node);
  }
  if (node.type === "CallExpression") {
    const callOutcome = inspectBigCall(node, options, out);
    if (callOutcome === "handled") return false;
  }
  if (node.type === "Identifier" && inspectBigIdentifier(node, options, out)) return false;
  if (options.integerMode && isPlainDisplayedValue(node, options)) {
    out.push({ digits: 0, method: "toFixed" });
    return false;
  }
  forEachAstChild(node, source.visitorKeys, (child) => {
    walkBigNode(child, options, out);
  });
  return unconditionallyTerminates(node);
}

function inspectBigCall(call: ESTree.CallExpression, options: BigWalkOptions, out: FormatInfo[]): "handled" | "descend" {
  const formatted = bigCallFormat(call, call, options);
  if (formatted !== null) {
    out.push(formatted);
    return "handled";
  }
  return isLocaleOrFormatterCall(call, options.source) ? "handled" : "descend";
}

function inspectBigIdentifier(node: ESTree.IdentifierReference | ESTree.BindingIdentifier, options: BigWalkOptions, out: FormatInfo[]): boolean {
  const init = earlierConstValue(node, options.source);
  if (init === node || init.type !== "CallExpression") return false;
  const formatted = bigCallFormat(init, node, options);
  if (formatted === null) return false;
  out.push(formatted);
  return true;
}

function isLocaleOrFormatterCall(call: ESTree.CallExpression, source: SourceCode): boolean {
  if (call.callee.type !== "MemberExpression") return false;
  const prop = getPropertyName(call.callee);
  if (prop === "toLocaleString") return true;
  if (prop !== "format") return false;
  return intlNumberFormatNew(call.callee.object, source) !== null;
}

function walkBigIf(node: ESTree.IfStatement, options: BigWalkOptions, out: FormatInfo[]): boolean {
  const verdict = evaluateTest(node.test, options.value, options.limit, options.source);
  if (verdict === true) {
    walkBigNode(node.consequent, options, out);
    return unconditionallyTerminates(node.consequent);
  }
  if (verdict === false) {
    if (node.alternate !== null) {
      walkBigNode(node.alternate, options, out);
      return unconditionallyTerminates(node.alternate);
    }
    return false;
  }
  if (options.hasExtraConjuncts) return false;
  walkBigNode(node.consequent, options, out);
  if (node.alternate !== null) walkBigNode(node.alternate, options, out);
  return unconditionallyTerminates(node);
}

function walkBigConditional(node: ESTree.ConditionalExpression, options: BigWalkOptions, out: FormatInfo[]): boolean {
  const verdict = evaluateTest(node.test, options.value, options.limit, options.source);
  if (verdict === true) {
    walkBigNode(node.consequent, options, out);
    return false;
  }
  if (verdict === false) {
    walkBigNode(node.alternate, options, out);
    return false;
  }
  if (options.hasExtraConjuncts) return false;
  walkBigNode(node.consequent, options, out);
  walkBigNode(node.alternate, options, out);
  return false;
}

function isPlainDisplayedValue(node: Node, options: BigWalkOptions): boolean {
  if (node.type !== "Identifier" && node.type !== "MemberExpression" && node.type !== "BinaryExpression") return false;
  const outer = outerWithChain(node);
  const parent = parentOf(outer);
  if (parent?.type === "MemberExpression" && parent.object === outer) {
    const prop = getPropertyName(parent);
    if (prop === "toFixed" || prop === "toLocaleString") return false;
  }
  const q = quotientOf(node, options.source);
  return q.divisor === options.divisor && sameFormattedValue(q.value, options.value, options.source) &&
    isDisplayedValue(node, options.smallNode, "string", options.source);
}

function bigCallFormat(call: ESTree.CallExpression, usageNode: Node, options: BigWalkOptions): FormatInfo | null {
  const { value, divisor, limit, smallNode, source } = options;
  const method = mathMethod(call);
  if (method !== null && (BIG_MATH_METHODS as readonly string[]).includes(method)) {
    const [argument] = call.arguments;
    if (argument === undefined || isWrappedInToFixed(usageNode) || !isDisplayedValue(usageNode, smallNode, "any", source)) return null;
    const q = quotientOf(argument, source);
    if (q.divisor !== divisor || !sameFormattedValue(q.value, value, source)) return null;
    return { digits: 0, method: method as BigMathMethod };
  }
  if (call.callee.type !== "MemberExpression") return null;
  switch (getPropertyName(call.callee)) {
    case "toFixed": return bigToFixedFormat(call, value, divisor, limit, source);
    case "toLocaleString": return toLocaleStringFormat(call, options);
    case "format": return intlFormatCall(call, options);
    default: return null;
  }
}

function bigToFixedFormat(
  call: ESTree.CallExpression,
  value: Node,
  divisor: number,
  limit: number,
  source: SourceCode,
): FormatInfo | null {
  if (call.callee.type !== "MemberExpression") return null;
  const q = quotientOf(unwrapBigMath(call.callee.object, source), source);
  if (q.divisor !== divisor || !sameFormattedValue(q.value, value, source)) return null;
  const [firstArg] = call.arguments;
  const d = firstArg === undefined ? 0 : digitsAt(firstArg, value, limit, source);
  return d !== null && d >= 0 ? { digits: d, method: "toFixed" } : null;
}

function toLocaleStringFormat(call: ESTree.CallExpression, options: BigWalkOptions): FormatInfo | null {
  if (call.callee.type !== "MemberExpression") return null;
  const { value, divisor, limit, integerMode, source } = options;
  const rawReceiver = unwrapExpression(call.callee.object);
  const unwrapped = unwrapBigMath(rawReceiver, source);
  const q = quotientOf(unwrapped, source);
  if (q.divisor !== divisor || !sameFormattedValue(q.value, value, source)) return null;
  const isWholeInput = integerMode || unwrapped !== rawReceiver;
  const bounds = localeFractionDigits(call.arguments[1], value, limit, source);
  if (bounds === null) return null;
  return { digits: isWholeInput ? bounds.min : bounds.max, method: "toFixed" };
}

function intlFormatCall(call: ESTree.CallExpression, options: BigWalkOptions): FormatInfo | null {
  if (call.callee.type !== "MemberExpression") return null;
  const { value, divisor, limit, integerMode, source } = options;
  const ctor = intlNumberFormatNew(call.callee.object, source);
  const [arg] = call.arguments;
  if (ctor === null || arg === undefined) return null;
  const rawArg = unwrapExpression(arg);
  const unwrapped = unwrapBigMath(rawArg, source);
  const q = quotientOf(unwrapped, source);
  if (q.divisor !== divisor || !sameFormattedValue(q.value, value, source)) return null;
  const isWholeInput = integerMode || unwrapped !== rawArg;
  const bounds = localeFractionDigits(ctor.arguments[1], value, limit, source);
  if (bounds === null) return null;
  return { digits: isWholeInput ? bounds.min : bounds.max, method: "toFixed" };
}

function intlNumberFormatNew(node: Node, source: SourceCode): ESTree.NewExpression | null {
  const resolved = earlierConstValue(unwrapExpression(node), source);
  if (resolved.type !== "NewExpression" || resolved.callee.type !== "MemberExpression") return null;
  const obj = unwrapExpression(resolved.callee.object);
  return obj.type === "Identifier" && obj.name === "Intl" && getPropertyName(resolved.callee) === "NumberFormat" ? resolved : null;
}

function localeFractionDigits(optArg: Node | undefined, value: Node, limit: number, source: SourceCode): LocaleDigits | null {
  if (optArg === undefined) return { min: 0, max: 3 };
  const opts = earlierConstValue(unwrapExpression(optArg), source);
  if (opts.type !== "ObjectExpression") return null;
  const parsed = readLocaleOptions(opts, value, limit, source);
  if (parsed === null || (parsed.needsExplicitDigits && (parsed.minFrac === null || parsed.maxFrac === null))) return null;
  const min = parsed.minFrac ?? 0;
  const max = parsed.maxFrac === null ? Math.max(min, 3) : Math.max(parsed.maxFrac, min);
  return { min, max };
}

function readLocaleOptions(
  opts: ESTree.ObjectExpression,
  value: Node,
  limit: number,
  source: SourceCode,
): { readonly minFrac: number | null; readonly maxFrac: number | null; readonly needsExplicitDigits: boolean } | null {
  let minFrac: number | null = null;
  let maxFrac: number | null = null;
  let needsExplicitDigits = false;
  for (const prop of opts.properties) {
    if (prop.type !== "Property") return null;
    const key = getPropertyName(prop);
    if (key === null || isUnsupportedLocaleOption(key, prop.value, source)) return null;
    if (key === "style" && isNonDecimalStyle(prop.value, source)) needsExplicitDigits = true;
    else if (key === "minimumFractionDigits") {
      minFrac = digitsAt(prop.value, value, limit, source);
      if (minFrac === null) return null;
    } else if (key === "maximumFractionDigits") {
      maxFrac = digitsAt(prop.value, value, limit, source);
      if (maxFrac === null) return null;
    }
  }
  return { minFrac, maxFrac, needsExplicitDigits };
}

function isUnsupportedLocaleOption(key: string, propValue: Node, source: SourceCode): boolean {
  if (key === "minimumSignificantDigits" || key === "maximumSignificantDigits") return true;
  if (key !== "style" && key !== "notation") return false;
  const val = staticValue(earlierConstValue(unwrapExpression(propValue), source))?.value;
  return (key === "style" && val === "percent") ||
    (key === "notation" && (val === "compact" || val === "scientific" || val === "engineering"));
}

function isNonDecimalStyle(propValue: Node, source: SourceCode): boolean {
  const val = staticValue(earlierConstValue(unwrapExpression(propValue), source))?.value;
  return val !== "decimal" && val !== "unit";
}

function unwrapBigMath(node: Node, source: SourceCode): Node {
  const unwrapped = earlierConstValue(unwrapExpression(node), source);
  if (unwrapped.type === "CallExpression") {
    const method = mathMethod(unwrapped);
    const [first] = unwrapped.arguments;
    if (method !== null && (BIG_MATH_METHODS as readonly string[]).includes(method) && first !== undefined) return first;
  }
  return unwrapExpression(node);
}

function isWrappedInToFixed(node: Node): boolean {
  const outer = outerWithChain(node);
  const member = parentOf(outer);
  if (member?.type !== "MemberExpression" || member.object !== outer || getPropertyName(member) !== "toFixed") return false;
  const parent = parentOf(member);
  return parent?.type === "CallExpression" && parent.callee === member;
}

function isDisplayedValue(
  node: Node,
  smallNode: ESTree.CallExpression,
  requirement: DisplayRequirement,
  source: SourceCode,
  seen: ReadonlySet<string> = new Set(),
): boolean {
  const smallSlot = slotSignatureOf(smallNode, source);
  let current = outerWithChain(node);
  while (true) {
    const parent = parentOf(current);
    if (parent === null) return false;
    const step = classifyDisplayParent(current, parent, smallSlot, smallNode, requirement, source, seen);
    if (step !== "continue") return step;
    current = outerWithChain(parent);
  }
}

function slotSignatureOf(node: Node, source: SourceCode): SlotSignature {
  let propKey: string | null = null;
  let arrayIndex: number | null = null;
  let callCallee: string | null = null;
  let callArgIndex: number | null = null;
  let current = outerWithChain(node);
  for (let parent = parentOf(current); parent !== null; current = outerWithChain(parent), parent = parentOf(current)) {
    if (parent.type === "ReturnStatement" || parent.type === "BlockStatement" || parent.type === "IfStatement") break;
    if (parent.type === "Property" && parent.value === current && propKey === null) propKey = getPropertyName(parent);
    else if (parent.type === "ArrayExpression" && arrayIndex === null) arrayIndex = parent.elements.findIndex((item) => item === current);
    else if (parent.type === "CallExpression" && callCallee === null) {
      const idx = parent.arguments.findIndex((item) => item === current);
      if (idx !== -1) {
        callCallee = textWithoutSpaces(parent.callee, source);
        callArgIndex = idx;
      }
    }
  }
  return { propKey, arrayIndex, callCallee, callArgIndex };
}

function classifyDisplayParent(
  current: Node,
  parent: Node,
  smallSlot: SlotSignature,
  smallNode: ESTree.CallExpression,
  requirement: DisplayRequirement,
  source: SourceCode,
  seen: ReadonlySet<string>,
): boolean | "continue" {
  switch (parent.type) {
    case "TemplateLiteral":
      return true;
    case "ReturnStatement":
      return requirement === "any";
    case "ArrowFunctionExpression":
      return requirement === "any" && parent.body === current;
    case "JSXExpressionContainer": {
      const containerParent = parentOf(parent);
      return containerParent?.type === "JSXElement" || containerParent?.type === "JSXFragment";
    }
    case "BinaryExpression":
      return isStringConcat(current, parent);
    case "MemberExpression":
      return isStringifyingMember(current, parent);
    case "ConditionalExpression":
      return parent.consequent === current || parent.alternate === current ? "continue" : false;
    case "LogicalExpression":
      return parent.operator !== "&&" || parent.right === current ? "continue" : false;
    case "Property":
      return parent.value === current && smallSlot.propKey !== null && getPropertyName(parent) === smallSlot.propKey ? "continue" : false;
    case "ObjectExpression":
      return smallSlot.propKey !== null ? "continue" : false;
    case "ArrayExpression":
      return smallSlot.arrayIndex !== null && parent.elements.findIndex((item) => item === current) === smallSlot.arrayIndex ? "continue" : false;
    case "CallExpression":
      return classifyDisplayCall(current, parent, smallSlot, source);
    case "VariableDeclarator":
      return parent.init === current && isDisplayedDeclarator(parent, smallNode, requirement, source, seen);
    default:
      return false;
  }
}

function isStringConcat(current: Node, parent: AnyBinaryExpression): boolean {
  if (parent.operator !== "+") return false;
  const other = parent.left === current ? parent.right : parent.left;
  return typeof staticValue(other)?.value === "string" || other.type === "TemplateLiteral";
}

function isStringifyingMember(current: Node, parent: ESTree.MemberExpression): boolean {
  if (parent.object !== current) return false;
  const prop = getPropertyName(parent);
  return (prop === "toString" || prop === "toLocaleString") && parentOf(parent)?.type === "CallExpression";
}

function classifyDisplayCall(
  current: Node,
  parent: ESTree.CallExpression,
  smallSlot: SlotSignature,
  source: SourceCode,
): boolean | "continue" {
  if (parent.callee === current) return false;
  if (parent.callee.type === "Identifier" && parent.callee.name === "String" && parent.arguments[0] === current) return true;
  if (smallSlot.callCallee !== null && parent.arguments.findIndex((item) => item === current) === smallSlot.callArgIndex &&
    textWithoutSpaces(parent.callee, source) === smallSlot.callCallee) {
    return "continue";
  }
  return false;
}

function isDisplayedDeclarator(
  declarator: ESTree.VariableDeclarator,
  smallNode: ESTree.CallExpression,
  requirement: DisplayRequirement,
  source: SourceCode,
  seen: ReadonlySet<string>,
): boolean {
  return source.getDeclaredVariables(declarator).some(({ name, references }) => {
    if (seen.has(name)) return false;
    const nextSeen = new Set(seen);
    nextSeen.add(name);
    return references.some((ref) => !ref.isWrite() && isDisplayedValue(ref.identifier, smallNode, requirement, source, nextSeen));
  });
}

function sameFormattedValue(left: Node, right: Node, source: SourceCode): boolean {
  return isSame(left, right, source) || limitsValue(left, right, source) || limitsValue(right, left, source);
}

function staticDigits(expr: Node, source: SourceCode): number | null {
  const current = earlierConstValue(unwrapExpression(expr), source);
  const fixed = staticValue(current)?.value;
  return typeof fixed === "number" && Number.isInteger(fixed) && fixed >= 0 && fixed <= HUNDRED ? fixed : null;
}

function digitsAt(expr: Node, value: Node, atValue: number, source: SourceCode): number | null {
  const fixed = staticDigits(expr, source);
  if (fixed !== null) return fixed;
  const current = earlierConstValue(unwrapExpression(expr), source);
  if (current.type === "ConditionalExpression") {
    const verdict = evaluateTest(current.test, value, atValue, source);
    if (verdict === true) return digitsAt(current.consequent, value, atValue, source);
    if (verdict === false) return digitsAt(current.alternate, value, atValue, source);
  }
  return null;
}

function evaluateTest(test: Node, value: Node, atValue: number, source: SourceCode): boolean | null {
  const node = earlierConstValue(unwrapExpression(test), source);
  if (node.type === "UnaryExpression" && node.operator === "!") {
    const inner = evaluateTest(node.argument, value, atValue, source);
    return inner === null ? null : !inner;
  }
  if (node.type === "LogicalExpression") return evaluateLogical(node, value, atValue, source);
  if (node.type !== "BinaryExpression") return null;
  if (limitsValue(node.left, value, source)) {
    const right = numberOf(node.right, source);
    return right === null ? null : compareValues(node.operator, atValue / quotientOf(node.left, source).divisor, right);
  }
  if (limitsValue(node.right, value, source)) {
    const left = numberOf(node.left, source);
    return left === null ? null : compareValues(node.operator, left, atValue / quotientOf(node.right, source).divisor);
  }
  return null;
}

function evaluateLogical(
  node: ESTree.LogicalExpression,
  value: Node,
  atValue: number,
  source: SourceCode,
): boolean | null {
  if (node.operator === "??") return null;
  const shortCircuit = node.operator === "||";
  const left = evaluateTest(node.left, value, atValue, source);
  const right = evaluateTest(node.right, value, atValue, source);
  if (left === shortCircuit || right === shortCircuit) return shortCircuit;
  return left === !shortCircuit && right === !shortCircuit ? !shortCircuit : null;
}

function compareValues(operator: ESTree.BinaryExpression["operator"], lhs: number, rhs: number): boolean | null {
  switch (operator) {
    case "<": return lhs < rhs;
    case "<=": return lhs <= rhs;
    case ">": return lhs > rhs;
    case ">=": return lhs >= rhs;
    case "===":
    case "==": return lhs === rhs;
    case "!==":
    case "!=": return lhs !== rhs;
    default: return null;
  }
}

function matchBound(
  test: Node,
  wantedOp: BoundOperator,
  value: Node,
  source: SourceCode,
): { readonly tested: Node; readonly limitNode: Node } | null {
  const { node, negated } = unwrapNegations(test, source);
  if (node.type !== "BinaryExpression") return null;
  const effective: BoundOperator = negated ? (wantedOp === "<" ? ">=" : "<") : wantedOp;
  if (node.operator === effective && limitsValue(node.left, value, source)) {
    return { tested: node.left, limitNode: node.right };
  }
  const yoda = effective === "<" ? ">" : "<=";
  if (node.operator === yoda && limitsValue(node.right, value, source)) {
    return { tested: node.right, limitNode: node.left };
  }
  return null;
}

function matchIntegerCheck(
  test: Node,
  value: Node,
  divisor: number,
  source: SourceCode,
): { readonly isIntegerWhenTrue: boolean } | null {
  const { node, negated } = unwrapNegations(test, source);
  if (node.type === "CallExpression" && isNumberIntegerCall(node, value, divisor, source)) {
    return { isIntegerWhenTrue: !negated };
  }
  if (node.type === "BinaryExpression") return matchBinaryIntegerCheck(node, negated, value, divisor, source);
  return null;
}

function isNumberIntegerCall(call: ESTree.CallExpression, value: Node, divisor: number, source: SourceCode): boolean {
  if (call.callee.type !== "MemberExpression" || call.callee.object.type !== "Identifier" || call.callee.object.name !== "Number") return false;
  const prop = getPropertyName(call.callee);
  const [arg] = call.arguments;
  return (prop === "isInteger" || prop === "isSafeInteger") && arg !== undefined && sameScaledValue(arg, value, divisor, source);
}

function matchBinaryIntegerCheck(
  node: AnyBinaryExpression,
  negated: boolean,
  value: Node,
  divisor: number,
  source: SourceCode,
): { readonly isIntegerWhenTrue: boolean } | null {
  if (node.operator === "%" && numberOf(node.right, source) === 1 && sameScaledValue(node.left, value, divisor, source)) {
    return { isIntegerWhenTrue: negated };
  }
  const isEq = node.operator === "===" || node.operator === "==";
  const isNeq = node.operator === "!==" || node.operator === "!=";
  if (!isEq && !isNeq) return null;
  const direct = matchEqualityIntegerCheck(node, value, divisor, source);
  if (direct === null) return null;
  const result = isEq ? direct : !direct;
  return { isIntegerWhenTrue: negated ? !result : result };
}

function matchEqualityIntegerCheck(
  node: AnyBinaryExpression,
  value: Node,
  divisor: number,
  source: SourceCode,
): boolean | null {
  const left = unwrapExpression(node.left);
  const right = unwrapExpression(node.right);
  const boolMatch = matchBooleanIntegerEq(left, right, value, divisor, source) ?? matchBooleanIntegerEq(right, left, value, divisor, source);
  if (boolMatch !== null) return boolMatch;
  if (
    isZeroDiffOrMod(left, right, value, divisor, source) ||
    isZeroDiffOrMod(right, left, value, divisor, source) ||
    (isWholeRoundingOf(left, value, divisor, source) && sameScaledValue(right, value, divisor, source)) ||
    (isWholeRoundingOf(right, value, divisor, source) && sameScaledValue(left, value, divisor, source))
  ) {
    return true;
  }
  return null;
}

function matchBooleanIntegerEq(
  callSide: Node,
  boolSide: Node,
  value: Node,
  divisor: number,
  source: SourceCode,
): boolean | null {
  const boolVal = staticValue(earlierConstValue(boolSide, source))?.value;
  if (typeof boolVal !== "boolean") return null;
  const resolved = earlierConstValue(callSide, source);
  return resolved.type === "CallExpression" && isNumberIntegerCall(resolved, value, divisor, source) ? boolVal : null;
}

function isZeroDiffOrMod(expr: Node, zeroSide: Node, value: Node, divisor: number, source: SourceCode): boolean {
  if (numberOf(zeroSide, source) !== 0 || expr.type !== "BinaryExpression") return false;
  if (expr.operator === "%") return numberOf(expr.right, source) === 1 && sameScaledValue(expr.left, value, divisor, source);
  if (expr.operator !== "-") return false;
  const left = unwrapExpression(expr.left);
  const right = unwrapExpression(expr.right);
  return (sameScaledValue(left, value, divisor, source) && isWholeRoundingOf(right, value, divisor, source)) ||
    (sameScaledValue(right, value, divisor, source) && isWholeRoundingOf(left, value, divisor, source));
}

function isWholeRoundingOf(node: Node, value: Node, divisor: number, source: SourceCode): boolean {
  const resolved = earlierConstValue(node, source);
  if (resolved.type !== "CallExpression") return false;
  const method = mathMethod(resolved);
  const [arg] = resolved.arguments;
  return method !== null && (BIG_MATH_METHODS as readonly string[]).includes(method) &&
    arg !== undefined && sameScaledValue(arg, value, divisor, source);
}

function sameScaledValue(expr: Node, value: Node, divisor: number, source: SourceCode): boolean {
  const q = quotientOf(expr, source);
  return q.divisor === divisor && sameFormattedValue(q.value, value, source);
}

function unwrapNegations(node: Node, source: SourceCode): { readonly node: Node; readonly negated: boolean } {
  let current = earlierConstValue(unwrapExpression(node), source);
  let negated = false;
  while (current.type === "UnaryExpression" && current.operator === "!") {
    negated = !negated;
    current = earlierConstValue(unwrapExpression(current.argument), source);
  }
  return { node: current, negated };
}

function mathMethod(node: Node): string | null {
  return node.type === "CallExpression" && node.callee.type === "MemberExpression" && node.callee.object.type === "Identifier" &&
    node.callee.object.name === "Math" ? getPropertyName(node.callee) : null;
}

function roundingOf(call: ESTree.CallExpression): { readonly argument?: Node | undefined; readonly digits: number | null } {
  if (["ceil", "round"].includes(mathMethod(call) ?? "")) return { argument: call.arguments[0], digits: 0 };
  if (call.callee.type !== "MemberExpression" || getPropertyName(call.callee) !== "toFixed") return { digits: null };
  const digits = call.arguments.length > 0 ? staticValue(call.arguments[0])?.value : 0;
  return { argument: call.callee.object, digits: typeof digits === "number" && Number.isInteger(digits) && digits >= 0 && digits <= HUNDRED ? digits : null };
}

function numberOf(node: Node, source: SourceCode): number | null {
  const fixed = staticValue(node)?.value;
  if (typeof fixed === "number") return Number.isFinite(fixed) ? fixed : null;
  if (node.type === "BinaryExpression" && ["*", "/", "**", "+", "-"].includes(node.operator)) {
    const [left, right] = [numberOf(node.left, source), numberOf(node.right, source)];
    if (left === null || right === null) return null;
    const result = foldArithmetic(node.operator, left, right);
    return result !== null && Number.isFinite(result) ? result : null;
  }
  const resolved = earlierConstValue(node, source);
  return resolved === node ? null : numberOf(resolved, source);
}

function foldArithmetic(operator: ESTree.BinaryExpression["operator"], left: number, right: number): number | null {
  switch (operator) {
    case "*": return left * right;
    case "/": return right === 0 ? null : left / right;
    case "**": return left ** right;
    case "+": return left + right;
    case "-": return left - right;
    default: return null;
  }
}

function earlierConstValue(node: Node, source: SourceCode): Node {
  return node.type === "Identifier" ? stableConstInitializer(source, node)?.value ?? node : node;
}

function someNode(node: Node, source: SourceCode, test: (node: Node) => boolean): boolean {
  return test(node) || forEachAstChild(node, source.visitorKeys, (child) => someNode(child, source, test));
}

function quotientOf(node: Node, source: SourceCode): { readonly value: Node; readonly divisor: number } {
  // A name for a divided value stands for the division itself.
  const value = unwrapExpression(node);
  const math = earlierConstValue(value, source);
  if (math.type !== "BinaryExpression") return { value, divisor: 1 };
  if (math.operator === "/") {
    const factor = numberOf(math.right, source);
    if (factor === null || factor === 0) return { value, divisor: 1 };
    const inner = quotientOf(math.left, source);
    return { value: inner.value, divisor: inner.divisor * factor };
  }
  if (math.operator === "*") {
    const right = numberOf(math.right, source);
    if (right !== null && right !== 0) {
      const inner = quotientOf(math.left, source);
      return { value: inner.value, divisor: inner.divisor / right };
    }
    const left = numberOf(math.left, source);
    if (left !== null && left !== 0) {
      const inner = quotientOf(math.right, source);
      return { value: inner.value, divisor: inner.divisor / left };
    }
  }
  return { value, divisor: 1 };
}

function isSame(left: Node, right: Node, source: SourceCode): boolean {
  return textWithoutSpaces(left, source) === textWithoutSpaces(right, source);
}

function isOnStepGrid(node: Node, step: number, source: SourceCode): boolean {
  const fixed = numberOf(node, source);
  if (fixed === null) return false;
  const ratio = fixed / step;
  return Number.isFinite(ratio) && Math.abs(ratio - Math.round(ratio)) < 1e-9;
}

function wasRoundedTo(node: Node, step: number, source: SourceCode, seen: readonly string[] = []): boolean {
  let value = unwrapExpression(node);
  if (value.type === "UnaryExpression") {
    if (value.operator === "~") return 1 >= step * (1 - 1e-9);
    value = value.argument;
  }
  if (value.type === "CallExpression") value = unwrapNumberCast(value);
  if (value.type === "MemberExpression" && getPropertyName(value) === "length") return 1 >= step * (1 - 1e-9);
  const binResult = wasBinaryRoundedTo(value, step, source, seen);
  if (binResult !== null) return binResult;
  if (value.type === "CallExpression") {
    const mathResult = wasMathCallRoundedTo(value, step, source, seen);
    if (mathResult !== null) return mathResult;
  }
  if (value.type !== "Identifier" || seen.includes(value.name)) return false;
  const refs = findVariable(source.getScope(value), value.name)?.references ?? [];
  let hasWrite = false;
  for (const { writeExpr } of refs) {
    if (writeExpr == null) continue;
    hasWrite = true;
    if (!wasRoundedTo(writeExpr, step, source, [...seen, value.name])) return false;
  }
  return hasWrite;
}

function unwrapNumberCast(call: ESTree.CallExpression): Node {
  const isCast = (call.callee.type === "Identifier" && (call.callee.name === "Number" || call.callee.name === "parseFloat")) ||
    (call.callee.type === "MemberExpression" && call.callee.object.type === "Identifier" && call.callee.object.name === "Number" && getPropertyName(call.callee) === "parseFloat");
  return isCast ? (call.arguments[0] ?? call) : call;
}

function wasBinaryRoundedTo(value: Node, step: number, source: SourceCode, seen: readonly string[]): boolean | null {
  if (value.type !== "BinaryExpression") return null;
  if (BITWISE_INT_OPS.has(value.operator)) return 1 >= step * (1 - 1e-9);
  if (value.operator === "/") {
    const factor = numberOf(value.right, source);
    return factor !== null && factor > 0 ? wasRoundedTo(value.left, step * factor, source, seen) : null;
  }
  if (value.operator === "*") {
    const right = numberOf(value.right, source);
    if (right !== null && right > 0) return wasRoundedTo(value.left, step / right, source, seen);
    const left = numberOf(value.left, source);
    if (left !== null && left > 0) return wasRoundedTo(value.right, step / left, source, seen);
  }
  return null;
}

function wasMathCallRoundedTo(call: ESTree.CallExpression, step: number, source: SourceCode, seen: readonly string[]): boolean | null {
  if (isParseIntCall(call)) return 1 >= step * (1 - 1e-9);
  const method = mathMethod(call);
  if (method === "abs") {
    const [arg] = call.arguments;
    return arg !== undefined && wasRoundedTo(arg, step, source, seen);
  }
  if (method === "max" || method === "min") {
    return call.arguments.length > 0 &&
      call.arguments.every((arg) => isOnStepGrid(arg, step, source) || wasRoundedTo(arg, step, source, seen));
  }
  const digits = method === "floor" || method === "trunc" ? 0 : roundingOf(call).digits;
  return digits !== null ? 1 / 10 ** digits >= step * (1 - 1e-9) : null;
}

function isParseIntCall(call: ESTree.CallExpression): boolean {
  if (call.callee.type === "Identifier") return call.callee.name === "parseInt";
  return call.callee.type === "MemberExpression" && call.callee.object.type === "Identifier" &&
    call.callee.object.name === "Number" && getPropertyName(call.callee) === "parseInt";
}

function isCorrected(node: Node, full: number, source: SourceCode): boolean {
  const declarator = parentOf(outerWithChain(node));
  if (declarator?.type === "CallExpression" && mathMethod(declarator) === "min") return declarator.arguments.some((most) => (numberOf(most, source) ?? full) < full);
  return declarator?.type === "VariableDeclarator" && source.getDeclaredVariables(declarator).some(({ references }) => references.some(({ identifier }) => {
    const test = parentOf(identifier);
    return test?.type === "BinaryExpression" && /[<=>]/u.test(test.operator) && [test.left, test.right].some((side) => [full - 1, full].includes(numberOf(side, source) ?? 0));
  }));
}

function isSplitOff(total: Node, size: number, rest: Node, source: SourceCode): boolean {
  const whole = quotientOf(total, source);
  return someNode(enclosingFunction(rest) ?? source.ast, source, (node) => {
    const argument = ["floor", "trunc"].includes(mathMethod(node) ?? "") && node.type === "CallExpression" ? node.arguments[0] :
      node.type === "BinaryExpression" && node.operator === "|" ? node.left : undefined;
    const { value, divisor } = argument ? quotientOf(argument, source) : { value: node, divisor: 0 };
    const split = quotientOf(value.type === "BinaryExpression" && value.operator === "%" ? value.left : value, source);
    return divisor * split.divisor === size * whole.divisor && isSame(split.value, whole.value, source);
  });
}

function lowestChoice(node: Node, value: Node, source: SourceCode): Choice | null {
  let lowest: Choice | null = null;
  for (const { test, operator, small, big, hasExtraConjuncts } of conditionsAround(node, source)) {
    const bound = matchBound(test, operator, value, source);
    if (bound === null) continue;
    const testDivisor = quotientOf(bound.tested, source).divisor;
    const limit = (numberOf(bound.limitNode, source) ?? Infinity) * testDivisor;
    if (lowest === null || limit < lowest.limit) lowest = { limit, testDivisor, small, big, hasExtraConjuncts };
  }
  return lowest;
}

function limitsValue(tested: Node, value: Node, source: SourceCode): boolean {
  // A limit on the absolute value also limits the value itself.
  const size = quotientOf(tested, source).value;
  const absTested = unwrapAbs(size, source);
  const absValue = unwrapAbs(value, source);
  return isSame(size, value, source) || isSame(absTested, value, source) || isSame(size, absValue, source) || isSame(absTested, absValue, source);
}

function unwrapAbs(node: Node, source: SourceCode): Node {
  const resolved = earlierConstValue(node, source);
  if (resolved.type === "CallExpression" && mathMethod(resolved) === "abs") {
    const [arg] = resolved.arguments;
    if (arg !== undefined) return unwrapExpression(arg);
  }
  return node;
}

function conjuncts(node: Node, source: SourceCode): readonly Node[] {
  const value = earlierConstValue(unwrapExpression(node), source);
  return value.type === "LogicalExpression" && value.operator === "&&"
    ? [...conjuncts(value.left, source), ...conjuncts(value.right, source)]
    : [value];
}

function disjuncts(node: Node, source: SourceCode): readonly Node[] {
  const value = earlierConstValue(unwrapExpression(node), source);
  return value.type === "LogicalExpression" && value.operator === "||"
    ? [...disjuncts(value.left, source), ...disjuncts(value.right, source)]
    : [value];
}

function* conditionsAround(node: Node, source: SourceCode): Generator<Condition> {
  for (let child = node, parent = parentOf(node); parent !== null; child = parent, parent = parentOf(parent)) {
    if (parent.type === "ConditionalExpression" || parent.type === "IfStatement") yield* conditionOnBranch(parent, child, source);
    yield* guardsBefore(child, statementsOf(parent), source);
  }
}

function* conditionOnBranch(
  choice: ESTree.ConditionalExpression | ESTree.IfStatement,
  branch: Node,
  source: SourceCode,
): Generator<Condition> {
  const { test, consequent, alternate } = choice;
  if (branch === consequent) {
    const big = alternate ? [alternate] : codeAfterExit(choice, consequent);
    const parts = conjuncts(test, source);
    for (const part of parts) yield { test: part, operator: "<", small: [branch], big, hasExtraConjuncts: parts.length > 1 };
  }
  if (branch === alternate) {
    const parts = disjuncts(test, source);
    for (const part of parts) yield { test: part, operator: ">=", small: [branch], big: [consequent], hasExtraConjuncts: parts.length > 1 };
  }
}

function* guardsBefore(node: Node, statements: readonly Node[], source: SourceCode): Generator<Condition> {
  for (const guard of statements) {
    if (guard.type !== "IfStatement" || guard.range[1] > node.range[0]) continue;
    const small = codeAfterExit(guard, guard.consequent);
    if (small.length === 0) continue;
    const parts = disjuncts(guard.test, source);
    for (const part of parts) yield { test: part, operator: ">=", small, big: [guard.consequent], hasExtraConjuncts: parts.length > 1 };
  }
}

function codeAfterExit(statement: Node, branch: Node): readonly Node[] {
  if (!unconditionallyTerminates(branch)) return [];
  const statements = statementsOf(parentOf(statement) ?? statement);
  return statements.slice(statements.indexOf(statement) + 1);
}

function namesNextUnit({ small, big }: Choice, full: number, unit: number, rounding: Node, value: Node, source: SourceCode): boolean {
  const smallWords = wordsIn(small, source);
  // Words that both branches show, such as a currency, are not a unit.
  const isCurrency = (full >= 1000 || full === HUNDRED) && smallWords.isSubsetOf(wordsIn(big, source));
  const hasBig = (test: (node: Node) => boolean): boolean => big.some((side) => someNode(side, source, test));
  return smallWords.size > 0 && !isCurrency && !hasBig((node) => isSame(node, rounding, source)) &&
    hasBig((node) => {
      if (isInConditionTest(node)) return false;
      const q = quotientOf(node, source);
      return isSame(q.value, value, source) && q.divisor > unit;
    });
}

function isInConditionTest(node: Node): boolean {
  let current = outerWithChain(node);
  for (let parent = parentOf(current); parent !== null; current = outerWithChain(parent), parent = parentOf(current)) {
    if (
      (parent.type === "BinaryExpression" && COMPARISON_OPS.has(parent.operator)) ||
      ((parent.type === "ConditionalExpression" || parent.type === "IfStatement" || parent.type === "WhileStatement") && parent.test === current)
    ) {
      return true;
    }
    if (parent.type === "BlockStatement" || parent.type === "ReturnStatement") return false;
  }
  return false;
}

function wordsIn(nodes: readonly Node[], source: SourceCode): ReadonlySet<string> {
  const found: string[] = [];
  const collect = (node: Node): void => {
    if (node.type === "JSXAttribute") return;
    if (node.type === "TemplateElement") found.push(node.value.raw);
    else if (node.type === "JSXText" || (node.type === "Literal" && typeof node.value === "string")) found.push(String(node.value));
    else if (node.type === "MemberExpression" && parentOf(node)?.type !== "CallExpression") found.push(getPropertyName(node) ?? "");
    forEachAstChild(node, source.visitorKeys, collect);
  };
  nodes.forEach(collect);
  return new Set(found.join(" ").match(/\p{L}+/gu));
}

function unitAfter(node: Node, source: SourceCode): string {
  return /^[^`$;{}\n]*\}(?<unit>\s?\p{L}+)/u.exec(source.text.slice(node.range[1]))?.groups?.["unit"] ?? "";
}
