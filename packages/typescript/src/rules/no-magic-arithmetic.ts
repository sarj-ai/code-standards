/** @fileoverview no-magic-arithmetic — Name nontrivial numeric factors and timing limits. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { GLOBAL_RECEIVERS } from "../utils/built-in-names.js";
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
const MILLISECONDS_PER_DAY = 86_400_000;
const MS_UNIT_FACTORS: ReadonlySet<unknown> = new Set([60_000, 3_600_000, MILLISECONDS_PER_DAY]);
const SECOND_UNIT_FACTORS: ReadonlySet<unknown> = new Set([60, 3600, 86_400]);
const UNIT_FACTORS: ReadonlySet<unknown> = new Set([24, 60, 1000, 3600, 60_000, 86_400, 3_600_000, MILLISECONDS_PER_DAY]);
const MATH_TIMING_METHODS: ReadonlySet<string> = new Set(["min", "max", "floor", "ceil", "round"]);
const MATH_ROUNDING_METHODS: ReadonlySet<string> = new Set(["floor", "ceil", "round"]);
const MATH_CLAMP_METHODS: ReadonlySet<string> = new Set(["min", "max"]);
const MATH_ABS_METHODS: ReadonlySet<string> = new Set(["abs"]);
const RELATIONAL_OPERATORS: ReadonlySet<ESTree.BinaryExpression["operator"]> = new Set(["<", "<=", ">", ">="]);
const UNIT_SUFFIX = /_(?:S|SEC|MIN|H|HR)$/u;
// Single uppercase words like `SECONDS` name a unit, not an amount.
const ALL_CAPS_WORD = /^[A-Z]+$/u;
const FULL_UNIT_WORD = /^(?:hours?|minutes?|seconds|days?|weeks?|hrs|mins|secs)$/u;
const TIME_MODIFIER = /^(?:ago|later|earlier)$/u;
const DURATION_PREFIX =
  /^(?:age|backoff|break|buffer|cache|cadence|call|check|close|cooldown|cutoff|debounce|delay|drain|drift|duration|elapsed|end|expire|expiry|flush|from|grace|heartbeat|hold|idle|interval|keepalive|lag|lead|lease|lock|lockout|lookback|mute|notice|offset|open|pause|poll|prep|quiet|ramp|refresh|reminder|reply|response|retention|retry|ring|seen|session|settle|shift|since|skew|sla|sleep|slot|snooze|soak|span|stale|start|step|sync|talk|thaw|throttle|timeout|to|travel|ttl|turnaround|visit|wait|warmup|warning|window|work)$/u;
const MS_UNIT_SUFFIX = /^(?:ms|msec|milliseconds?)$/u;
const DIGITS_ONLY = /^\d+$/u;
/** `days - 30` still holds an amount without a name. */
const OTHER_NUMBER = /(?<![\w$.])(?![012](?![\w.]))\d/u;
const NUMERIC_CALL = /^(?:Number|Math\.\w+)$/u;
const MAX_CONST_TRACE_DEPTH = 3;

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
  if (name !== null) return isUnitName(name);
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

function isUnitName(name: string): boolean {
  if (ALL_CAPS_WORD.test(name)) return false;
  const parts = splitIdentifier(name);
  if (
    parts.length === 0 ||
    parts[0] === "one" ||
    parts.some((part, index) =>
      MS_UNIT_SUFFIX.test(part) || part === "per" || (part === "in" && index > 0 && index < parts.length - 1)
    )
  ) {
    return false;
  }
  if (UNIT_SUFFIX.test(name)) return true;
  let end = parts.length;
  while (end > 0 && DIGITS_ONLY.test(parts[end - 1] ?? "")) end -= 1;
  const last = parts[end - 1];
  if (last === undefined) return false;
  const prev = parts[end - 2];
  return (
    parts.some((part) => FULL_UNIT_WORD.test(part)) ||
    last === "second" ||
    last === "sec" ||
    last === "hr" ||
    (last === "min" && prev !== undefined && DURATION_PREFIX.test(prev)) ||
    parts.some((part, index) => {
      const next = parts[index + 1];
      return next !== undefined && (part === "second" || part === "sec" || part === "min" || part === "hr") && TIME_MODIFIER.test(next);
    })
  );
}

