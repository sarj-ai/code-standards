/** @fileoverview no-magic-arithmetic — Name nontrivial numeric factors and timing limits. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasLocalValueBinding } from "../utils/has-local-value-binding.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-magic-arithmetic";
const SUMMARY = "Name nontrivial numeric factors and timing limits.";
const TRIVIAL: ReadonlySet<unknown> = new Set([-2, -1, 0, 1, 2]);
const NAMED_CONSTANT = /^_?[A-Z][A-Z0-9_]*$/u;
const TIMER_NAMES: ReadonlySet<string> = new Set(["setTimeout", "setInterval"]);
const GLOBAL_RECEIVERS: ReadonlySet<string> = new Set(["globalThis", "window", "self"]);
const MILLISECONDS_PER_DAY = 86_400_000;
const MS_UNIT_FACTORS: ReadonlySet<unknown> = new Set([60_000, 3_600_000, MILLISECONDS_PER_DAY]);
const UNIT_FACTORS: ReadonlySet<unknown> = new Set([24, 60, 1000, 3600, 60_000, 86_400, 3_600_000, MILLISECONDS_PER_DAY]);
const UNIT_WORD = /(?:^|_)(?:secs|seconds|mins|minutes|hrs|hours|days|weeks)(?:_|$)/u;
const UNIT_SUFFIX = /_(?:S|SEC|MIN|H|HR)$/u;
/** `SECONDS` and `MINUTES_PER_HOUR` name a unit, not an amount. */
const UNIT_CONSTANT = /^[A-Z]+$|(?:_|[a-z])(?:PER|IN|Per|In)(?:_|[A-Z])/u;
/** `days - 30` still holds an amount without a name. */
const OTHER_NUMBER = /(?<![\w$.])(?![012](?![\w.]))\d/u;
const NUMERIC_CALL = /^(?:Number|Math\.\w+)$/u;

/** The operands of a whole product, without signs. */
function factors(input: Node): readonly Node[] {
  const node = unwrapExpression(input);
  if (node.type === "UnaryExpression" && !multiplication(unwrapExpression(node.argument))) return factors(node.argument);
  return node.type === "BinaryExpression" && node.operator === "*" ? [...factors(node.left), ...factors(node.right)] : [node];
}

/** Whether the product names its amount, or has another number to report. */
function isExplainedUnit(unit: Node, product: readonly Node[], source: Readonly<SourceCode>): boolean {
  const literals = product.flatMap((factor) => factor.type === "Literal" && !TRIVIAL.has(factor.value) ? [factor] : []);
  return literals[0] !== unit || literals.some(({ value }) => !UNIT_FACTORS.has(value)) ||
    product.some((factor) => !OTHER_NUMBER.test(source.getText(factor)) && namesUnit(factor, source));
}

function namesUnit(input: Node, source: Readonly<SourceCode>): boolean {
  const node = unwrapExpression(input);
  const name = node.type === "Identifier" ? node.name : getPropertyName(node);
  if (name !== null) {
    return !UNIT_CONSTANT.test(name) && (UNIT_SUFFIX.test(name) || UNIT_WORD.test(splitIdentifier(name).join("_")));
  }
  switch (node.type) {
    case "ChainExpression":
      return namesUnit(node.expression, source);
    case "MemberExpression":
      return namesUnit(node.object, source);
    case "BinaryExpression":
    case "LogicalExpression":
      return namesUnit(node.left, source) || namesUnit(node.right, source);
    case "CallExpression":
      return namesUnit(node.callee, source) ||
        NUMERIC_CALL.test(source.getText(node.callee)) && node.arguments.some((argument) => namesUnit(argument, source));
    default:
      return false;
  }
}

function timingExpression(expression: Node, whole: Node, product: readonly Node[], source: Readonly<SourceCode>): boolean {
  if (isTimerDelayExpression(expression, source)) return true;
  const parent = parentOf(whole);
  if (parent?.type !== "BinaryExpression") return false;
  return dayDivision(expression, product, parent, source) || timestampOffset(whole, product, parent, source);
}

