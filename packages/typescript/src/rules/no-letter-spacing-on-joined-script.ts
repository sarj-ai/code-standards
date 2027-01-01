/**
 * @fileoverview no-letter-spacing-on-joined-script — joined Arabic letters must not be pulled apart by letter-spacing.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsDefinition, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isFunction, outerExpression, parentOf, unconditionallyTerminates, unwrapChain, variablesIn } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { tagOf } from "../utils/jsx-accessibility.js";
import { declaredBinding } from "../utils/private-function.js";
import { behindConstants, enclosingFunction, isConstDeclaration, stableFunction, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, scopedStaticString, staticPropertyName, staticValue } from "../utils/static-string.js";
import { classTokens, collectClassFragments, effectiveClassNameAttribute, tailwindBase, tailwindVariantPrefix } from "../utils/tailwind-fragments.js";
import { isProductCode } from "./_server-reads.js";

const NAME = "no-letter-spacing-on-joined-script";
// A letter that joins the next one, marks such as shadda, and a letter that accepts the join: `دار` has no such pair.
const JOINED = /[\u0620\u0626\u0628\u062A-\u062E\u0633-\u063F\u0640-\u0647\u0649\u064A\u0679-\u0687\u069A-\u06BF\u06C1\u06C2\u06CC\u06CE\u06D0\u06D1]\p{M}*[\u0622-\u064A\u0671-\u06D3]/u;
const POSITIVE_CLASS = /^(?:tracking-(?:wide|wider|widest|\[(?:length:)?(?<value>[^\]]+)\])|\[letter-spacing:(?<property>[^\]]+)\])$/u;
const RESET_CLASS = /^(?:tracking-(?:normal|tight|tighter)|-tracking-(?:normal|wide|wider|widest|\[(?:length:)?(?<neg>[^\]]+)\])|tracking-\[(?:length:)?(?<value>[^\]]+)\]|\[letter-spacing:(?<property>[^\]]+)\])$/u;
const POSITIVE_LENGTH = /^\+?(?=[\d.]*[1-9])(?:\d+\.?\d*|\.\d+)(?:em|rem|px|pt|ch|ex|vw)$/u;
const ZERO_LENGTH = /^[+-]?(?:0+(?:\.0*)?|\.0+)(?:em|rem|px|pt|ch|ex|vw)?$/u;
const RESET_LENGTH = /^(?:normal|initial|[+-]?(?:0+(?:\.0*)?|\.0+)(?:em|rem|px|pt|ch|ex|vw)?|-(?=[\d.]*[1-9])(?:\d+\.?\d*|\.\d+)(?:em|rem|px|pt|ch|ex|vw))$/u;
// Other variants, such as `before:` or `[&_th]:`, style something else than the element's text.
const OWN_TEXT_VARIANTS = /^(?:(?:rtl|dark|hover|focus|focus-visible|focus-within|active|disabled|group-hover|(?:max-|min-)?(?:sm|md|lg|xl|\dxl)):)*$/u;
const REACHES_ARABIC = /^(?:rtl|\[(?:\[dir=["']?rtl["']?\]_&|&?\[dir=["']?rtl["']?\]|dir=["']?rtl["']?|&?:dir\(rtl\)|&?:lang\(["']?ar(?:-[a-z]{2,4})?["']?\))\]):$/iu;
const RTL_VARIANT_PART = /(?:^|:)(?:rtl|\[(?:\[dir=["']?rtl["']?\]_&|&?\[dir=["']?rtl["']?\]|dir=["']?rtl["']?|&?:dir\(rtl\)|&?:lang\(["']?ar(?:-[a-z]{2,4})?["']?\))\]):/iu;
const LANGUAGE = /\b(?:ar|arabic|dir|direction|en|english|lang|language|latin|locale|ltr|rtl)\b/u;
const RECORD_LANGUAGE_KEY = /\b(?:ar|arabic|en|english|lang|language|locale)\b/u;
const RECORD_DIRECTION_KEY = /\b(?:dir|direction|ltr|rtl)\b/u;
const LANGUAGE_PROP_KEY = /^(?:ar|en)(?:[-_][a-z]{2,4})?$|^(?:arabic|english)$/iu;
const DIRECTION_PROP_KEY = /^(?:ltr|rtl)$/iu;
const TRANSLATION_CALLEE = /^(?:t|tx|tr|i18n|l10n|localize|translate|(?:t|tx|tr|pick|get)(?:Lang|Locale|Bi|Bilingual|Localized|Translated))$/iu;
const CLASS_PROP_NAME = /^(?:className|[a-z]\w*Class(?:Name)?)$/u;
const NOT_RENDERED = /^(?:option|script|style|template|title)$/u;
const ARRAY_ITERATORS: ReadonlySet<string> = new Set(["flatMap", "map"]);
const ARRAY_PASSTHROUGH: ReadonlySet<string> = new Set(["toReversed", "toSorted"]);
const COMPONENT_WRAPPERS: ReadonlySet<string> = new Set(["forwardRef", "memo"]);
const MAX_VISITS = 256;
const MAX_OBJECT_DEPTH = 4;

type FunctionNode = ESTree.Function | ESTree.ArrowFunctionExpression;
type ConditionMode = "falsy" | "nullish" | "truthy";
type MatchMode = "all" | "any";
type ResetOrderMode = "after" | "override";
type LanguageGuardMode = "bilingual" | "literal";

const LOGICAL_LEFT_MODE: Readonly<Record<ESTree.LogicalExpression["operator"], ConditionMode>> = {
  "&&": "truthy",
  "||": "falsy",
  "??": "nullish",
};

interface Spacing {
  readonly node: Node;
  readonly reportNode: Node | null;
  readonly label: string;
  readonly variant: string;
  readonly isPositive: boolean;
  readonly order: number;
}

interface InlineResult {
  readonly overridesClass: boolean;
  readonly spacings: readonly Spacing[];
}

interface ConditionedSpacing extends Spacing {
  readonly conditions: readonly Condition[];
}

interface EqualityComparison {
  readonly subject: string;
  readonly value: unknown;
  readonly strict: boolean;
}

interface Condition {
  readonly node: Node;
  readonly test: string;
  readonly outcome: boolean;
  readonly nullish: boolean;
  readonly equality: EqualityComparison | null;
}

interface CallSiteHit {
  readonly component: FunctionNode;
  readonly element: ESTree.JSXElement;
  readonly conditions: readonly Condition[];
}

interface MappedRowHit {
  readonly callback: FunctionNode;
  readonly row: ESTree.ObjectExpression;
}

interface ArabicText {
  readonly conditions: readonly Condition[];
  readonly callSites: readonly CallSiteHit[];
  readonly mappedRow: MappedRowHit | null;
  readonly bilingual: boolean;
}

interface DestructuredProp {
  readonly name: string;
  readonly fallback: Node | null;
}

interface ComponentPropRef {
  readonly component: FunctionNode;
  readonly name: string;
  readonly fallback: Node | null;
}

interface ObjectCandidate {
  readonly object: ESTree.ObjectExpression;
  readonly mappedRow: MappedRowHit | null;
}

interface ObjectCandidates {
  readonly entries: readonly ObjectCandidate[];
  readonly mode: MatchMode;
}

interface ResolvedTarget {
  readonly node: Node;
  readonly mappedRow: MappedRowHit | null;
  readonly bilingual: boolean;
}

type PropArgument =
  | { readonly kind: "unknown" }
  | { readonly kind: "static"; readonly value: unknown }
  | { readonly kind: "expression"; readonly node: Node };

function identWords(text: string): string {
  return text.replaceAll(/([A-Z]+)(?=[A-Z][a-z])/gu, "$1 ").replaceAll(/([a-z\d])(?=[A-Z])|_/gu, "$1 ").toLowerCase();
}

function hasLanguageCondition(conditions: readonly Condition[]): boolean {
  return conditions.some((condition) => LANGUAGE.test(identWords(condition.test)));
}

function equalityBinary(node: Node): ESTree.BinaryExpression | null {
  return node.type === "BinaryExpression" && (
    node.operator === "==" || node.operator === "!=" || node.operator === "===" || node.operator === "!=="
  ) ? node : null;
}

function isUnrenderedCarrier(element: ESTree.JSXElement, source: SourceCode): boolean {
  const tag = tagOf(element);
  return tag !== null && NOT_RENDERED.test(tag) ||
    hasHtmlHidden(element.openingElement, source) ||
    classesOf(element, source).some(({ token }) => token === "sr-only");
}

function hasHtmlHidden(opening: ESTree.JSXOpeningElement, source: SourceCode): boolean {
  const hidden = effectivePropAttribute(opening, "hidden");
  if (hidden === null || hidden === "spread") return false;
  if (hidden.value === null || hidden.value.type !== "JSXExpressionContainer") return true;
  const evaluated = staticLiteralValue(hidden.value.expression, source);
  return evaluated !== null && Boolean(evaluated.value);
}

function enclosingComponent(node: Node, source: SourceCode): FunctionNode | null {
  let fn = enclosingFunction(node);
  while (fn !== null && isInlineCallback(fn, source)) fn = enclosingFunction(fn);
  return fn;
}

function isInlineCallback(fn: FunctionNode, source: SourceCode): boolean {
  const argument = outerExpression(fn);
  const call = parentOf(argument);
  if (call?.type !== "CallExpression" || call.arguments[0] !== argument) return false;
  if (isNamedCall(call, "useMemo")) return true;
  const callee = unwrapChain(call.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return callee.type === "MemberExpression" && method !== null && ARRAY_ITERATORS.has(method) && stableFunction(source, argument) === fn;
}

function spacingsOf(element: ESTree.JSXElement, source: SourceCode): readonly Spacing[] {
  const inline = inlineSpacings(element, source);
  return inline.overridesClass ? inline.spacings : [...classSpacingsOf(element, source), ...inline.spacings];
}

function classSpacingsOf(element: ESTree.JSXElement, source: SourceCode): readonly Spacing[] {
  return classSpacingsFromTokens(classesOf(element, source));
}

function classSpacingsFromTokens(tokens: readonly { readonly node: Node; readonly token: string }[]): readonly Spacing[] {
  const found: Spacing[] = [];
  for (let index = 0; index < tokens.length; index += 1) {
    const entry = tokens[index];
    if (entry === undefined) continue;
    const base = tailwindBase(entry.token);
    const positive = isPositiveClass(base);
    if (!positive && !isResetClass(base)) continue;
    found.push({
      node: entry.node,
      reportNode: null,
      label: entry.token,
      variant: tailwindVariantPrefix(entry.token),
      isPositive: positive,
      order: index,
    });
  }
  return found;
}

function inlineSpacings(element: ESTree.JSXElement, source: SourceCode): InlineResult {
  const style = styleAttributeOf(element.openingElement);
  if (style === null || style.value?.type !== "JSXExpressionContainer") return { overridesClass: false, spacings: [] };
  const object = behindConstants(style.value.expression, source);
  if (object.type !== "ObjectExpression") return { overridesClass: false, spacings: [] };
  const index = object.properties.findLastIndex((entry) => getPropertyName(entry) === "letterSpacing");
  const property = object.properties[index];
  if (property?.type !== "Property") return { overridesClass: false, spacings: [] };
  const isLast = object.properties.slice(index).every((entry) => entry.type !== "SpreadElement");
  const label = source.getText(property);
  const raw = behindConstants(property.value, source);
  const branches = raw.type === "ConditionalExpression" ? [raw.consequent, raw.alternate] : [property.value];
  const spacings: Spacing[] = [];
  let allDefined = isLast;
  for (const branch of branches) {
    const classified = classifyInlineBranch(branch, style, label, source);
    if (classified === null) allDefined = false;
    else spacings.push(classified);
  }
  return { overridesClass: allDefined && spacings.length > 0, spacings };
}

function classifyInlineBranch(
  branch: Node,
  style: ESTree.JSXAttribute,
  label: string,
  source: SourceCode,
): Spacing | null {
  const evaluated = staticLiteralValue(branch, source);
  if (evaluated === null || evaluated.value == null) return null;
  const value = evaluated.value;
  const isPositive = typeof value === "number" ? value > 0 : typeof value === "string" && POSITIVE_LENGTH.test(value.trim());
  const isReset = typeof value === "number" ? value <= 0 : typeof value === "string" && RESET_LENGTH.test(value.trim());
  if (!isPositive && !isReset) return null;
  return { node: branch, reportNode: style, label, variant: "", isPositive, order: Number.MAX_SAFE_INTEGER };
}

function classesOf(element: ESTree.JSXElement, source: SourceCode) {
  const value = effectiveClassNameAttribute(element.openingElement)?.value;
  return value == null ? [] : classesFromAttributeValue(value, source);
}

function classesFromAttributeValue(value: Node, source: SourceCode) {
  const expression = value.type === "JSXExpressionContainer" ? behindConstants(value.expression, source) : value;
  const fragments = [...collectClassFragments(expression)].toSorted((a, b) => a.node.range[0] - b.node.range[0]);
  return fragments.flatMap((fragment) => classTokens(fragment.value).map((token) => ({ node: fragment.node, token })));
}

function isPositiveClass(base: string): boolean {
  const match = POSITIVE_CLASS.exec(base);
  const length = match?.groups?.["value"] ?? match?.groups?.["property"];
  return match !== null && (length === undefined || POSITIVE_LENGTH.test(length));
}

function isResetClass(base: string): boolean {
  const match = RESET_CLASS.exec(base);
  if (match === null) return false;
  const negated = match.groups?.["neg"];
  if (negated !== undefined) return POSITIVE_LENGTH.test(negated) || ZERO_LENGTH.test(negated);
  const length = match.groups?.["value"] ?? match.groups?.["property"];
  return length === undefined || RESET_LENGTH.test(length);
}

function isLanguageGuarded(
  spacing: ConditionedSpacing,
  allPositive: readonly ConditionedSpacing[],
  source: SourceCode,
): boolean {
  return spacing.conditions.some((condition) => {
    if (!LANGUAGE.test(identWords(condition.test))) return false;
    const otherSidePositive = allPositive.some((other) =>
      other !== spacing &&
      other.conditions.some((otherCond) => otherCond.test === condition.test && otherCond.outcome !== condition.outcome) &&
      !exclude(
        other.conditions.filter((otherCond) => otherCond.test !== condition.test),
        spacing.conditions.filter((selfCond) => selfCond.test !== condition.test),
        source,
      ));
    return !otherSidePositive;
  });
}

function reachesArabic(
  element: ESTree.JSXElement,
  spacing: ConditionedSpacing,
  spacings: readonly ConditionedSpacing[],
  outerConditions: readonly Condition[],
  text: ArabicText,
  source: SourceCode,
): boolean {
  const allElementConditions = [...spacing.conditions, ...outerConditions];
  if (exclude(allElementConditions, allElementConditions, source) ||
    exclude(allElementConditions, text.conditions, source) ||
    exclude(text.conditions, text.conditions, source) ||
    text.bilingual && hasLanguageCondition(outerConditions) ||
    hasReset(spacing, allElementConditions, spacings, text.conditions, "after", source) ||
    text.mappedRow !== null && mappedRowExcludes(allElementConditions, text.mappedRow, source)) return false;
  if (text.callSites.length === 0) return true;
  if (text.callSites.some((hit) => exclude(hit.conditions, hit.conditions, source)) ||
    text.bilingual && text.callSites.some((hit) => hasLanguageCondition(hit.conditions))) return false;
  const guardMode: LanguageGuardMode = text.bilingual ? "bilingual" : "literal";
  return !callSiteChainExcludes(element, spacing.conditions, text.callSites, guardMode, source) &&
    !callSiteChainHasReset(element, spacing, text.callSites, source);
}

function mappedRowExcludes(
  conditions: readonly Condition[],
  mapped: MappedRowHit,
  source: SourceCode,
): boolean {
  return conditions.some((condition) =>
    propConditionExcluded(condition, mapped.callback, (prop) => mappedRowPropArgument(mapped.row, prop, source), source));
}

function mappedRowPropArgument(row: ESTree.ObjectExpression, prop: ComponentPropRef, source: SourceCode): PropArgument {
  if (row.properties.some((entry) => entry.type === "SpreadElement")) return { kind: "unknown" };
  const value = objectPropertyValue(row, prop.name, source);
  if (value !== null) return evaluateArgument(value, source);
  return prop.fallback === null ? { kind: "static", value: undefined } : evaluateArgument(prop.fallback, source);
}

function callSiteChainExcludes(
  element: ESTree.JSXElement,
  classConditions: readonly Condition[],
  callSites: readonly CallSiteHit[],
  guardMode: LanguageGuardMode,
  source: SourceCode,
): boolean {
  const first = callSites[0];
  if (first === undefined) return false;
  if (classConditions.some((condition) => conditionExcludedAtChain(condition, callSites, 0, "bilingual", source))) return true;
  const elementGuards = [...conditionsOf(element, first.component, source), ...ifConditionsOf(element, first.component, source)];
  if (elementGuards.some((condition) => conditionExcludedAtChain(condition, callSites, 0, guardMode, source))) return true;
  for (let index = 1; index < callSites.length; index += 1) {
    const previous = callSites[index - 1];
    const current = callSites[index];
    if (previous === undefined || current === undefined) continue;
    const hopGuards = [...conditionsOf(previous.element, current.component, source), ...ifConditionsOf(previous.element, current.component, source)];
    if (hopGuards.some((condition) =>
      guardMode === "bilingual" && LANGUAGE.test(identWords(condition.test)) || conditionExcludedAtChain(condition, callSites, index, guardMode, source))) return true;
  }
  return false;
}

function conditionExcludedAtChain(
  condition: Condition,
  callSites: readonly CallSiteHit[],
  index: number,
  guardMode: LanguageGuardMode,
  source: SourceCode,
): boolean {
  const hit = callSites[index];
  if (hit === undefined) return false;
  const prop = propReference(condition.node, source);
  if (prop !== null && prop.component === hit.component) {
    if (condition.equality !== null) {
      return switchConditionExcludedAtChain(condition, prop, callSites, index, guardMode, source);
    }
    return evaluatePropAtChain(condition, prop, callSites, index, guardMode, source);
  }
  const binary = equalityBinary(condition.node);
  if (binary !== null) {
    const excluded = binaryConditionExcludedAtChain(binary, condition, callSites, index, guardMode, source);
    if (excluded !== null) return excluded;
  }
  return !declaredInside(condition.node, hit.component, source) && exclude([condition], hit.conditions, source);
}

function switchConditionExcludedAtChain(
  condition: Condition,
  prop: ComponentPropRef,
  callSites: readonly CallSiteHit[],
  index: number,
  guardMode: LanguageGuardMode,
  source: SourceCode,
): boolean {
  const hit = callSites[index];
  const eq = condition.equality;
  if (hit === undefined || eq === null) return false;
  const argument = propArgumentAt(hit.element, prop, source);
  if (argument.kind === "static") return (argument.value === eq.value) !== condition.outcome;
  if (argument.kind !== "expression") return false;
  return guardMode === "bilingual" && LANGUAGE.test(identWords(source.getText(argument.node)));
}

function evaluatePropAtChain(
  condition: Condition,
  prop: ComponentPropRef,
  callSites: readonly CallSiteHit[],
  index: number,
  guardMode: LanguageGuardMode,
  source: SourceCode,
): boolean {
  const hit = callSites[index];
  if (hit === undefined) return false;
  const argument = propArgumentAt(hit.element, prop, source);
  if (argument.kind === "static") return staticPropMismatch(condition, argument.value);
  if (argument.kind !== "expression") return false;
  if (guardMode === "bilingual" && LANGUAGE.test(identWords(source.getText(argument.node)))) return true;
  const mode: ConditionMode = condition.nullish ? "nullish" : condition.outcome ? "truthy" : "falsy";
  const mapped = normalizeConditions(argument.node, mode, source);
  if (exclude(mapped, hit.conditions, source)) return true;
  return index + 1 < callSites.length &&
    mapped.some((next) => conditionExcludedAtChain(next, callSites, index + 1, guardMode, source));
}

function binaryConditionExcludedAtChain(
  binary: ESTree.BinaryExpression,
  condition: Condition,
  callSites: readonly CallSiteHit[],
  index: number,
  guardMode: LanguageGuardMode,
  source: SourceCode,
): boolean | null {
  const hit = callSites[index];
  if (hit === undefined) return null;
  const operand = binaryPropOperand(binary, hit.component, source);
  if (operand === null) return null;
  const { prop, other, isLeft } = operand;
  const argument = propArgumentAt(hit.element, prop, source);
  if (argument.kind === "static") {
    return staticBinaryMismatch(binary.operator, argument.value, other, condition.outcome, source);
  }
  if (argument.kind !== "expression") return false;
  if (guardMode === "bilingual" && LANGUAGE.test(identWords(source.getText(argument.node)))) return true;
  const op = binary.operator.replace("!", "=");
  const leftText = isLeft ? source.getText(argument.node) : source.getText(other);
  const rightText = isLeft ? source.getText(other) : source.getText(argument.node);
  const expected = staticLiteralValue(other, source);
  const equality = expected === null ? null : { subject: source.getText(argument.node), value: expected.value, strict: binary.operator.length === 3 };
  const synthetic: Condition = { node: binary, test: `${leftText} ${op} ${rightText}`, outcome: condition.outcome, nullish: false, equality };
  if (exclude([synthetic], hit.conditions, source)) return true;
  const nextHit = callSites[index + 1];
  const nextProp = nextHit === undefined ? null : propReference(argument.node, source);
  if (nextHit === undefined || nextProp === null || nextProp.component !== nextHit.component) return false;
  const nextArg = propArgumentAt(nextHit.element, nextProp, source);
  return nextArg.kind === "static" && staticBinaryMismatch(binary.operator, nextArg.value, other, condition.outcome, source);
}

function propConditionExcluded(
  condition: Condition,
  owner: FunctionNode,
  resolve: (prop: ComponentPropRef) => PropArgument,
  source: SourceCode,
): boolean {
  if (condition.node.type === "LogicalExpression") {
    const mode = logicalDisjunctionMode(condition.node.operator, condition.outcome);
    return mode !== null &&
      normalizeConditions(condition.node.left, mode, source).some((c) => propConditionExcluded(c, owner, resolve, source)) &&
      normalizeConditions(condition.node.right, mode, source).some((c) => propConditionExcluded(c, owner, resolve, source));
  }
  const prop = propReference(condition.node, source);
  if (prop !== null && prop.component === owner) {
    const argument = resolve(prop);
    return argument.kind === "static" && staticPropMismatch(condition, argument.value);
  }
  const binary = equalityBinary(condition.node);
  if (binary === null) return false;
  const operand = binaryPropOperand(binary, owner, source);
  if (operand === null) return false;
  const argument = resolve(operand.prop);
  return argument.kind === "static" && staticBinaryMismatch(binary.operator, argument.value, operand.other, condition.outcome, source);
}

function logicalDisjunctionMode(operator: ESTree.LogicalExpression["operator"], outcome: boolean): ConditionMode | null {
  switch (operator) {
    case "||":
      return outcome ? "truthy" : null;
    case "&&":
      return outcome ? null : "falsy";
    case "??":
      return null;
  }
}

function staticPropMismatch(condition: Condition, value: unknown): boolean {
  if (condition.equality !== null) return (value === condition.equality.value) !== condition.outcome;
  return condition.nullish ? value != null : Boolean(value) !== condition.outcome;
}

function binaryPropOperand(
  binary: ESTree.BinaryExpression,
  owner: FunctionNode,
  source: SourceCode,
): { readonly prop: ComponentPropRef; readonly other: Node; readonly isLeft: boolean } | null {
  const leftProp = propReference(binary.left, source);
  if (leftProp !== null && leftProp.component === owner) return { prop: leftProp, other: binary.right, isLeft: true };
  const rightProp = propReference(binary.right, source);
  if (rightProp !== null && rightProp.component === owner) return { prop: rightProp, other: binary.left, isLeft: false };
  return null;
}

function staticBinaryMismatch(
  operator: ESTree.BinaryExpression["operator"],
  actual: unknown,
  other: Node,
  outcome: boolean,
  source: SourceCode,
): boolean {
  const expected = staticLiteralValue(other, source);
  if (expected === null) return false;
  const equals = operator.length === 3
    ? actual === expected.value
    : actual === expected.value || actual == null && expected.value == null;
  return equals !== outcome;
}

function hasReset(
  spacing: ConditionedSpacing,
  spacingConditions: readonly Condition[],
  resets: readonly ConditionedSpacing[],
  textConditions: readonly Condition[],
  orderMode: ResetOrderMode,
  source: SourceCode,
): boolean {
  const activeConditions = [...spacingConditions, ...textConditions];
  return resets.some((reset) =>
    !reset.isPositive &&
    resetCovers(reset, spacing, orderMode) &&
    !exclude(reset.conditions, spacingConditions, source) &&
    !exclude(reset.conditions, textConditions, source) &&
    resetApplies(reset.conditions, activeConditions));
}

function resetApplies(
  resetConditions: readonly Condition[],
  activeConditions: readonly Condition[],
): boolean {
  return resetConditions.length === 0 ||
    hasLanguageCondition(resetConditions) ||
    resetConditions.every((condition) =>
      activeConditions.some((active) => conditionImplies(active, condition)));
}

function conditionImplies(premise: Condition, target: Condition): boolean {
  if (premise.test === target.test && premise.outcome === target.outcome) return true;
  const eq = premise.equality;
  if (eq === null || !premise.outcome || eq.subject !== target.test) return false;
  if (target.nullish) return eq.value == null;
  return Boolean(eq.value) === target.outcome;
}

function resetCovers(reset: ConditionedSpacing, spacing: ConditionedSpacing, orderMode: ResetOrderMode): boolean {
  if (REACHES_ARABIC.test(reset.variant)) return true;
  if (reset.variant === spacing.variant) return orderMode === "override" || reset.order > spacing.order;
  if (!RTL_VARIANT_PART.test(reset.variant)) return false;
  const withoutRtl = reset.variant.replace(RTL_VARIANT_PART, (match) => match.startsWith(":") ? ":" : "");
  return withoutRtl === spacing.variant;
}

function callSiteChainHasReset(
  element: ESTree.JSXElement,
  spacing: ConditionedSpacing,
  callSites: readonly CallSiteHit[],
  source: SourceCode,
): boolean {
  let currentElement = element;
  let trackedClassProps: readonly string[] = ["className"];
  let trackStyle = true;
  for (const hit of callSites) {
    const nextClassProps = trackedClassProps.flatMap((attr) => forwardedClassProps(currentElement, attr, hit.component, source));
    const nextTrackStyle: boolean = trackStyle && forwardsStyleProp(currentElement, hit.component, source);
    const styleResets = nextTrackStyle ? inlineSpacings(hit.element, source).spacings : [];
    const resets = callSiteResetsFor(hit, nextClassProps, styleResets, source);
    if (hasReset(spacing, [], resets, hit.conditions, "override", source)) return true;
    if (nextClassProps.length === 0 && !nextTrackStyle) return false;
    currentElement = hit.element;
    trackedClassProps = nextClassProps;
    trackStyle = nextTrackStyle;
  }
  return false;
}

function callSiteResetsFor(
  hit: CallSiteHit,
  classPropNames: readonly string[],
  styleSpacings: readonly Spacing[],
  source: SourceCode,
): readonly ConditionedSpacing[] {
  const found: Spacing[] = [...styleSpacings];
  for (const name of classPropNames) {
    const attribute = effectivePropAttribute(hit.element.openingElement, name);
    if (attribute === null || attribute === "spread" || attribute.value === null) continue;
    found.push(...classSpacingsFromTokens(classesFromAttributeValue(attribute.value, source)));
  }
  return found.map((spacing) => ({ ...spacing, conditions: conditionsOf(spacing.node, hit.element, source) }));
}

function forwardedClassProps(
  element: ESTree.JSXElement,
  attributeName: string,
  component: FunctionNode,
  source: SourceCode,
): readonly string[] {
  const found = new Set<string>();
  if (attributeName === "className" && element.openingElement.attributes.some((entry) => entry.type === "JSXSpreadAttribute")) {
    found.add("className");
  }
  const attribute = attributeName === "className"
    ? effectiveClassNameAttribute(element.openingElement)
    : effectivePropAttribute(element.openingElement, attributeName);
  if (attribute === null || attribute === "spread" || attribute.value?.type !== "JSXExpressionContainer") return [...found];
  const expression = behindConstants(attribute.value.expression, source);
  for (const id of variablesIn(expression, source)) {
    const name = referencedComponentProp(id, component, source);
    if (name !== null && CLASS_PROP_NAME.test(name)) found.add(name);
  }
  return [...found];
}

function forwardsStyleProp(element: ESTree.JSXElement, component: FunctionNode, source: SourceCode): boolean {
  if (element.openingElement.attributes.some((entry) => entry.type === "JSXSpreadAttribute")) return true;
  const style = styleAttributeOf(element.openingElement);
  if (style === null || style.value?.type !== "JSXExpressionContainer") return false;
  const expression = behindConstants(style.value.expression, source);
  return variablesIn(expression, source).some((id) => referencedComponentProp(id, component, source) === "style");
}

function referencedComponentProp(id: Identifier, component: FunctionNode, source: SourceCode): string | null {
  const prop = propReference(id, source);
  if (prop !== null && prop.component === component) return prop.name;
  if (wholePropsComponent(id, source) !== component) return null;
  const outer = outerExpression(id);
  const parent = parentOf(outer);
  return parent?.type === "MemberExpression" && parent.object === outer ? staticPropertyName(parent, source) : null;
}

function propArgumentAt(callSite: ESTree.JSXElement, prop: ComponentPropRef, source: SourceCode): PropArgument {
  const attribute = effectivePropAttribute(callSite.openingElement, prop.name);
  if (attribute === "spread") return { kind: "unknown" };
  if (attribute === null) {
    return prop.fallback === null ? { kind: "static", value: undefined } : evaluateArgument(prop.fallback, source);
  }
  if (attribute.value === null) return { kind: "static", value: true };
  const raw = attribute.value.type === "JSXExpressionContainer" ? attribute.value.expression : attribute.value;
  return raw.type === "JSXEmptyExpression" ? { kind: "unknown" } : evaluateArgument(raw, source);
}

function evaluateArgument(node: Node, source: SourceCode): PropArgument {
  const evaluated = staticLiteralValue(node, source);
  return evaluated !== null ? { kind: "static", value: evaluated.value } : { kind: "expression", node: behindConstants(node, source) };
}

function declaredInside(node: Node, fn: FunctionNode, source: SourceCode): boolean {
  return variablesIn(node, source).some((id) => {
    const variable = findVariable(source.getScope(id), id.name);
    return variable !== null && variable.identifiers.some((definition) => contains(fn, definition));
  });
}

function ifConditionsOf(start: Node, boundary: FunctionNode | null, source: SourceCode): readonly Condition[] {
  const found: Condition[] = [];
  for (let node = start, parent = parentOf(node); parent !== null && node !== boundary; node = parent, parent = parentOf(node)) {
    if (parent.type === "IfStatement" && parent.test !== node) {
      found.push(...normalizeConditions(parent.test, parent.consequent === node ? "truthy" : "falsy", source));
    } else if (parent.type === "BlockStatement") {
      collectGuardConditions(parent.body, node, source, found);
    } else if (parent.type === "SwitchCase" && parent.test !== node) {
      collectSwitchCaseConditions(parent, source, found);
    }
  }
  return found;
}

function collectSwitchCaseConditions(clause: ESTree.SwitchCase, source: SourceCode, found: Condition[]): void {
  const sw = parentOf(clause);
  if (sw?.type !== "SwitchStatement") return;
  const discriminant = behindConstants(sw.discriminant, source);
  const subject = source.getText(discriminant);
  const caseIndex = sw.cases.indexOf(clause);
  if (clause.test !== null) {
    const previous = caseIndex > 0 ? sw.cases[caseIndex - 1] : undefined;
    if (previous !== undefined && previous.consequent.length === 0) return;
    found.push(switchCaseCondition(discriminant, subject, clause.test, true, source));
    return;
  }
  for (let i = 0; i < caseIndex; i += 1) {
    const earlier = sw.cases[i];
    if (earlier === undefined || earlier.test === null || !earlier.consequent.some(unconditionallyTerminates)) continue;
    found.push(switchCaseCondition(discriminant, subject, earlier.test, false, source));
  }
}

function switchCaseCondition(
  discriminant: Node,
  subject: string,
  caseTest: Node,
  outcome: boolean,
  source: SourceCode,
): Condition {
  const resolved = behindConstants(caseTest, source);
  const evaluated = staticLiteralValue(resolved, source);
  const equality = evaluated === null ? null : { subject, value: evaluated.value, strict: true };
  return { node: discriminant, test: `${subject} === ${source.getText(resolved)}`, outcome, nullish: false, equality };
}

function collectGuardConditions(body: readonly ESTree.Statement[], stop: Node, source: SourceCode, found: Condition[]): void {
  for (const statement of body) {
    if (statement === stop) break;
    if (statement.type !== "IfStatement") continue;
    if (statement.alternate === null && unconditionallyTerminates(statement.consequent)) {
      found.push(...normalizeConditions(statement.test, "falsy", source));
    } else if (statement.alternate !== null && unconditionallyTerminates(statement.alternate) && !unconditionallyTerminates(statement.consequent)) {
      found.push(...normalizeConditions(statement.test, "truthy", source));
    }
  }
}

// Without `carrier`, also the conditions under which the element itself is shown.
function conditionsOf(start: Node, carrier: Node | null, source: SourceCode): readonly Condition[] {
  const found: Condition[] = [];
  for (let node = start, parent = parentOf(node); parent !== null && node !== carrier && parent.type !== "VariableDeclarator"; node = parent, parent = parentOf(node)) {
    if (parent.type === "ConditionalExpression" && parent.test !== node) {
      found.push(...normalizeConditions(parent.test, parent.consequent === node ? "truthy" : "falsy", source));
    } else if (parent.type === "LogicalExpression" && parent.right === node) {
      found.push(...normalizeConditions(parent.left, LOGICAL_LEFT_MODE[parent.operator], source));
    } else if (parent.type === "Property" && parent.key === node) {
      found.push(...normalizeConditions(parent.value, "truthy", source));
    }
  }
  return found;
}

function normalizeConditions(input: Node, mode: ConditionMode, source: SourceCode): readonly Condition[] {
  let test = behindConstants(input, source);
  let outcome = mode === "truthy";
  let nullish = mode === "nullish";
  while (test.type === "UnaryExpression" && test.operator === "!") {
    test = behindConstants(test.argument, source);
    outcome = !outcome;
    nullish = false;
  }
  const unequal = inequalityBinary(test);
  const text = unequal === null
    ? source.getText(test)
    : `${source.getText(unequal.left)} ${unequal.operator.replace("!", "=")} ${source.getText(unequal.right)}`;
  const self: Condition = {
    node: test,
    test: text,
    outcome: unequal === null ? outcome : !outcome,
    nullish,
    equality: binaryEquality(test, source),
  };
  if (test.type === "LogicalExpression") {
    if (outcome && test.operator === "&&") {
      return [self, ...normalizeConditions(test.left, "truthy", source), ...normalizeConditions(test.right, "truthy", source)];
    }
    if (!outcome && test.operator === "||") {
      return [self, ...normalizeConditions(test.left, "falsy", source), ...normalizeConditions(test.right, "falsy", source)];
    }
  }
  return [self];
}

function inequalityBinary(node: Node): ESTree.BinaryExpression | null {
  return node.type === "BinaryExpression" && (node.operator === "!=" || node.operator === "!==") ? node : null;
}

function binaryEquality(node: Node, source: SourceCode): EqualityComparison | null {
  const binary = equalityBinary(node);
  if (binary === null) return null;
  const leftVal = staticLiteralValue(binary.left, source);
  const rightVal = staticLiteralValue(binary.right, source);
  const strict = binary.operator.length === 3;
  if (rightVal !== null && leftVal === null) return { subject: source.getText(behindConstants(binary.left, source)), value: rightVal.value, strict };
  if (leftVal !== null && rightVal === null) return { subject: source.getText(behindConstants(binary.right, source)), value: leftVal.value, strict };
  return null;
}

function exclude(first: readonly Condition[], second: readonly Condition[], source: SourceCode): boolean {
  return first.some((left) => second.some((right) => conditionsConflict(left, right, source)));
}

function conditionsConflict(first: Condition, second: Condition, source: SourceCode): boolean {
  if (first.test === second.test && first.outcome !== second.outcome) return true;
  const leftEq = first.equality ?? binaryEquality(first.node, source);
  const rightEq = second.equality ?? binaryEquality(second.node, source);
  if (leftEq !== null && equalityContradictsCondition(leftEq, first, second) ||
    rightEq !== null && equalityContradictsCondition(rightEq, second, first)) return true;
  if (leftEq === null || rightEq === null || !first.outcome || !second.outcome || leftEq.subject !== rightEq.subject) return false;
  if (leftEq.strict && rightEq.strict) return leftEq.value !== rightEq.value;
  return leftEq.value == null && rightEq.value != null || rightEq.value == null && leftEq.value != null;
}

function equalityContradictsCondition(eq: EqualityComparison, eqCondition: Condition, other: Condition): boolean {
  if (eq.subject !== other.test) return false;
  if (!eqCondition.outcome) return !eq.strict && eq.value == null && other.nullish && !other.outcome;
  if (other.nullish) return eq.value != null;
  if (other.outcome) return !eq.value;
  return eq.strict && Boolean(eq.value);
}

// The joined Arabic texts that take the spacing of `carrier`, without those of a descendant that sets its own.
function arabicTexts(carrier: ESTree.JSXElement, source: SourceCode): readonly ArabicText[] {
  const seen = new Set<Node>();
  let visits = 0;

  function visit(
    input: Node,
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    const node = unwrapChain(input);
    if (seen.has(node) || visits >= MAX_VISITS) return [];
    visits += 1;
    seen.add(node);
    const results = visitNode(node, inherited, callSites, mappedRow, bilingual);
    seen.delete(node);
    return results;
  }

  function visitNode(
    node: Node,
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    switch (node.type) {
      case "JSXText":
      case "Literal":
        return typeof node.value === "string" && JOINED.test(node.value) ? leaf(node, inherited, callSites, mappedRow, bilingual) : [];
      case "TemplateLiteral":
        return [
          ...node.quasis.filter((quasi) => JOINED.test(quasi.value.cooked ?? "")).flatMap((quasi) => leaf(quasi, inherited, callSites, mappedRow, bilingual)),
          ...node.expressions.flatMap((expression) => visit(expression, inherited, callSites, mappedRow, bilingual)),
        ];
      case "JSXExpressionContainer":
        return visit(node.expression, inherited, callSites, mappedRow, bilingual);
      case "JSXFragment":
        return node.children.flatMap((child) => visit(child, inherited, callSites, mappedRow, bilingual));
      case "JSXElement":
        return inherits(node, source) ? node.children.flatMap((child) => visit(child, inherited, callSites, mappedRow, bilingual)) : [];
      case "ConditionalExpression":
        return [node.consequent, node.alternate].flatMap((branch) => visit(branch, inherited, callSites, mappedRow, bilingual));
      case "LogicalExpression":
        return (node.operator === "&&" ? [node.right] : [node.left, node.right]).flatMap((branch) => visit(branch, inherited, callSites, mappedRow, bilingual));
      case "BinaryExpression":
        return node.operator === "+" ? [node.left, node.right].flatMap((side) => visit(side, inherited, callSites, mappedRow, bilingual)) : [];
      case "CallExpression":
        return visitCall(node, inherited, callSites, mappedRow, bilingual);
      case "Identifier":
        return visitIdentifier(node, inherited, callSites, mappedRow, bilingual);
      case "MemberExpression":
        return visitMember(node, inherited, callSites, mappedRow, bilingual);
      default:
        return [];
    }
  }

  function visitCall(
    node: ESTree.CallExpression,
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    if (isTranslation(node)) return node.arguments.flatMap((argument) => visit(argument, inherited, callSites, mappedRow, true));
    const callback = callbackForCall(node, source);
    if (callback === null) return [];
    return returnedExpressions(callback).flatMap((expr) => {
      const guards = ifConditionsOf(expr, callback, source);
      const nextInherited = callSites.length === 0 ? [...inherited, ...guards] : inherited;
      const nextSites = callSites.length === 0 ? callSites : appendSiteConditions(callSites, guards);
      return visit(expr, nextInherited, nextSites, mappedRow, bilingual);
    });
  }

  function visitIdentifier(
    node: Identifier,
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    const value = behindConstants(node, source);
    if (value !== node) return jump(node, [{ node: value, mappedRow: null, bilingual: false }], inherited, callSites, mappedRow, bilingual);
    const mapped = mappedTargetsForIdentifier(node, source);
    if (mapped.length > 0) return jump(node, mapped, inherited, callSites, mappedRow, bilingual);
    const prop = propReference(node, source);
    return prop === null ? [] : visitComponentProp(node, prop, inherited, callSites, mappedRow, bilingual);
  }

  function visitMember(
    node: ESTree.MemberExpression,
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    const targets = memberTargets(node, source);
    if (targets.length > 0) return jump(node, targets, inherited, callSites, mappedRow, bilingual);
    const prop = propReference(node, source);
    return prop === null ? [] : visitComponentProp(node, prop, inherited, callSites, mappedRow, bilingual);
  }

  function visitComponentProp(
    origin: Node,
    prop: ComponentPropRef,
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    const binding = componentBinding(prop.component, source);
    if (binding === null) return [];
    const extra = conditionsOf(origin, null, source);
    const nextInherited = callSites.length === 0 ? [...inherited, ...extra] : inherited;
    const baseSites = callSites.length === 0 ? [] : appendSiteConditions(callSites, extra);
    const results: ArabicText[] = [];
    for (const site of jsxCallSites(binding)) {
      const siteGuards = ifConditionsOf(site, enclosingComponent(site, source), source);
      const nextSites: readonly CallSiteHit[] = [...baseSites, { component: prop.component, element: site, conditions: siteGuards }];
      for (const target of propTargetsAt(site, prop)) results.push(...visit(target, nextInherited, nextSites, mappedRow, bilingual));
    }
    return results;
  }

  function jump(
    origin: Node,
    targets: readonly ResolvedTarget[],
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    const extra = conditionsOf(origin, null, source);
    const innerExtra = callSites.length === 0 ? conditionsOf(origin, carrier, source) : extra;
    const branchBilingual = bilingual || hasLanguageCondition(innerExtra);
    const nextInherited = callSites.length === 0 ? [...inherited, ...extra] : inherited;
    const nextSites = callSites.length === 0 ? callSites : appendSiteConditions(callSites, extra);
    return targets.flatMap((target) =>
      visit(target.node, nextInherited, nextSites, mappedRow ?? target.mappedRow, branchBilingual || target.bilingual));
  }

  function leaf(
    node: Node,
    inherited: readonly Condition[],
    callSites: readonly CallSiteHit[],
    mappedRow: MappedRowHit | null,
    bilingual: boolean,
  ): readonly ArabicText[] {
    const local = conditionsOf(node, null, source);
    const innerBranchConditions = callSites.length === 0 ? conditionsOf(node, carrier, source) : local;
    const isBilingual = bilingual || hasLanguageCondition(innerBranchConditions);
    if (callSites.length === 0) return [{ conditions: [...inherited, ...local], callSites: [], mappedRow, bilingual: isBilingual }];
    return [{ conditions: inherited, callSites: appendSiteConditions(callSites, local), mappedRow, bilingual: isBilingual }];
  }

  return carrier.children.flatMap((child) => visit(child, [], [], null, false));
}

function appendSiteConditions(callSites: readonly CallSiteHit[], extra: readonly Condition[]): readonly CallSiteHit[] {
  const last = callSites.at(-1);
  if (last === undefined || extra.length === 0) return callSites;
  return [...callSites.slice(0, -1), { ...last, conditions: [...last.conditions, ...extra] }];
}

function inherits(element: ESTree.JSXElement, source: SourceCode): boolean {
  if (tagOf(element) === null || isUnrenderedCarrier(element, source)) return false;
  return !spacingsOf(element, source).some(({ node, variant, isPositive }) => {
    if (variant !== "" && !REACHES_ARABIC.test(variant)) return false;
    const conditions = conditionsOf(node, element, source);
    return conditions.length === 0 || !isPositive && hasLanguageCondition(conditions);
  });
}

// Bilingual helpers like `t("مكالمة", "Call")` or `t(labelAr, labelEn)` render one of their text arguments.
function isTranslation(call: ESTree.CallExpression): boolean {
  const callee = unwrapChain(call.callee);
  const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  if (name === null || !TRANSLATION_CALLEE.test(name)) return false;
  const textArgs = call.arguments.filter((argument) => argument.type !== "SpreadElement" && unwrapChain(argument).type !== "ObjectExpression");
  return textArgs.length >= 2 && textArgs.length <= 3;
}

function callbackForCall(call: ESTree.CallExpression, source: SourceCode): FunctionNode | null {
  const first = call.arguments[0];
  if (first === undefined) return null;
  if (isNamedCall(call, "useMemo")) return stableFunction(source, first);
  const callee = unwrapChain(call.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return callee.type === "MemberExpression" && method !== null && ARRAY_ITERATORS.has(method) ? stableFunction(source, first) : null;
}

function mappedTargetsForIdentifier(node: Identifier, source: SourceCode): readonly ResolvedTarget[] {
  const definition = stableDefinition(node, source);
  if (definition === null) return [];
  if (definition.type === "Parameter" && isFunction(definition.node)) {
    const firstParam = definition.node.params[0];
    const array = firstParam === undefined ? null : mappedArrayOf(definition.node, source);
    if (firstParam === undefined || array === null) return [];
    if (isWholeParameter(definition.name, firstParam)) {
      return arrayElements(array, source).map((element) => ({ node: element, mappedRow: null, bilingual: false }));
    }
    const prop = destructuredProperty(definition.name, firstParam);
    return prop === null ? [] : propertyTargetsFromArray(array, definition.node, prop.name, source);
  }
  if (definition.type !== "Variable" || definition.node.type !== "VariableDeclarator" ||
    !isConstDeclaration(parentOf(definition.node)) || definition.node.init === null) return [];
  const prop = destructuredProperty(definition.name, definition.node.id);
  if (prop === null) return [];
  return resolveObjects(definition.node.init, source).flatMap((candidates) =>
    propertyTargetsFromCandidates(candidates, prop.name, source));
}

function propertyTargetsFromArray(
  array: ESTree.ArrayExpression,
  callback: FunctionNode,
  propName: string,
  source: SourceCode,
): readonly ResolvedTarget[] {
  return arrayElements(array, source).flatMap((element) => {
    const resolved = behindConstants(element, source);
    const value = resolved.type === "ObjectExpression" ? objectPropertyValue(resolved, propName, source) : null;
    return resolved.type === "ObjectExpression" && value !== null
      ? [{ node: value, mappedRow: { callback, row: resolved }, bilingual: false }]
      : [];
  });
}

function memberTargets(node: ESTree.MemberExpression, source: SourceCode): readonly ResolvedTarget[] {
  const staticKey = staticPropertyName(node, source);
  const candidateGroups = resolveObjects(node.object, source);
  if (candidateGroups.length > 0) {
    if (staticKey !== null) {
      return candidateGroups.flatMap((candidates) => propertyTargetsFromCandidates(candidates, staticKey, source));
    }
    return node.computed ? candidateGroups.flatMap((candidates) => dynamicObjectTargets(candidates, node.property, source)) : [];
  }
  return node.computed ? arrayMemberTargets(node, source) : [];
}

function dynamicObjectTargets(candidates: ObjectCandidates, key: Node, source: SourceCode): readonly ResolvedTarget[] {
  const isLangLookup = isLanguageRecordLookup(candidates.entries, key, source);
  const mode: MatchMode = candidates.mode === "all" || !isLangLookup ? "all" : "any";
  const targets: ResolvedTarget[] = [];
  for (const entry of candidates.entries) {
    const found = objectValues(entry.object, mode, source);
    if (found === null) return [];
    for (const value of found) targets.push({ node: value, mappedRow: entry.mappedRow, bilingual: isLangLookup });
  }
  return targets;
}

function objectValues(object: ESTree.ObjectExpression, mode: MatchMode, source: SourceCode): readonly Node[] | null {
  const values: Node[] = [];
  for (const entry of object.properties) {
    if (entry.type === "Property" && entry.kind === "init") values.push(entry.value);
    else if (mode === "all") return null;
  }
  if (mode === "any") return values;
  return values.length > 0 && values.every((value) => isStaticJoinedArabic(value, source)) ? values : null;
}

function arrayMemberTargets(node: ESTree.MemberExpression, source: SourceCode): readonly ResolvedTarget[] {
  const array = resolveArray(node.object, source);
  if (array === null) return [];
  const elements = arrayElements(array, source);
  if (elements.length === 0) return [];
  const index = staticLiteralValue(node.property, source)?.value;
  if (typeof index === "number" && Number.isInteger(index) && index >= 0) {
    const element = elements[index];
    return element === undefined ? [] : [{ node: element, mappedRow: null, bilingual: false }];
  }
  if (RECORD_LANGUAGE_KEY.test(identWords(source.getText(node.property)))) {
    return elements.map((element) => ({ node: element, mappedRow: null, bilingual: true }));
  }
  return elements.every((element) => isStaticJoinedArabic(element, source))
    ? elements.map((element) => ({ node: element, mappedRow: null, bilingual: false }))
    : [];
}

function propertyTargetsFromCandidates(
  candidates: ObjectCandidates,
  propName: string,
  source: SourceCode,
): readonly ResolvedTarget[] {
  const targets = candidates.entries.flatMap((entry) => {
    const value = objectPropertyValue(entry.object, propName, source);
    return value === null ? [] : [{ node: value, mappedRow: entry.mappedRow, bilingual: false }];
  });
  if (candidates.mode === "any") return targets;
  return targets.length === candidates.entries.length && targets.length > 0 &&
    targets.every((target) => isStaticJoinedArabic(target.node, source)) ? targets : [];
}

function resolveObjects(input: Node, source: SourceCode): readonly ObjectCandidates[] {
  const walk = (nodeInput: Node, depth: number): readonly ObjectCandidates[] => {
    if (depth > MAX_OBJECT_DEPTH) return [];
    const node = unwrapMemo(behindConstants(nodeInput, source), source);
    if (node.type === "ObjectExpression") return [{ entries: [{ object: node, mappedRow: null }], mode: "any" }];
    if (node.type === "LogicalExpression") {
      return node.operator === "&&" ? walk(node.right, depth + 1) : [...walk(node.left, depth + 1), ...walk(node.right, depth + 1)];
    }
    if (node.type === "ConditionalExpression") return [...walk(node.consequent, depth + 1), ...walk(node.alternate, depth + 1)];
    if (node.type === "Identifier") return resolveMappedObjects(node, source);
    return node.type === "MemberExpression" ? resolveMemberObjects(node, source, depth, walk) : [];
  };
  return walk(input, 0);
}

function resolveMappedObjects(node: Identifier, source: SourceCode): readonly ObjectCandidates[] {
  const definition = stableDefinition(node, source);
  if (definition?.type !== "Parameter" || !isFunction(definition.node)) return [];
  const firstParam = definition.node.params[0];
  const array = firstParam === undefined ? null : mappedArrayOf(definition.node, source);
  if (firstParam === undefined || array === null) return [];
  const callback = definition.node;
  if (isWholeParameter(definition.name, firstParam)) {
    const entries = arrayElements(array, source).flatMap((element) => {
      const resolved = behindConstants(element, source);
      return resolved.type === "ObjectExpression" ? [{ object: resolved, mappedRow: { callback, row: resolved } }] : [];
    });
    return entries.length > 0 ? [{ entries, mode: "any" }] : [];
  }
  const prop = destructuredProperty(definition.name, firstParam);
  if (prop === null) return [];
  const entries = arrayElements(array, source).flatMap((element) => {
    const resolved = behindConstants(element, source);
    const value = resolved.type === "ObjectExpression" ? objectPropertyValue(resolved, prop.name, source) : null;
    const inner = value === null ? null : behindConstants(value, source);
    return resolved.type === "ObjectExpression" && inner?.type === "ObjectExpression"
      ? [{ object: inner, mappedRow: { callback, row: resolved } }]
      : [];
  });
  return entries.length > 0 ? [{ entries, mode: "any" }] : [];
}

function resolveMemberObjects(
  node: ESTree.MemberExpression,
  source: SourceCode,
  depth: number,
  walk: (input: Node, depth: number) => readonly ObjectCandidates[],
): readonly ObjectCandidates[] {
  const parents = walk(node.object, depth + 1);
  if (parents.length === 0) return indexedArrayObject(node, source);
  const key = staticPropertyName(node, source);
  if (key !== null) return parents.flatMap((parent) => staticMemberObjects(parent, key, source));
  if (!node.computed) return [];
  return parents.flatMap((parent) => dynamicMemberObjects(parent, node.property, source));
}

function staticMemberObjects(parent: ObjectCandidates, key: string, source: SourceCode): readonly ObjectCandidates[] {
  const entries = parent.entries.flatMap((entry) => {
    const value = objectPropertyValue(entry.object, key, source);
    const inner = value === null ? null : behindConstants(value, source);
    return inner?.type === "ObjectExpression" ? [{ object: inner, mappedRow: entry.mappedRow }] : [];
  });
  return entries.length > 0 ? [{ entries, mode: parent.mode }] : [];
}

function dynamicMemberObjects(parent: ObjectCandidates, key: Node, source: SourceCode): readonly ObjectCandidates[] {
  const mode: MatchMode = parent.mode === "all" || !isLanguageRecordLookup(parent.entries, key, source) ? "all" : "any";
  const entries: ObjectCandidate[] = [];
  for (const entry of parent.entries) {
    const nested = nestedObjectValues(entry.object, mode, source);
    if (nested === null) return [];
    for (const object of nested) entries.push({ object, mappedRow: entry.mappedRow });
  }
  return entries.length > 0 ? [{ entries, mode }] : [];
}

function nestedObjectValues(
  object: ESTree.ObjectExpression,
  mode: MatchMode,
  source: SourceCode,
): readonly ESTree.ObjectExpression[] | null {
  const found: ESTree.ObjectExpression[] = [];
  for (const entry of object.properties) {
    const inner = entry.type === "Property" && entry.kind === "init" ? behindConstants(entry.value, source) : null;
    if (inner?.type === "ObjectExpression") found.push(inner);
    else if (mode === "all") return null;
  }
  return found.length > 0 || mode === "any" ? found : null;
}

function indexedArrayObject(node: ESTree.MemberExpression, source: SourceCode): readonly ObjectCandidates[] {
  const array = node.computed ? resolveArray(node.object, source) : null;
  const index = array === null ? undefined : staticLiteralValue(node.property, source)?.value;
  if (array === null || typeof index !== "number" || !Number.isInteger(index) || index < 0) return [];
  const element = arrayElements(array, source)[index];
  const inner = element === undefined ? null : behindConstants(element, source);
  return inner?.type === "ObjectExpression" ? [{ entries: [{ object: inner, mappedRow: null }], mode: "any" }] : [];
}

function isLanguageRecordLookup(entries: readonly ObjectCandidate[], key: Node, source: SourceCode): boolean {
  const keyWords = identWords(source.getText(key));
  const keys = entries.flatMap(({ object }) =>
    object.properties.flatMap((entry) => {
      if (entry.type !== "Property" || entry.kind !== "init") return [];
      const name = staticPropertyName(entry, source);
      return name === null ? [] : [name];
    }));
  if (RECORD_LANGUAGE_KEY.test(keyWords) && keys.some((name) => LANGUAGE_PROP_KEY.test(name))) return true;
  return RECORD_DIRECTION_KEY.test(keyWords) && keys.some((name) => DIRECTION_PROP_KEY.test(name));
}

function mappedArrayOf(fn: FunctionNode, source: SourceCode): ESTree.ArrayExpression | null {
  const argument = outerExpression(fn);
  const call = parentOf(argument);
  if (call?.type !== "CallExpression" || call.arguments[0] !== argument) return null;
  const callee = unwrapChain(call.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return callee.type === "MemberExpression" && method !== null && ARRAY_ITERATORS.has(method) ? resolveArray(callee.object, source) : null;
}

function resolveArray(input: Node, source: SourceCode): ESTree.ArrayExpression | null {
  let current = unwrapMemo(behindConstants(input, source), source);
  for (let depth = 0; depth < MAX_OBJECT_DEPTH && current.type === "CallExpression"; depth += 1) {
    const callee = unwrapChain(current.callee);
    const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
    if (callee.type !== "MemberExpression" || method === null || !ARRAY_PASSTHROUGH.has(method)) break;
    current = unwrapMemo(behindConstants(callee.object, source), source);
  }
  return current.type === "ArrayExpression" ? current : null;
}

function unwrapMemo(node: Node, source: SourceCode): Node {
  if (node.type !== "CallExpression" || !isNamedCall(node, "useMemo")) return node;
  const first = node.arguments[0];
  const fn = first === undefined ? null : stableFunction(source, first);
  if (fn === null) return node;
  const [only, extra] = returnedExpressions(fn);
  return only !== undefined && extra === undefined ? behindConstants(only, source) : node;
}

function isNamedCall(call: ESTree.CallExpression, name: string): boolean {
  const callee = unwrapChain(call.callee);
  return callee.type === "Identifier" ? callee.name === name : callee.type === "MemberExpression" && getPropertyName(callee) === name;
}

function returnedExpressions(fn: FunctionNode): readonly Node[] {
  if (fn.body === null) return [];
  if (fn.body.type !== "BlockStatement") return [fn.body];
  const results: Node[] = [];
  const walk = (node: Node): void => {
    if (isFunction(node)) return;
    if (node.type === "ReturnStatement") {
      if (node.argument !== null) results.push(node.argument);
      return;
    }
    forEachOwnAstChild(node, walk);
  };
  forEachOwnAstChild(fn.body, walk);
  return results;
}

function arrayElements(array: ESTree.ArrayExpression, source: SourceCode): readonly Node[] {
  const items: Node[] = [];
  for (const element of array.elements) {
    if (element === null) continue;
    if (element.type !== "SpreadElement") {
      items.push(element);
      continue;
    }
    const spread = behindConstants(element.argument, source);
    if (spread.type === "ArrayExpression") {
      for (const nested of spread.elements) {
        if (nested !== null && nested.type !== "SpreadElement") items.push(nested);
      }
    }
  }
  return items;
}

function objectPropertyValue(object: ESTree.ObjectExpression, name: string, source: SourceCode): Node | null {
  const property = object.properties.findLast((entry) =>
    entry.type === "Property" && entry.kind === "init" && staticPropertyName(entry, source) === name);
  return property?.type === "Property" ? property.value : null;
}

function isStaticJoinedArabic(node: Node, source: SourceCode): boolean {
  const text = scopedStaticString(node, source);
  if (text !== null) return JOINED.test(text);
  const unwrapped = behindConstants(node, source);
  return unwrapped.type === "TemplateLiteral" && unwrapped.quasis.some((quasi) => JOINED.test(quasi.value.cooked ?? ""));
}

function componentBinding(fn: FunctionNode, source: SourceCode): TsVariable | null {
  if (fn.type === "FunctionDeclaration") {
    const binding = fn.id === null ? undefined : declaredBinding(fn, fn.id, source);
    return binding !== undefined && stableValueBinding(binding) ? binding : null;
  }
  let current: Node = outerExpression(fn);
  let parent = parentOf(current);
  if (parent?.type === "CallExpression" && parent.arguments[0] === current && isComponentWrapper(parent.callee)) {
    current = outerExpression(parent);
    parent = parentOf(current);
  }
  if (parent?.type !== "VariableDeclarator" || parent.id.type !== "Identifier") return null;
  const declaration = parentOf(parent);
  if (declaration === null || !isConstDeclaration(declaration)) return null;
  const binding = declaredBinding(declaration, parent.id, source);
  return binding !== undefined && stableValueBinding(binding) ? binding : null;
}

function isComponentWrapper(callee: Node): boolean {
  const node = unwrapChain(callee);
  const name = node.type === "Identifier" ? node.name : node.type === "MemberExpression" ? getPropertyName(node) : null;
  return name !== null && COMPONENT_WRAPPERS.has(name);
}

function jsxCallSites(binding: TsVariable): readonly ESTree.JSXElement[] {
  const sites: ESTree.JSXElement[] = [];
  for (const reference of binding.references) {
    if (reference.init === true) continue;
    const opening = parentOf(reference.identifier);
    if (opening?.type !== "JSXOpeningElement" || !Object.is(opening.name, reference.identifier)) continue;
    const element = parentOf(opening);
    if (element?.type === "JSXElement") sites.push(element);
  }
  return sites;
}

function propTargetsAt(site: ESTree.JSXElement, prop: ComponentPropRef): readonly Node[] {
  if (prop.name === "children") {
    const targets: Node[] = [...site.children];
    const attribute = effectivePropAttribute(site.openingElement, "children");
    if (attribute !== null && attribute !== "spread" && attribute.value !== null) targets.push(attribute.value);
    if (targets.length === 0 && prop.fallback !== null) targets.push(prop.fallback);
    return targets;
  }
  const attribute = effectivePropAttribute(site.openingElement, prop.name);
  if (attribute === "spread") return [];
  if (attribute === null) return prop.fallback === null ? [] : [prop.fallback];
  return attribute.value === null ? [] : [attribute.value];
}

function propReference(input: Node, source: SourceCode): ComponentPropRef | null {
  const node = behindConstants(input, source);
  if (node.type === "Identifier") return identifierPropReference(node, source);
  if (node.type !== "MemberExpression") return null;
  const name = staticPropertyName(node, source);
  const component = name === null ? null : wholePropsComponent(node.object, source);
  return name !== null && component !== null ? { component, name, fallback: null } : null;
}

function identifierPropReference(node: Identifier, source: SourceCode): ComponentPropRef | null {
  const definition = stableDefinition(node, source);
  if (definition === null) return null;
  if (definition.type === "Parameter" && isFunction(definition.node)) {
    const firstParam = definition.node.params[0];
    const prop = firstParam === undefined ? null : destructuredProperty(definition.name, firstParam);
    return prop === null ? null : { component: definition.node, name: prop.name, fallback: prop.fallback };
  }
  if (definition.type !== "Variable" || definition.node.type !== "VariableDeclarator" ||
    !isConstDeclaration(parentOf(definition.node)) || definition.node.init === null) return null;
  const prop = destructuredProperty(definition.name, definition.node.id);
  const component = prop === null ? null : wholePropsComponent(definition.node.init, source);
  return prop !== null && component !== null ? { component, name: prop.name, fallback: prop.fallback } : null;
}

function wholePropsComponent(input: Node, source: SourceCode): FunctionNode | null {
  const node = behindConstants(input, source);
  const definition = node.type === "Identifier" ? stableDefinition(node, source) : null;
  if (definition?.type !== "Parameter" || !isFunction(definition.node)) return null;
  const firstParam = definition.node.params[0];
  return firstParam !== undefined && isWholeParameter(definition.name, firstParam) ? definition.node : null;
}

function stableDefinition(node: Identifier, source: SourceCode): TsDefinition | null {
  const variable = findVariable(source.getScope(node), node.name);
  const definition = variable?.defs.length === 1 ? variable.defs[0] : undefined;
  return variable !== null && definition !== undefined && stableValueBinding(variable) ? definition : null;
}

function destructuredProperty(bindingName: Node, rawPattern: Node): DestructuredProp | null {
  const pattern = rawPattern.type === "AssignmentPattern" ? rawPattern.left : rawPattern;
  if (pattern.type !== "ObjectPattern") return null;
  for (const entry of pattern.properties) {
    if (entry.type !== "Property") continue;
    const target = entry.value.type === "AssignmentPattern" ? entry.value.left : entry.value;
    if (target !== bindingName) continue;
    const name = getPropertyName(entry);
    return name === null ? null : { name, fallback: entry.value.type === "AssignmentPattern" ? entry.value.right : null };
  }
  return null;
}

function isWholeParameter(bindingName: Node, rawPattern: Node): boolean {
  const pattern = rawPattern.type === "AssignmentPattern" ? rawPattern.left : rawPattern;
  if (pattern === bindingName) return true;
  return pattern.type === "ObjectPattern" && pattern.properties.some((entry) =>
    entry.type === "RestElement" && entry.argument === bindingName);
}

function effectivePropAttribute(opening: ESTree.JSXOpeningElement, name: string): ESTree.JSXAttribute | "spread" | null {
  for (let i = opening.attributes.length - 1; i >= 0; i -= 1) {
    const entry = opening.attributes[i];
    if (entry === undefined) continue;
    if (entry.type === "JSXSpreadAttribute") return "spread";
    if (entry.name.type === "JSXIdentifier" && entry.name.name === name) return entry;
  }
  return null;
}

function styleAttributeOf(opening: ESTree.JSXOpeningElement): ESTree.JSXAttribute | null {
  const style = opening.attributes.findLast((entry) =>
    entry.type === "JSXAttribute" && entry.name.type === "JSXIdentifier" && entry.name.name === "style");
  return style?.type === "JSXAttribute" ? style : null;
}

function staticLiteralValue(node: Node, source: SourceCode): { readonly value: unknown } | null {
  const resolved = behindConstants(node, source);
  if (resolved.type === "Identifier" && resolved.name === "undefined" && isUnshadowedGlobal(source, resolved)) {
    return { value: undefined };
  }
  return staticValue(resolved);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Disallow positive letter-spacing on text with joined Arabic letters.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      spacedArabic:
        "`{{spacing}}` pulls the joined letters of this Arabic text apart in Safari, and other browsers ignore it. Drop it on Arabic text, or apply it only to English (such as `ltr:tracking-wider` under an explicit `dir` attribute, or a language condition).",
    },
  },
  createOnce(context) {
    return {
      before() {
        return JOINED.test(context.sourceCode.text) && isProductCode(context) ? undefined : false;
      },
      JSXElement(element) {
        const source = context.sourceCode;
        if (isUnrenderedCarrier(element, source)) return;
        const owner = enclosingComponent(element, source);
        const outerConditions = [...conditionsOf(element, owner, source), ...ifConditionsOf(element, owner, source)];
        const spacings: readonly ConditionedSpacing[] = spacingsOf(element, source).map((spacing) => ({
          ...spacing,
          conditions: conditionsOf(spacing.node, element, source),
        }));
        const rawPositive = spacings.filter(({ variant, isPositive }) => isPositive && OWN_TEXT_VARIANTS.test(variant));
        const positive = rawPositive.filter((spacing) => !isLanguageGuarded(spacing, rawPositive, source));
        if (positive.length === 0) return;
        const texts = arabicTexts(element, source);
        const spacing = positive.find((candidate) => texts.some((text) => reachesArabic(element, candidate, spacings, outerConditions, text, source)));
        if (spacing === undefined) return;
        context.report({
          node: spacing.reportNode ?? effectiveClassNameAttribute(element.openingElement) ?? element.openingElement,
          messageId: "spacedArabic",
          data: { spacing: spacing.label },
        });
      },
    };
  },
});