function timingExpression(expression: Node, whole: Node, product: readonly Node[], source: Readonly<SourceCode>): boolean {
  if (isTimerDelayExpression(expression, source)) return true;
  const parent = parentOf(whole);
  if (parent?.type === "AssignmentExpression") return timestampStep(whole, product, parent, source);
  if (parent?.type === "BinaryExpression") {
    return elapsedUnitDivision(whole, product, parent, source) ||
      elapsedComparison(whole, product, parent, source) ||
      timestampOffset(whole, whole, product, parent, source);
  }
  const rounded = unwrapMathRounding(whole, source);
  if (rounded === null) return false;
  const roundedParent = parentOf(rounded);
  return roundedParent?.type === "BinaryExpression" && timestampOffset(rounded, whole, product, roundedParent, source);
}

// Walks outward from a numeric literal to an enclosing timer delay argument, including arithmetic and Math helpers.
function isTimerDelayExpression(expression: Node, source: Readonly<SourceCode>): boolean {
  let value = expression;
  let parent = parentOf(value);
  while (parent !== null) {
    if (parent.type === "CallExpression" && timerDelay(parent, source) === value) return true;
    if (!isTimerDelayParent(parent, value, source)) return false;
    value = outerExpression(parent);
    parent = parentOf(value);
  }
  return false;
}

function isTimerDelayParent(parent: Node, value: Node, source: Readonly<SourceCode>): boolean {
  if (parent.type === "ConditionalExpression") return parent.test !== value;
  if (parent.type === "LogicalExpression") {
    return (parent.operator === "??" || parent.operator === "||") && parent.right === value;
  }
  if (parent.type === "BinaryExpression") {
    return parent.operator === "*" || parent.operator === "+" || parent.operator === "-" || parent.operator === "/";
  }
  return parent.type === "CallExpression" && parent.callee !== value &&
    isMathMethodCall(parent, MATH_TIMING_METHODS, source);
}

function elapsedUnitDivision(
  whole: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "BinaryExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if (
    parent.operator !== "/" ||
    parent.right !== whole ||
    !product.every((factor) => factor.type === "Literal" && typeof factor.value === "number") ||
    !hasMsUnitConversion(product)
  ) {
    return false;
  }
  const dividend = unwrapExpression(parent.left);
  return isTimestampValue(dividend, source) || isTimestampSubtraction(dividend, source);
}

function elapsedComparison(
  whole: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "BinaryExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if (!RELATIONAL_OPERATORS.has(parent.operator) || !isElapsedThreshold(product)) return false;
  const other = parent.left === whole ? parent.right : parent.left;
  return isTimestampSubtraction(other, source);
}

function timestampStep(
  whole: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "AssignmentExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if ((parent.operator !== "+=" && parent.operator !== "-=") || parent.right !== whole) return false;
  return hasMsUnitConversion(product) && isTimestampVariable(parent.left, source);
}

function timestampOffset(
  value: Node,
  whole: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "BinaryExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if ((parent.operator !== "+" && parent.operator !== "-") || (parent.operator === "-" && parent.left === value)) return false;
  const unwrapped = unwrapExpression(whole);
  const isNestedProduct = unwrapped.type === "BinaryExpression" &&
    (multiplication(unwrapExpression(unwrapped.left)) || multiplication(unwrapExpression(unwrapped.right)));
  if (!hasMsUnitConversion(product) && !isNestedProduct) return false;
  let chainRoot = outerExpression(parent);
  let subtractedAfter = false;
  for (
    let enclosing = parentOf(chainRoot);
    enclosing?.type === "BinaryExpression" && (enclosing.operator === "+" || enclosing.operator === "-");
    enclosing = parentOf(chainRoot)
  ) {
    if (enclosing.operator === "-" && enclosing.left === chainRoot && leftmostAdditiveTerm(chainRoot) === value) {
      subtractedAfter = true;
    }
    chainRoot = outerExpression(enclosing);
  }
  if (hasPositiveTimestampCall(chainRoot, value, source)) return true;
  if (subtractedAfter) return false;
  return reachesDateConstructor(chainRoot, source);
}

