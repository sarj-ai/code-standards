/**
 * @fileoverview no-manual-currency-format — use `Intl.NumberFormat` with `style: "currency"`, not a currency sign beside `toLocaleString()` or a plain number formatter.
 *
 * Putting a currency prefix in front of `toLocaleString()` or a plain `Intl.NumberFormat` traps a minus sign after the
 * currency, and omitting fraction-digit options drops trailing zeros and lets `Intl` print up to three decimals.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapChain, unwrapExpression } from "../utils/ast.js";
import { ROUNDING_METHODS } from "../utils/built-in-names.js";
import {
  currencyPosition,
  type CurrencyPosition,
  isCurrencyFrontendFile,
  MENTIONS_CURRENCY,
  type Surroundings,
  surroundings,
} from "../utils/currency-context.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGlobalName, isIntl } from "../utils/intl.js";
import {
  behindConstants,
  enclosingFunction,
  isConstDeclaration,
  stableConstInitializer,
  stableValueBinding,
  typeOnlyReference,
} from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString, staticValue } from "../utils/static-string.js";

const NAME = "no-manual-currency-format";
const MAX_DEPTH = 6;
const MAX_BINDING_DEPTH = 3;
const UNDEFINED_GLOBAL: ReadonlySet<string> = new Set(["undefined"]);
const MATH_GLOBAL: ReadonlySet<string> = new Set(["Math"]);
const NUMBER_GLOBAL: ReadonlySet<string> = new Set(["Number"]);
const PARSE_INT_GLOBAL: ReadonlySet<string> = new Set(["parseInt"]);
const BIGINT_GLOBAL: ReadonlySet<string> = new Set(["BigInt"]);
const DATE_CONSTRUCTORS: ReadonlySet<string> = new Set(["Date", "TZDate"]);
const NON_NUMERIC_TYPE_NAMES: ReadonlySet<string> = new Set(["Date", "TZDate", "Array", "ReadonlyArray", "Set", "Map"]);
const MIN_MAX_METHODS: ReadonlySet<string> = new Set(["min", "max"]);
const INTEGER_PROPERTIES: ReadonlySet<string> = new Set(["length"]);
const BITWISE_OPERATORS: ReadonlySet<string> = new Set(["|", "&", "^", "<<", ">>", ">>>"]);
const INT_ARITHMETIC_OPERATORS: ReadonlySet<string> = new Set(["+", "-", "*"]);
const SKIPPED_STYLES: ReadonlySet<string> = new Set(["currency", "percent", "unit"]);
const FRACTION_KEYS: ReadonlySet<string> = new Set([
  "minimumFractionDigits",
  "maximumFractionDigits",
  "minimumSignificantDigits",
  "maximumSignificantDigits",
]);
const DATE_TIME_OPTION_KEYS: ReadonlySet<string> = new Set([
  "dateStyle",
  "timeStyle",
  "year",
  "month",
  "day",
  "weekday",
  "hour",
  "minute",
  "second",
  "timeZone",
  "era",
  "calendar",
  "hour12",
  "hourCycle",
  "fractionalSecondDigits",
  "dayPeriod",
  "timeZoneName",
]);
const DOLLAR_BEFORE = /\$$/u;
const DOLLAR_AFTER = /^\$/u;

type OptionsAnalysis =
  | { readonly kind: "plain"; readonly hasFractionPolicy: boolean; readonly hidesSign: boolean }
  | { readonly kind: "skip" }
  | { readonly kind: "unknown" };

interface MatchedFormatCall {
  readonly valueExpr: Node;
  readonly options: OptionsAnalysis;
}

interface DisplaySite {
  readonly position: CurrencyPosition;
  readonly anchors: readonly Node[];
}

interface GuardTarget {
  readonly path: string;
  readonly variable: TsVariable;
}

interface Comparison {
  readonly operator: ESTree.BinaryOperator;
  readonly bound: bigint | number;
}

type MessageId = "missingDecimals" | "prefixAndDecimals" | "prefixSign";
type SignGoal = "non-negative" | "strictly-negative";

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Format money with `Intl.NumberFormat` and `style: \"currency\"`, not a currency sign beside `toLocaleString()` or a plain number formatter.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      prefixAndDecimals:
        "A currency beside `toLocaleString()` or a plain `Intl.NumberFormat` places a minus sign after the currency (SAR -1,250) and drops trailing zeros (SAR 1,250.5) or prints up to three decimals. Use the app's shared money formatter, or `Intl.NumberFormat` with `style: \"currency\"` and explicit fraction digits.",
      prefixSign:
        "A currency prefix beside `toLocaleString()` or a plain `Intl.NumberFormat` places a minus sign after the currency (SAR -1,250.00). Use the app's shared money formatter, `Intl.NumberFormat` with `style: \"currency\"`, or split the sign before the currency with `Math.abs()`.",
      missingDecimals:
        "Formatting money without fraction-digit options drops trailing zeros (1,250.5 SAR) and prints up to three decimals (1,250.123 SAR). Set `minimumFractionDigits` and `maximumFractionDigits`, or use `Intl.NumberFormat` with `style: \"currency\"`.",
    },
  },
  createOnce(context) {
    let source: SourceCode;

    return {
      before() {
        source = context.sourceCode;
        const { text } = source;
        return (text.includes("toLocaleString") || text.includes("NumberFormat")) &&
          MENTIONS_CURRENCY.test(text) && isCurrencyFrontendFile(context);
      },
      CallExpression(node) {
        const matched = matchFormatCall(source, node);
        if (matched === null || matched.options.kind !== "plain") return;
        const sites = collectDisplaySites(source, node);
        if (sites.length === 0) return;
        const missingDecimalsBug = !matched.options.hasFractionPolicy && !isKnownInteger(source, matched.valueExpr, 0);
        const prefixSignBug = !matched.options.hidesSign && sites.some((site) =>
          site.position === "before" &&
          !isKnownNonNegative(source, matched.valueExpr, 0, site.anchors));
        const messageId = pickMessageId({ prefixSignBug, missingDecimalsBug });
        if (messageId !== null) context.report({ node, messageId });
      },
    };
  },
});

function collectDisplaySites(source: SourceCode, node: ESTree.CallExpression): DisplaySite[] {
  const shown = valueThroughExpression(node);
  const directText = surroundings(shown);
  if (directText !== null) {
    const position = validCurrencyPosition(source, directText);
    return position === null ? [] : [{ position, anchors: [] }];
  }
  const sites: DisplaySite[] = [];
  collectBoundDisplaySites({ source, expr: node, sites, anchors: [], seen: new Set(), depth: 0 });
  return sites;
}

function collectBoundDisplaySites({
  anchors,
  depth,
  expr,
  seen,
  sites,
  source,
}: {
  readonly source: SourceCode;
  readonly expr: Node;
  readonly sites: DisplaySite[];
  readonly anchors: readonly Node[];
  readonly seen: Set<TsVariable>;
  readonly depth: number;
}): void {
  if (depth >= MAX_BINDING_DEPTH) return;
  const root = valueThroughExpression(expr);
  const declarator = parentOf(root);
  if (declarator?.type !== "VariableDeclarator" || declarator.init !== root ||
    declarator.id.type !== "Identifier" || !isConstDeclaration(parentOf(declarator))) return;
  const variable = findVariable(source.getScope(declarator.id), declarator.id.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable) || seen.has(variable)) return;
  seen.add(variable);
  const declFn = enclosingFunction(declarator);
  try {
    for (const ref of variable.references) {
      if (ref.init === true || typeOnlyReference(ref) ||
        (enclosingFunction(ref.identifier) === declFn && ref.identifier.range[0] <= declarator.range[1])) continue;
      const nextAnchors = [...anchors, ref.identifier];
      const shown = valueThroughExpression(ref.identifier);
      const text = surroundings(shown);
      if (text !== null) {
        const position = validCurrencyPosition(source, text);
        if (position !== null) sites.push({ position, anchors: nextAnchors });
        continue;
      }
      collectBoundDisplaySites({ source, expr: ref.identifier, sites, anchors: nextAnchors, seen, depth: depth + 1 });
    }
  } finally {
    seen.delete(variable);
  }
}

function valueThroughExpression(target: Node): Node {
  let node = outerExpression(target);
  for (;;) {
    const parent = parentOf(node);
    const passesThrough = parent?.type === "ChainExpression" ||
      (parent?.type === "LogicalExpression" && (parent.operator !== "&&" || parent.right === node)) ||
      (parent?.type === "ConditionalExpression" && parent.test !== node);
    if (parent === null || !passesThrough) return node;
    node = outerExpression(parent);
  }
}

function validCurrencyPosition(source: SourceCode, text: Surroundings): CurrencyPosition | null {
  const position = currencyPosition(text, source);
  if (position === "before" && DOLLAR_BEFORE.test(text.before) && DOLLAR_AFTER.test(text.after)) return null;
  return position;
}

function pickMessageId({
  missingDecimalsBug,
  prefixSignBug,
}: {
  readonly missingDecimalsBug: boolean;
  readonly prefixSignBug: boolean;
}): MessageId | null {
  if (prefixSignBug && missingDecimalsBug) return "prefixAndDecimals";
  if (prefixSignBug) return "prefixSign";
  return missingDecimalsBug ? "missingDecimals" : null;
}

function matchFormatCall(source: SourceCode, node: ESTree.CallExpression): MatchedFormatCall | null {
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  if (method === "toLocaleString") return matchToLocaleString(source, node, callee.object);
  if (method === "format") return matchNumberFormatCall(source, node, callee.object);
  return null;
}

function matchToLocaleString(
  source: SourceCode,
  node: ESTree.CallExpression,
  receiver: Node,
): MatchedFormatCall | null {
  if (node.arguments.length > 2 || node.arguments.some((argument) => argument.type === "SpreadElement") ||
    isNonNumericReceiver(source, receiver)) return null;
  const optionsArg = node.arguments[1];
  const options = optionsArg === undefined
    ? { kind: "plain" as const, hasFractionPolicy: false, hidesSign: false }
    : inspectOptions(source, optionsArg, true, 0);
  return { valueExpr: receiver, options };
}

function matchNumberFormatCall(
  source: SourceCode,
  node: ESTree.CallExpression,
  receiver: Node,
): MatchedFormatCall | null {
  if (node.arguments.length !== 1) return null;
  const [argument] = node.arguments;
  if (argument === undefined || argument.type === "SpreadElement") return null;
  const formatter = behindConstants(receiver, source);
  if ((formatter.type !== "NewExpression" && formatter.type !== "CallExpression") ||
    formatter.arguments.some((entry) => entry.type === "SpreadElement")) return null;
  const ctorCallee = unwrapExpression(formatter.callee);
  if (ctorCallee.type !== "MemberExpression" || getPropertyName(ctorCallee) !== "NumberFormat" ||
    !isIntl(source, ctorCallee.object)) return null;
  const optionsArg = formatter.arguments[1];
  const options = optionsArg === undefined
    ? { kind: "plain" as const, hasFractionPolicy: false, hidesSign: false }
    : inspectOptions(source, optionsArg, false, 0);
  return { valueExpr: argument, options };
}

function inspectOptions(
  source: SourceCode,
  node: Node,
  rejectDateTimeOptions: boolean,
  depth: number,
): OptionsAnalysis {
  if (depth > MAX_DEPTH) return { kind: "unknown" };
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "ConditionalExpression") {
    return combineConditionalOptions(
      inspectOptions(source, unwrapped.consequent, rejectDateTimeOptions, depth + 1),
      inspectOptions(source, unwrapped.alternate, rejectDateTimeOptions, depth + 1),
    );
  }
  if (isUndefinedExpression(source, unwrapped)) return { kind: "plain", hasFractionPolicy: false, hidesSign: false };
  if (unwrapped.type === "ObjectExpression") return inspectObjectOptions(source, unwrapped, rejectDateTimeOptions, depth);
  if (unwrapped.type === "Identifier" && !isOptionsPotentiallyMutated(source, unwrapped)) {
    const initial = stableConstInitializer(source, unwrapped);
    if (initial !== null) return inspectOptions(source, initial.value, rejectDateTimeOptions, depth + 1);
  }
  return { kind: "unknown" };
}

function combineConditionalOptions(left: OptionsAnalysis, right: OptionsAnalysis): OptionsAnalysis {
  if (left.kind !== "plain" || right.kind !== "plain") return { kind: "unknown" };
  return {
    kind: "plain",
    hasFractionPolicy: left.hasFractionPolicy || right.hasFractionPolicy,
    hidesSign: left.hidesSign || right.hidesSign,
  };
}

function isOptionsPotentiallyMutated(
  source: SourceCode,
  identifier: Identifier,
  visited: Set<TsVariable> = new Set(),
): boolean {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  if (variable === null || !stableValueBinding(variable)) return true;
  if (visited.has(variable)) return false;
  visited.add(variable);
  return variable.references.some((reference) => {
    if (reference.init === true || typeOnlyReference(reference)) return false;
    return !isSafeOptionsRead(source, outerExpression(reference.identifier), visited, 0);
  });
}

function isSafeOptionsRead(source: SourceCode, use: Node, visited: Set<TsVariable>, depth: number): boolean {
  if (depth > MAX_DEPTH) return false;
  const parent = parentOf(use);
  if (parent === null) return false;
  if (parent.type === "SpreadElement") return parentOf(parent)?.type === "ObjectExpression";
  if (parent.type === "ConditionalExpression" && parent.test !== use) {
    return isSafeOptionsRead(source, outerExpression(parent), visited, depth + 1);
  }
  if (parent.type === "VariableDeclarator" && parent.init === use &&
    parent.id.type === "Identifier" && isConstDeclaration(parentOf(parent))) {
    return !isOptionsPotentiallyMutated(source, parent.id, visited);
  }
  if ((parent.type === "CallExpression" || parent.type === "NewExpression") && parent.arguments[1] === use) {
    const callee = unwrapExpression(parent.callee);
    if (callee.type !== "MemberExpression") return false;
    const method = getPropertyName(callee);
    return (method === "toLocaleString" && parent.type === "CallExpression") ||
      (method === "NumberFormat" && isIntl(source, callee.object));
  }
  return false;
}

function inspectObjectOptions(
  source: SourceCode,
  object: ESTree.ObjectExpression,
  rejectDateTimeOptions: boolean,
  depth: number,
): OptionsAnalysis {
  const properties = collectStaticProperties(source, object, depth);
  if (properties === null) return { kind: "unknown" };
  if (rejectDateTimeOptions && [...properties.entries()].some(([key, value]) =>
    DATE_TIME_OPTION_KEYS.has(key) && !isUndefinedExpression(source, unwrapExpression(value)))) {
    return { kind: "skip" };
  }
  const styleNode = properties.get("style");
  if (styleNode !== undefined && !isUndefinedExpression(source, unwrapExpression(styleNode))) {
    const style = staticString(behindConstants(styleNode, source));
    if (style === null) return { kind: "unknown" };
    if (SKIPPED_STYLES.has(style)) return { kind: "skip" };
  }
  const notationNode = properties.get("notation");
  const notationIsDefined = notationNode !== undefined && !isUndefinedExpression(source, unwrapExpression(notationNode));
  const notation = notationIsDefined ? staticString(behindConstants(notationNode, source)) : null;
  const signDisplayNode = properties.get("signDisplay");
  const signIsDefined = signDisplayNode !== undefined && !isUndefinedExpression(source, unwrapExpression(signDisplayNode));
  const signDisplay = signIsDefined ? staticString(behindConstants(signDisplayNode, source)) : null;
  const hasFractionPolicy = (notationIsDefined && (notation === "compact" || notation === null)) ||
    [...properties.entries()].some(([key, value]) =>
      FRACTION_KEYS.has(key) && !isUndefinedExpression(source, unwrapExpression(value)));
  const hidesSign = signIsDefined && (signDisplay === "never" || signDisplay === null);
  return { kind: "plain", hasFractionPolicy, hidesSign };
}

function collectStaticProperties(
  source: SourceCode,
  object: ESTree.ObjectExpression,
  depth: number,
): Map<string, Node> | null {
  if (depth > MAX_DEPTH) return null;
  const result = new Map<string, Node>();
  for (const entry of object.properties) {
    if (entry.type === "SpreadElement") {
      const spreadTarget = resolveImmutableObject(source, entry.argument);
      if (spreadTarget === null || spreadTarget === "undefined") return null;
      const nested = collectStaticProperties(source, spreadTarget, depth + 1);
      if (nested === null) return null;
      for (const [key, val] of nested) result.set(key, val);
      continue;
    }
    if (entry.kind !== "init") return null;
    const name = getPropertyName(entry);
    if (name === null) return null;
    result.set(name, entry.value);
  }
  return result;
}

function resolveImmutableObject(source: SourceCode, node: Node): ESTree.ObjectExpression | "undefined" | null {
  let current = unwrapExpression(node);
  for (let step = 0; step <= MAX_DEPTH; step++) {
    if (isUndefinedExpression(source, current)) return "undefined";
    if (current.type === "ObjectExpression") return current;
    if (current.type !== "Identifier" || isOptionsPotentiallyMutated(source, current)) return null;
    const initial = stableConstInitializer(source, current);
    if (initial === null) return null;
    current = unwrapExpression(initial.value);
  }
  return null;
}

function isUndefinedExpression(source: SourceCode, node: Node): boolean {
  return isGlobalName(source, node, UNDEFINED_GLOBAL) ||
    (node.type === "UnaryExpression" && node.operator === "void");
}

function isNonNumericReceiver(source: SourceCode, node: Node): boolean {
  let current = node;
  for (let step = 0; step < MAX_DEPTH; step += 1) {
    if (hasNonNumericAssertion(current)) return true;
    const unwrapped = unwrapChain(current);
    if (staticString(unwrapped) !== null || unwrapped.type === "ArrayExpression") return true;
    if (unwrapped.type === "NewExpression") {
      const callee = unwrapExpression(unwrapped.callee);
      return callee.type === "Identifier" && DATE_CONSTRUCTORS.has(callee.name);
    }
    if (unwrapped.type !== "Identifier") return false;
    if (hasDeclaredNonNumericType(source, unwrapped)) return true;
    const resolved = stableConstInitializer(source, unwrapped);
    if (resolved === null) return false;
    current = resolved.value;
  }
  return false;
}

function hasNonNumericAssertion(node: Node): boolean {
  let current: Node = node;
  for (;;) {
    if (current.type === "TSAsExpression" || current.type === "TSTypeAssertion" || current.type === "TSSatisfiesExpression") {
      if (isNonNumericType(current.typeAnnotation)) return true;
      current = current.expression;
      continue;
    }
    if (current.type === "TSNonNullExpression" || current.type === "ChainExpression") {
      current = current.expression;
      continue;
    }
    return false;
  }
}

function hasDeclaredNonNumericType(source: SourceCode, identifier: Identifier): boolean {
  const typeNode = declaredTypeAnnotation(source, identifier);
  return typeNode !== null && isNonNumericType(typeNode);
}

function declaredTypeAnnotation(
  source: SourceCode,
  identifier: Identifier,
): ESTree.TSTypeAnnotation["typeAnnotation"] | null {
  const variable = findVariable(source.getScope(identifier), identifier.name);
  const id = variable?.defs[0]?.name;
  if (id === undefined) return null;
  const direct = "typeAnnotation" in id ? id.typeAnnotation : undefined;
  if (direct != null) return direct.typeAnnotation;
  return destructuredPropertyType(id);
}

function destructuredPropertyType(id: Node): ESTree.TSTypeAnnotation["typeAnnotation"] | null {
  const idParent = parentOf(id);
  const binding = idParent?.type === "AssignmentPattern" && idParent.left === id ? idParent : id;
  const prop = parentOf(binding);
  const pattern = prop === null ? null : parentOf(prop);
  if (prop?.type !== "Property" || prop.value !== binding || pattern?.type !== "ObjectPattern") return null;
  const propName = propertyKeyName(prop);
  const patternType = "typeAnnotation" in pattern ? pattern.typeAnnotation?.typeAnnotation : undefined;
  if (propName === null || patternType?.type !== "TSTypeLiteral") return null;
  for (const member of patternType.members) {
    if (member.type === "TSPropertySignature" && propertyKeyName(member) === propName) {
      return member.typeAnnotation?.typeAnnotation ?? null;
    }
  }
  return null;
}

function propertyKeyName(node: { readonly computed: boolean; readonly key: Node }): string | null {
  if (!node.computed && node.key.type === "Identifier") return node.key.name;
  return staticString(node.key);
}

function isNonNumericType(typeNode: ESTree.TSTypeAnnotation["typeAnnotation"]): boolean {
  if (typeNode.type === "TSStringKeyword" || typeNode.type === "TSArrayType" || typeNode.type === "TSTupleType") {
    return true;
  }
  if (typeNode.type === "TSTypeReference" && typeNode.typeName.type === "Identifier") {
    return NON_NUMERIC_TYPE_NAMES.has(typeNode.typeName.name);
  }
  if (typeNode.type === "TSUnionType") {
    const nonNullish = typeNode.types.filter((member) =>
      member.type !== "TSNullKeyword" && member.type !== "TSUndefinedKeyword");
    return nonNullish.length > 0 && nonNullish.every((member) => isNonNumericType(member));
  }
  return false;
}

function isKnownNonNegative(source: SourceCode, expr: Node, depth: number, anchors: readonly Node[]): boolean {
  if (depth > MAX_DEPTH) return false;
  const unwrapped = unwrapChain(expr);
  const literal = staticNumericOrBigInt(unwrapped);
  if (literal !== null) return isNonNegativeNumber(literal);
  if (isGuardedSign(source, unwrapped, "non-negative", anchors)) return true;
  if (unwrapped.type === "Identifier") {
    const resolved = behindConstants(unwrapped, source);
    return resolved !== unwrapped && isKnownNonNegative(source, resolved, depth + 1, anchors);
  }
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "-") {
    return isGuardedSign(source, unwrapChain(unwrapped.argument), "strictly-negative", anchors);
  }
  if (unwrapped.type === "MemberExpression") {
    const prop = getPropertyName(unwrapped);
    return prop !== null && INTEGER_PROPERTIES.has(prop);
  }
  if (unwrapped.type === "CallExpression") return isNonNegativeCall(source, unwrapped, depth, anchors);
  if (unwrapped.type === "ConditionalExpression") {
    return isKnownNonNegative(source, unwrapped.consequent, depth + 1, anchors) &&
      isKnownNonNegative(source, unwrapped.alternate, depth + 1, anchors);
  }
  return unwrapped.type === "LogicalExpression" && (unwrapped.operator === "??" || unwrapped.operator === "||") &&
    isKnownNonNegative(source, unwrapped.left, depth + 1, anchors) &&
    isKnownNonNegative(source, unwrapped.right, depth + 1, anchors);
}

function isNonNegativeCall(
  source: SourceCode,
  call: ESTree.CallExpression,
  depth: number,
  anchors: readonly Node[],
): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || !isGlobalName(source, unwrapExpression(callee.object), MATH_GLOBAL)) {
    return false;
  }
  const method = getPropertyName(callee);
  switch (method) {
    case "abs":
      return call.arguments.length === 1;
    case "max":
      return call.arguments.some((arg) => arg.type !== "SpreadElement" && isKnownNonNegative(source, arg, depth + 1, anchors));
    case "min":
      return call.arguments.length > 0 &&
        call.arguments.every((arg) => arg.type !== "SpreadElement" && isKnownNonNegative(source, arg, depth + 1, anchors));
    default: {
      if (method === null || !ROUNDING_METHODS.has(method) || call.arguments.length !== 1) return false;
      const [arg] = call.arguments;
      return arg !== undefined && arg.type !== "SpreadElement" && isKnownNonNegative(source, arg, depth + 1, anchors);
    }
  }
}

function isGuardedSign(source: SourceCode, targetNode: Node, goal: SignGoal, anchors: readonly Node[]): boolean {
  const target = resolveGuardTarget(source, targetNode);
  if (target === null) return false;
  const allowStatements = targetNode.type === "Identifier";
  if (isGuardedAtNode({ source, startNode: targetNode, target, allowStatements, goal })) return true;
  if (!allowStatements) return false;
  return anchors.some((anchor) =>
    isGuardedAtNode({ source, startNode: anchor, target, allowStatements: true, goal }));
}

function isGuardedAtNode({
  allowStatements,
  goal,
  source,
  startNode,
  target,
}: {
  readonly source: SourceCode;
  readonly startNode: Node;
  readonly target: GuardTarget;
  readonly allowStatements: boolean;
  readonly goal: SignGoal;
}): boolean {
  let current: Node = outerExpression(startNode);
  const stopAtAnyFunction = !allowStatements;
  for (let parent = parentOf(current); parent !== null; parent = parentOf(current)) {
    if (parent.type === "FunctionDeclaration" ||
      (stopAtAnyFunction && (parent.type === "ArrowFunctionExpression" || parent.type === "FunctionExpression"))) {
      return false;
    }
    if (parentProvesSign({ source, parent, current, target, allowStatements, goal })) return true;
    current = parent;
  }
  return false;
}

function resolveGuardTarget(source: SourceCode, targetNode: Node): GuardTarget | null {
  const path = staticValuePath(targetNode);
  const rootId = path === null ? null : rootIdentifier(targetNode);
  const variable = rootId === null ? null : findVariable(source.getScope(rootId), rootId.name);
  if (path === null || variable === null || !stableValueBinding(variable)) return null;
  return { path, variable };
}

function parentProvesSign({
  allowStatements,
  current,
  goal,
  parent,
  source,
  target,
}: {
  readonly source: SourceCode;
  readonly parent: Node;
  readonly current: Node;
  readonly target: GuardTarget;
  readonly allowStatements: boolean;
  readonly goal: SignGoal;
}): boolean {
  if (parent.type === "ConditionalExpression" || (allowStatements && parent.type === "IfStatement")) {
    return (parent.consequent === current && provesSignWhenTrue(source, parent.test, target, goal)) ||
      (parent.alternate === current && provesSignWhenFalse(source, parent.test, target, goal));
  }
  if (parent.type === "LogicalExpression" && parent.right === current) {
    return (parent.operator === "&&" && provesSignWhenTrue(source, parent.left, target, goal)) ||
      (parent.operator === "||" && provesSignWhenFalse(source, parent.left, target, goal));
  }
  return allowStatements && parent.type === "BlockStatement" &&
    hasEarlierExitGuard(source, parent.body, current.range[0], target, goal);
}

function rootIdentifier(node: Node): Identifier | null {
  let current = unwrapChain(node);
  while (current.type === "MemberExpression") current = unwrapChain(current.object);
  return current.type === "Identifier" ? current : null;
}

function staticValuePath(node: Node): string | null {
  const unwrapped = unwrapChain(node);
  if (unwrapped.type === "Identifier") return unwrapped.name;
  if (unwrapped.type !== "MemberExpression") return null;
  const prop = getPropertyName(unwrapped);
  const base = prop === null ? null : staticValuePath(unwrapped.object);
  return base === null ? null : `${base}.${prop}`;
}

function hasEarlierExitGuard(
  source: SourceCode,
  statements: readonly ESTree.Statement[],
  position: number,
  target: GuardTarget,
  goal: SignGoal,
): boolean {
  for (const statement of statements) {
    if (statement.range[0] >= position) break;
    if (statement.type === "IfStatement" &&
      alwaysExits(statement.consequent) && provesSignWhenFalse(source, statement.test, target, goal)) {
      return true;
    }
  }
  return false;
}

function alwaysExits(statement: ESTree.Statement): boolean {
  if (statement.type === "ReturnStatement" || statement.type === "ThrowStatement" ||
    statement.type === "ContinueStatement" || statement.type === "BreakStatement") return true;
  if (statement.type === "BlockStatement") return statement.body.some((child) => alwaysExits(child));
  if (statement.type === "IfStatement" && statement.alternate !== null) {
    return alwaysExits(statement.consequent) && alwaysExits(statement.alternate);
  }
  return false;
}

function provesSignWhenTrue(source: SourceCode, test: Node, target: GuardTarget, goal: SignGoal): boolean {
  const node = unwrapExpression(test);
  if (node.type === "LogicalExpression" && node.operator === "&&") {
    return provesSignWhenTrue(source, node.left, target, goal) || provesSignWhenTrue(source, node.right, target, goal);
  }
  if (node.type === "UnaryExpression" && node.operator === "!") {
    return provesSignWhenFalse(source, node.argument, target, goal);
  }
  const comparison = compareAgainstBound(source, node, target);
  if (comparison === null) return false;
  if (goal === "non-negative") {
    return (comparison.operator === ">=" || comparison.operator === ">" || comparison.operator === "===") &&
      isAtLeastZero(comparison.bound);
  }
  return (comparison.operator === "<" && isAtMostZero(comparison.bound)) ||
    ((comparison.operator === "<=" || comparison.operator === "===") && isBelowZero(comparison.bound));
}

function provesSignWhenFalse(source: SourceCode, test: Node, target: GuardTarget, goal: SignGoal): boolean {
  const node = unwrapExpression(test);
  if (node.type === "LogicalExpression" && node.operator === "||") {
    return provesSignWhenFalse(source, node.left, target, goal) || provesSignWhenFalse(source, node.right, target, goal);
  }
  if (node.type === "UnaryExpression" && node.operator === "!") {
    return provesSignWhenTrue(source, node.argument, target, goal);
  }
  const comparison = compareAgainstBound(source, node, target);
  if (comparison === null) return false;
  if (goal === "non-negative") {
    return (comparison.operator === "<" || comparison.operator === "<=") && isAtLeastZero(comparison.bound);
  }
  return (comparison.operator === ">=" && isAtMostZero(comparison.bound)) ||
    (comparison.operator === ">" && isBelowZero(comparison.bound));
}

function compareAgainstBound(source: SourceCode, node: Node, target: GuardTarget): Comparison | null {
  if (node.type !== "BinaryExpression") return null;
  if (matchesGuardTarget(source, node.left, target)) {
    const rhs = staticNumericOrBigInt(node.right);
    return rhs === null ? null : { operator: node.operator, bound: rhs };
  }
  if (matchesGuardTarget(source, node.right, target)) {
    const lhs = staticNumericOrBigInt(node.left);
    const flipped = flipComparison(node.operator);
    return lhs === null || flipped === null ? null : { operator: flipped, bound: lhs };
  }
  return null;
}

function matchesGuardTarget(source: SourceCode, node: Node, target: GuardTarget): boolean {
  if (staticValuePath(node) !== target.path) return false;
  const rootId = rootIdentifier(node);
  return rootId !== null && findVariable(source.getScope(rootId), rootId.name) === target.variable;
}

function isAtLeastZero(value: bigint | number): boolean {
  return typeof value === "bigint" ? value >= 0n : value >= 0;
}

function isAtMostZero(value: bigint | number): boolean {
  return typeof value === "bigint" ? value <= 0n : value <= 0;
}

function isBelowZero(value: bigint | number): boolean {
  return typeof value === "bigint" ? value < 0n : value < 0;
}

function flipComparison(operator: ESTree.BinaryOperator): ESTree.BinaryOperator | null {
  switch (operator) {
    case "<":
      return ">";
    case "<=":
      return ">=";
    case ">":
      return "<";
    case ">=":
      return "<=";
    case "===":
      return operator;
    default:
      return null;
  }
}

function isKnownInteger(source: SourceCode, expr: Node, depth: number): boolean {
  if (depth > MAX_DEPTH) return false;
  const unwrapped = unwrapChain(expr);
  const literal = staticNumericOrBigInt(unwrapped);
  if (literal !== null) return typeof literal === "bigint" || Number.isInteger(literal);
  if (unwrapped.type === "Identifier") {
    if (isDeclaredBigInt(source, unwrapped)) return true;
    const resolved = behindConstants(unwrapped, source);
    return resolved !== unwrapped && isKnownInteger(source, resolved, depth + 1);
  }
  if (unwrapped.type === "MemberExpression") {
    const prop = getPropertyName(unwrapped);
    return prop !== null && INTEGER_PROPERTIES.has(prop);
  }
  if (unwrapped.type === "CallExpression") return isIntegerCall(source, unwrapped, depth);
  return isIntegerCompound(source, unwrapped, depth);
}

function isDeclaredBigInt(source: SourceCode, identifier: Identifier): boolean {
  const typeNode = declaredTypeAnnotation(source, identifier);
  return typeNode !== null && isBigIntType(typeNode);
}

function isBigIntType(typeNode: ESTree.TSTypeAnnotation["typeAnnotation"]): boolean {
  if (typeNode.type === "TSBigIntKeyword") return true;
  if (typeNode.type === "TSUnionType") {
    const nonNullish = typeNode.types.filter((member) =>
      member.type !== "TSNullKeyword" && member.type !== "TSUndefinedKeyword");
    return nonNullish.length > 0 && nonNullish.every((member) => isBigIntType(member));
  }
  return false;
}

function isIntegerCompound(source: SourceCode, node: Node, depth: number): boolean {
  if (node.type === "UnaryExpression") {
    return node.operator === "~" ||
      ((node.operator === "+" || node.operator === "-") && isKnownInteger(source, node.argument, depth + 1));
  }
  if (node.type === "BinaryExpression") {
    return BITWISE_OPERATORS.has(node.operator) ||
      (INT_ARITHMETIC_OPERATORS.has(node.operator) &&
        isKnownInteger(source, node.left, depth + 1) && isKnownInteger(source, node.right, depth + 1));
  }
  if (node.type === "ConditionalExpression") {
    return isKnownInteger(source, node.consequent, depth + 1) && isKnownInteger(source, node.alternate, depth + 1);
  }
  return node.type === "LogicalExpression" && (node.operator === "??" || node.operator === "||") &&
    isKnownInteger(source, node.left, depth + 1) && isKnownInteger(source, node.right, depth + 1);
}

function isIntegerCall(source: SourceCode, call: ESTree.CallExpression, depth: number): boolean {
  const callee = unwrapExpression(call.callee);
  if (isGlobalName(source, callee, PARSE_INT_GLOBAL) || isGlobalName(source, callee, BIGINT_GLOBAL)) return true;
  if (callee.type !== "MemberExpression") return false;
  const obj = unwrapExpression(callee.object);
  const method = getPropertyName(callee);
  if (method === "parseInt" && isGlobalName(source, obj, NUMBER_GLOBAL)) return true;
  if (!isGlobalName(source, obj, MATH_GLOBAL) || method === null) return false;
  if (ROUNDING_METHODS.has(method)) return true;
  if (method === "abs" && call.arguments.length === 1) {
    const [arg] = call.arguments;
    return arg !== undefined && arg.type !== "SpreadElement" && isKnownInteger(source, arg, depth + 1);
  }
  if (MIN_MAX_METHODS.has(method) && call.arguments.length > 0) {
    return call.arguments.every((arg) => arg.type !== "SpreadElement" && isKnownInteger(source, arg, depth + 1));
  }
  return false;
}

function staticNumericOrBigInt(node: Node): bigint | number | null {
  const unwrapped = unwrapExpression(node);
  if (unwrapped.type === "Literal" && typeof unwrapped.value === "bigint") return unwrapped.value;
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "-") {
    const inner = staticNumericOrBigInt(unwrapped.argument);
    return inner === null ? null : -inner;
  }
  if (unwrapped.type === "UnaryExpression" && unwrapped.operator === "+") {
    const inner = staticValue(unwrapped.argument)?.value;
    return typeof inner === "number" ? inner : null;
  }
  const value = staticValue(unwrapped)?.value;
  return typeof value === "number" || typeof value === "bigint" ? value : null;
}

function isNonNegativeNumber(value: bigint | number): boolean {
  return typeof value === "bigint" ? value >= 0n : value >= 0 && !Object.is(value, -0);
}