// Walks outward from a numeric literal to an enclosing timer delay argument, including additive and Math.min/max expressions.
function isTimerDelayExpression(expression: Node, source: Readonly<SourceCode>): boolean {
  let value = expression;
  let parent = parentOf(value);
  let conditional = false;
  while (parent !== null) {
    if (parent.type === "CallExpression" && timerDelay(parent, source) === value) {
      return !conditional || parent.arguments[0]?.type !== "SpreadElement";
    }
    const step = timingBranchStep(parent, value, source);
    if (step === "stop" || step === "invalid") return false;
    if (step === "branch") conditional = true;
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  return false;
}

function timingBranchStep(parent: Node, value: Node, source: Readonly<SourceCode>): "branch" | "invalid" | "multiply" | "stop" {
  if (parent.type === "ConditionalExpression") return parent.test === value ? "invalid" : "branch";
  if (parent.type === "LogicalExpression" && (parent.operator === "??" || parent.operator === "||")) {
    return parent.right === value ? "branch" : "invalid";
  }
  if (
    (parent.type === "BinaryExpression" && (parent.operator === "+" || parent.operator === "-")) ||
    (parent.type === "CallExpression" && isMathClamp(parent, value, source))
  ) {
    return "branch";
  }
  return multiplication(parent) ? "multiply" : "stop";
}

function isMathClamp(call: ESTree.CallExpression, value: Node, source: Readonly<SourceCode>): boolean {
  if (call.optional || call.callee === value) return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  if (method !== "min" && method !== "max") return false;
  const owner = unwrapExpression(callee.object);
  return owner.type === "Identifier" && owner.name === "Math" && !hasLocalValueBinding(source, owner);
}

function dayDivision(
  expression: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "BinaryExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if (
    parent.operator !== "/" ||
    parent.right !== expression ||
    !product.some((factor) => factor.type === "Literal" && factor.value === MILLISECONDS_PER_DAY)
  ) {
    return false;
  }
  const elapsed = unwrapExpression(parent.left);
  return elapsed.type === "BinaryExpression" && elapsed.operator === "-" &&
    timestampCall(elapsed.left, source) && timestampCall(elapsed.right, source);
}

function timestampOffset(
  value: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "BinaryExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if ((parent.operator !== "+" && parent.operator !== "-") || (parent.operator === "-" && parent.left === value)) return false;
  const hasMsUnit = product.some((factor) => factor.type === "Literal" && MS_UNIT_FACTORS.has(factor.value));
  const unwrapped = unwrapExpression(value);
  const isNestedProduct = unwrapped.type === "BinaryExpression" &&
    (multiplication(unwrapExpression(unwrapped.left)) || multiplication(unwrapExpression(unwrapped.right)));
  if (!hasMsUnit && !isNestedProduct) return false;
  const other = parent.right === value ? parent.left : parent.right;
  if (timestampCall(other, source)) return true;
  const timestamp = outerExpression(parent);
  const date = parentOf(timestamp);
  return date?.type === "NewExpression" && date.arguments[0] === timestamp &&
    date.callee.type === "Identifier" && date.callee.name === "Date" && !hasLocalValueBinding(source, date.callee);
}

function timestampCall(input: Node, source: Readonly<SourceCode>): boolean {
  const call = unwrapExpression(input);
  if (call.type !== "CallExpression" || call.optional) return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  if (method === "getTime") return call.arguments.length === 0;
  const owner = unwrapExpression(callee.object);
  if (owner.type !== "Identifier" || owner.name !== "Date" || hasLocalValueBinding(source, owner)) return false;
  return method === "now" && call.arguments.length === 0 ||
    method === "parse" && call.arguments.length === 1 && call.arguments[0]?.type !== "SpreadElement";
}

function multiplication(node: Node) {
  return node.type === "BinaryExpression" && node.operator === "*";
}