function unwrapMathRounding(whole: Node, source: Readonly<SourceCode>): Node | null {
  const call = parentOf(whole);
  if (
    call?.type !== "CallExpression" ||
    call.arguments.length !== 1 ||
    call.arguments[0] !== whole ||
    !isMathMethodCall(call, MATH_ROUNDING_METHODS, source)
  ) {
    return null;
  }
  return outerExpression(call);
}

function reachesDateConstructor(chainRoot: Node, source: Readonly<SourceCode>): boolean {
  let current = chainRoot;
  for (let enclosing = parentOf(current); enclosing !== null; enclosing = parentOf(current)) {
    if (enclosing.type === "NewExpression") {
      return enclosing.arguments.length === 1 && enclosing.arguments[0] === current &&
        enclosing.callee.type === "Identifier" && enclosing.callee.name === "Date" &&
        !hasLocalValueBinding(source, enclosing.callee);
    }
    if (
      (enclosing.type === "CallExpression" && enclosing.callee !== current && isMathMethodCall(enclosing, MATH_CLAMP_METHODS, source)) ||
      (enclosing.type === "BinaryExpression" &&
        (enclosing.operator === "+" || (enclosing.operator === "-" && enclosing.left === current)))
    ) {
      current = outerExpression(enclosing);
      continue;
    }
    return false;
  }
  return false;
}

function isElapsedThreshold(product: readonly Node[]): boolean {
  const [only, extra] = product;
  if (only !== undefined && extra === undefined) {
    return only.type === "Literal" && typeof only.value === "number" && only.value > 2;
  }
  return hasMsUnitConversion(product) ||
    (product.every((factor) => factor.type === "Literal" && typeof factor.value === "number") &&
      product.some((factor) => factor.type === "Literal" && factor.value === 1000));
}

function isTimestampVariable(node: Node, source: Readonly<SourceCode>): boolean {
  const target = unwrapExpression(node);
  if (target.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(target), target.name);
  const definition = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || definition?.type !== "VariableDeclarator") return false;
  return definition.id.type === "Identifier" && definition.init !== null && isTimestampValue(definition.init, source);
}

function isTimestampSubtraction(input: Node, source: Readonly<SourceCode>, depth = 0): boolean {
  const node = unwrapMathAbs(input, source);
  if (node.type === "BinaryExpression" && node.operator === "-") {
    return isTimestampValue(node.left, source, depth) || isTimestampValue(node.right, source, depth);
  }
  if (depth >= MAX_CONST_TRACE_DEPTH || node.type !== "Identifier") return false;
  const init = constInitializer(node, source);
  return init !== null && isTimestampSubtraction(init, source, depth + 1);
}

function unwrapMathAbs(input: Node, source: Readonly<SourceCode>): Node {
  const node = unwrapExpression(input);
  if (node.type === "CallExpression" && isMathMethodCall(node, MATH_ABS_METHODS, source)) {
    const [only, extra] = node.arguments;
    if (only !== undefined && extra === undefined && only.type !== "SpreadElement") {
      return unwrapExpression(only);
    }
  }
  return node;
}

function isTimestampValue(input: Node, source: Readonly<SourceCode>, depth = 0): boolean {
  const node = unwrapExpression(input);
  if (timestampCall(node, source)) return true;
  if (depth >= MAX_CONST_TRACE_DEPTH || node.type !== "Identifier") return false;
  const init = constInitializer(node, source);
  return init !== null && isTimestampValue(init, source, depth + 1);
}

// Resolves a prior immutable same-function/module const initializer for a local identifier.
function constInitializer(
  identifier: Extract<Node, { type: "Identifier" }>,
  source: Readonly<SourceCode>,
): Node | null {
  const binding = findVariable(source.getScope(identifier), identifier.name);
  if (binding === null || binding.defs.length !== 1) return null;
  const definition = binding.defs[0]?.node;
  if (definition?.type !== "VariableDeclarator" || definition.id.type !== "Identifier" || definition.init === null) {
    return null;
  }
  const declaration = parentOf(definition);
  if (
    declaration?.type !== "VariableDeclaration" ||
    declaration.kind !== "const" ||
    enclosingFunction(identifier) !== enclosingFunction(definition) ||
    definition.range[0] >= identifier.range[0] ||
    binding.references.some((reference) => reference.isWrite() && reference.init !== true)
  ) {
    return null;
  }
  return definition.init;
}

function enclosingFunction(node: Node): Node | null {
  let current = parentOf(node);
  while (current !== null) {
    if (isFunction(current)) return current;
    current = parentOf(current);
  }
  return null;
}

function isMathMethodCall(
  call: ESTree.CallExpression,
  methods: ReadonlySet<string>,
  source: Readonly<SourceCode>,
): boolean {
  if (call.optional) return false;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.optional) return false;
  const method = getPropertyName(callee);
  if (method === null || !methods.has(method)) return false;
  const owner = unwrapExpression(callee.object);
  return owner.type === "Identifier" && owner.name === "Math" && !hasLocalValueBinding(source, owner);
}

function hasMsUnitConversion(product: readonly Node[]): boolean {
  let hasThousand = false;
  let hasSeconds = false;
  for (const factor of product) {
    if (factor.type !== "Literal") continue;
    if (MS_UNIT_FACTORS.has(factor.value)) return true;
    if (factor.value === 1000) hasThousand = true;
    else if (SECOND_UNIT_FACTORS.has(factor.value)) hasSeconds = true;
  }
  return hasThousand && hasSeconds;
}

function leftmostAdditiveTerm(node: Node): Node {
  let current = node;
  let unwrapped = unwrapExpression(current);
  while (unwrapped.type === "BinaryExpression" && (unwrapped.operator === "+" || unwrapped.operator === "-")) {
    current = unwrapped.left;
    unwrapped = unwrapExpression(current);
  }
  return current;
}

function hasPositiveTimestampCall(node: Node, excluded: Node, source: Readonly<SourceCode>): boolean {
  if (node === excluded) return false;
  const unwrapped = unwrapExpression(node);
  if (isTimestampValue(unwrapped, source)) return true;
  if (unwrapped.type !== "BinaryExpression") return false;
  if (unwrapped.operator === "+") {
    return hasPositiveTimestampCall(unwrapped.left, excluded, source) ||
      hasPositiveTimestampCall(unwrapped.right, excluded, source);
  }
  return unwrapped.operator === "-" && hasPositiveTimestampCall(unwrapped.left, excluded, source);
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
    method === "parse" && call.arguments.length === 1 && call.arguments[0]?.type !== "SpreadElement" ||
    method === "UTC" && call.arguments.length >= 2 && call.arguments.every((argument) => argument.type !== "SpreadElement");
}

function multiplication(node: Node) {
  return node.type === "BinaryExpression" && node.operator === "*";
}

function timerDelay(call: ESTree.CallExpression, source: Readonly<SourceCode>): Node | undefined {
  if (call.optional) return undefined;
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") {
    const index = timerArgument(callee, source);
    return index === undefined ? undefined : positionalArgument(call.arguments, index);
  }
  if (callee.type !== "MemberExpression" || callee.optional) return undefined;
  const method = getPropertyName(callee);
  if (method === "timeout" && isAbortSignalConstructor(callee.object, source)) return positionalArgument(call.arguments, 0);
  if (method !== null && TIMER_NAMES.has(method) && isGlobalReceiver(unwrapExpression(callee.object), source)) {
    return positionalArgument(call.arguments, 1);
  }
  return undefined;
}

function positionalArgument(argumentsList: readonly Node[], index: number): Node | undefined {
  for (let i = 0; i < index; i += 1) {
    if (argumentsList[i]?.type === "SpreadElement") return undefined;
  }
  const argument = argumentsList[index];
  return argument?.type === "SpreadElement" ? undefined : argument;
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
  return true;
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