function timerDelay(call: ESTree.CallExpression, source: Readonly<SourceCode>): Node | undefined {
  if (call.optional) return undefined;
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") {
    const index = timerArgument(callee, source);
    return index === undefined ? undefined : call.arguments[index];
  }
  if (callee.type !== "MemberExpression" || callee.optional) return undefined;
  const method = getPropertyName(callee);
  if (method === "timeout" && isAbortSignalConstructor(callee.object, source)) return call.arguments[0];
  if (method !== null && TIMER_NAMES.has(method) && isGlobalReceiver(unwrapExpression(callee.object), source)) return call.arguments[1];
  return undefined;
}

function timerArgument(callee: Extract<Node, { type: "Identifier" }>, source: Readonly<SourceCode>): 0 | 1 | undefined {
  if (TIMER_NAMES.has(callee.name) && !hasLocalValueBinding(source, callee)) return 1;
  const binding = findVariable(source.getScope(callee), callee.name);
  const definition = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || definition?.type !== "ImportSpecifier" || definition.importKind === "type") return undefined;
  const declaration = parentOf(definition);
  if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type" ||
    !TIMER_NAMES.has(importSpecifierName(definition))) return undefined;
  if (declaration.source.value === "node:timers/promises" || declaration.source.value === "timers/promises") return 0;
  if (declaration.source.value === "node:timers" || declaration.source.value === "timers") return 1;
  return undefined;
}

function isAbortSignalConstructor(input: Node, source: Readonly<SourceCode>): boolean {
  const owner = unwrapExpression(input);
  if (owner.type === "Identifier") return owner.name === "AbortSignal" && !hasLocalValueBinding(source, owner);
  return owner.type === "MemberExpression" && !owner.optional && getPropertyName(owner) === "AbortSignal" &&
    isGlobalReceiver(unwrapExpression(owner.object), source);
}

function isGlobalReceiver(node: Node, source: Readonly<SourceCode>): boolean {
  return node.type === "Identifier" && GLOBAL_RECEIVERS.has(node.name) && !hasLocalValueBinding(source, node);
}

function runtimeUse(expression: Node): boolean {
  let child = expression;
  for (let parent = parentOf(child); parent !== null; parent = parentOf(child)) {
    switch (parent.type) {
      case "VariableDeclarator":
        if (parent.init === child && parent.id.type === "Identifier" && NAMED_CONSTANT.test(parent.id.name)) {
          const declaration = parentOf(parent);
          if (declaration?.type === "VariableDeclaration" && declaration.kind === "const") return false;
        }
        break;
      case "TSAsExpression":
      case "TSTypeAssertion":
        if (parent.typeAnnotation.type === "TSTypeReference" && parent.typeAnnotation.typeName.type === "Identifier" &&
          parent.typeAnnotation.typeName.name === "const") return false;
        break;
      case "ClassDeclaration":
      case "ClassExpression":
        return false;
      case "FunctionDeclaration":
      case "FunctionExpression":
      case "ArrowFunctionExpression":
        return parent.body === child;
    }
    child = parent;
  }
  return false;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: { nameNumericFactor: "Name this numeric factor or timing limit with its purpose and units." },
  },
  createOnce(context) {
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(path) || isGeneratedFile(path, context.sourceCode.text)) return false;
        return undefined;
      },
      Literal(node) {
        if (typeof node.value !== "number" || TRIVIAL.has(node.value)) return;
        let expression = outerExpression(node);
        const unary = parentOf(expression);
        if (unary?.type === "UnaryExpression" && (unary.operator === "+" || unary.operator === "-")) expression = outerExpression(unary);
        let whole = expression;
        for (let parent = parentOf(whole); parent !== null && multiplication(parent); parent = parentOf(whole)) whole = outerExpression(parent);
        const product = factors(whole);
        if (UNIT_FACTORS.has(node.value) && isExplainedUnit(node, product, context.sourceCode)) return;
        if (timingExpression(expression, whole, product, context.sourceCode) && runtimeUse(expression)) {
          context.report({ node: expression, messageId: "nameNumericFactor" });
        }
      },
    };
  },
});
