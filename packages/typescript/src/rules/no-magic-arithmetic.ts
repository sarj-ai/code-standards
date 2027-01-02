/** @fileoverview no-magic-arithmetic — Name nontrivial numeric factors and timing limits. */

import { defineRule, type ESTree, type Node, type SourceCode, type TsDefinition } from "../types.js";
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
const MILLISECONDS_PER_MINUTE = 60_000;
const MILLISECONDS_PER_DAY = 86_400_000;
const MS_UNIT_FACTORS: ReadonlySet<unknown> = new Set([MILLISECONDS_PER_MINUTE, 3_600_000, MILLISECONDS_PER_DAY]);
const SECOND_UNIT_FACTORS: ReadonlySet<unknown> = new Set([60, 3600, 86_400]);
const UNIT_FACTORS: ReadonlySet<unknown> = new Set([24, 60, 1000, 3600, MILLISECONDS_PER_MINUTE, 86_400, 3_600_000, MILLISECONDS_PER_DAY]);
const TIMEOUT_ONLY: ReadonlySet<string> = new Set(["setTimeout"]);
const MATH_TIMING_METHODS: ReadonlySet<string> = new Set(["min", "max", "floor", "ceil", "round"]);
const MATH_ROUNDING_METHODS: ReadonlySet<string> = new Set(["floor", "ceil", "round"]);
const MATH_INTEGER_METHODS: ReadonlySet<string> = new Set(["floor", "ceil", "round", "trunc"]);
const MATH_SCALAR_METHODS: ReadonlySet<string> = new Set(["floor", "ceil", "round", "trunc", "abs"]);
const MATH_CLAMP_METHODS: ReadonlySet<string> = new Set(["min", "max"]);
const MATH_ABS_METHODS: ReadonlySet<string> = new Set(["abs"]);
const RELATIONAL_OPERATORS: ReadonlySet<ESTree.BinaryExpression["operator"]> = new Set(["<", "<=", ">", ">="]);
const UNIT_SUFFIX = /_(?:S|SEC|MIN|H|HR)$/u;
// Single uppercase words like `SECONDS` name a unit, not an amount.
const ALL_CAPS_WORD = /^[A-Z]+$/u;
const FULL_UNIT_WORD = /^(?:hours?|minutes?|seconds|days?|weeks?|hrs|mins|secs)$/u;
const TIME_MODIFIER = /^(?:ago|later|earlier)$/u;
const DURATION_PREFIX =
  /^(?:age|ago|backoff|break|buffer|cache|cadence|call|check|close|cooldown|cutoff|debounce|delay|drain|drift|duration|elapsed|end|expire|expiry|flush|from|grace|heartbeat|hold|idle|interval|keepalive|lag|lead|lease|lock|lockout|lookback|mute|notice|offset|open|pause|poll|prep|quiet|ramp|refresh|reminder|reply|response|retention|retry|ring|seen|session|settle|shift|since|skew|sla|sleep|slot|snooze|soak|span|stale|start|step|sync|tail|talk|thaw|throttle|timeout|to|travel|ttl|turnaround|visit|wait|warmup|warning|window|work)$/u;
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
    !product.every((factor) => factor.type === "Literal" && typeof factor.value === "number")
  ) {
    return false;
  }
  const dividend = unwrapExpression(parent.left);
  return (
    (hasMsUnitConversion(product) && (isTimestampValue(dividend, source) || isTimestampSubtraction(dividend, source))) ||
    (hasSecondsUnitConversion(product) && (isSecondsTimestampValue(dividend, source) || isElapsedSecondsValue(dividend, source)))
  );
}

function elapsedComparison(
  whole: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "BinaryExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if (!RELATIONAL_OPERATORS.has(parent.operator)) return false;
  const other = parent.left === whole ? parent.right : parent.left;
  return (isElapsedThreshold(product) && isTimestampSubtraction(other, source)) ||
    (isSecondsThreshold(product) && isElapsedSecondsValue(other, source));
}

function timestampStep(
  whole: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "AssignmentExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if ((parent.operator !== "+=" && parent.operator !== "-=") || parent.right !== whole) return false;
  return (hasMsOffsetAmount(product) && isInitializedFrom(parent.left, isTimestampValue, source)) ||
    (isSecondsThreshold(product) && isInitializedFrom(parent.left, isSecondsTimestampValue, source));
}

function timestampOffset(
  value: Node,
  whole: Node,
  product: readonly Node[],
  parent: Extract<Node, { type: "BinaryExpression" }>,
  source: Readonly<SourceCode>,
): boolean {
  if ((parent.operator !== "+" && parent.operator !== "-") || (parent.operator === "-" && parent.left === value)) return false;
  const msOffset = hasMsOffsetAmount(product) || isNestedMultiplication(whole);
  const secOffset = isSecondsThreshold(product);
  const { root, subtractedAfter } = additiveChain(parent, value);
  if (
    (msOffset && hasPositiveTimestamp(root, value, isTimestampValue, source)) ||
    (secOffset && hasPositiveTimestamp(root, value, isSecondsTimestampValue, source))
  ) {
    return true;
  }
  if (subtractedAfter) return false;
  return (msOffset && reachesDateConstructor(root, source)) || comparedAgainstTimestamp(root, product, source);
}

function isNestedMultiplication(whole: Node): boolean {
  const unwrapped = unwrapExpression(whole);
  return unwrapped.type === "BinaryExpression" &&
    (multiplication(unwrapExpression(unwrapped.left)) || multiplication(unwrapExpression(unwrapped.right)));
}

function additiveChain(
  parent: Extract<Node, { type: "BinaryExpression" }>,
  value: Node,
): { readonly root: Node; readonly subtractedAfter: boolean } {
  let root = outerExpression(parent);
  let subtractedAfter = false;
  for (
    let enclosing = parentOf(root);
    enclosing?.type === "BinaryExpression" && (enclosing.operator === "+" || enclosing.operator === "-");
    enclosing = parentOf(root)
  ) {
    if (enclosing.operator === "-" && enclosing.left === root && leftmostAdditiveTerm(root) === value) {
      subtractedAfter = true;
    }
    root = outerExpression(enclosing);
  }
  return { root, subtractedAfter };
}

function comparedAgainstTimestamp(
  chainRoot: Node,
  product: readonly Node[],
  source: Readonly<SourceCode>,
): boolean {
  const enclosing = parentOf(chainRoot);
  if (enclosing?.type !== "BinaryExpression" || !RELATIONAL_OPERATORS.has(enclosing.operator)) return false;
  const other = enclosing.left === chainRoot ? enclosing.right : enclosing.left;
  return (isSecondsThreshold(product) && isSecondsTimestampValue(other, source)) ||
    (isElapsedThreshold(product) && isTimestampValue(other, source));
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
  return hasMsOffsetAmount(product) ||
    (product.every((factor) => factor.type === "Literal" && typeof factor.value === "number") &&
      product.some((factor) => factor.type === "Literal" && factor.value === 1000));
}

function isSecondsThreshold(product: readonly Node[]): boolean {
  const [only, extra] = product;
  if (only !== undefined && extra === undefined) {
    return only.type === "Literal" && typeof only.value === "number" && only.value > 2;
  }
  return hasSecondsUnitConversion(product);
}

function isInitializedFrom(
  node: Node,
  matches: (candidate: Node, source: Readonly<SourceCode>) => boolean,
  source: Readonly<SourceCode>,
): boolean {
  const target = unwrapExpression(node);
  if (target.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(target), target.name);
  const definition = binding?.defs[0]?.node;
  if (binding?.defs.length !== 1 || definition?.type !== "VariableDeclarator") return false;
  return definition.id.type === "Identifier" && definition.init !== null && matches(definition.init, source);
}

function isTimestampSubtraction(input: Node, source: Readonly<SourceCode>, depth = 0): boolean {
  const node = unwrapMathCalls(input, MATH_ABS_METHODS, source);
  if (node.type === "BinaryExpression" && node.operator === "-") {
    return isTimestampValue(node.left, source, depth) || isTimestampValue(node.right, source, depth);
  }
  if (depth >= MAX_CONST_TRACE_DEPTH || node.type !== "Identifier") return false;
  const init = constInitializer(node, source);
  return init !== null && isTimestampSubtraction(init, source, depth + 1);
}

function isElapsedSecondsValue(input: Node, source: Readonly<SourceCode>, depth = 0): boolean {
  const node = unwrapMathCalls(input, MATH_SCALAR_METHODS, source);
  if (node.type === "BinaryExpression") {
    if (node.operator === "/" && isLiteralThousand(node.right)) {
      return isTimestampSubtraction(node.left, source, depth);
    }
    if (node.operator === "-") {
      return isSecondsTimestampValue(node.left, source, depth) || isSecondsTimestampValue(node.right, source, depth);
    }
  }
  if (depth >= MAX_CONST_TRACE_DEPTH || node.type !== "Identifier") return false;
  const init = constInitializer(node, source);
  return init !== null && isElapsedSecondsValue(init, source, depth + 1);
}

function isSecondsTimestampValue(input: Node, source: Readonly<SourceCode>, depth = 0): boolean {
  const node = unwrapMathCalls(input, MATH_INTEGER_METHODS, source);
  if (node.type === "BinaryExpression" && node.operator === "/" && isLiteralThousand(node.right)) {
    return isTimestampValue(node.left, source, depth);
  }
  if (depth >= MAX_CONST_TRACE_DEPTH || node.type !== "Identifier") return false;
  const init = constInitializer(node, source);
  return init !== null && isSecondsTimestampValue(init, source, depth + 1);
}

function isLiteralThousand(input: Node): boolean {
  const node = unwrapExpression(input);
  return node.type === "Literal" && node.value === 1000;
}

function unwrapMathCalls(input: Node, methods: ReadonlySet<string>, source: Readonly<SourceCode>): Node {
  let node = unwrapExpression(input);
  while (node.type === "CallExpression" && isMathMethodCall(node, methods, source)) {
    const [only, extra] = node.arguments;
    if (only === undefined || extra !== undefined || only.type === "SpreadElement") break;
    node = unwrapExpression(only);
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

// Resolves a prior immutable same-function, enclosing-function, or module const initializer for a local identifier.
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
    !isSameOrEnclosingLocalFunction(identifier, definition) ||
    definition.range[0] >= identifier.range[0] ||
    binding.references.some((reference) => reference.isWrite() && reference.init !== true)
  ) {
    return null;
  }
  return definition.init;
}

function isSameOrEnclosingLocalFunction(identifier: Node, definition: Node): boolean {
  const defFn = enclosingFunction(definition);
  const idFn = enclosingFunction(identifier);
  if (defFn === idFn) return true;
  let current = idFn;
  while (current !== null) {
    if (current === defFn) return true;
    current = enclosingFunction(current);
  }
  return false;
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

function hasMsOffsetAmount(product: readonly Node[]): boolean {
  return hasMsUnitConversion(product) ||
    product.some((factor) => factor.type === "Literal" && isMsMinuteMultiple(factor.value));
}

function isMsMinuteMultiple(value: unknown): boolean {
  return typeof value === "number" && value >= MILLISECONDS_PER_MINUTE && value % MILLISECONDS_PER_MINUTE === 0;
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

function hasSecondsUnitConversion(product: readonly Node[]): boolean {
  return product.some((factor) => factor.type === "Literal" && SECOND_UNIT_FACTORS.has(factor.value));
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

function hasPositiveTimestamp(
  node: Node,
  excluded: Node,
  matches: (candidate: Node, source: Readonly<SourceCode>) => boolean,
  source: Readonly<SourceCode>,
): boolean {
  if (node === excluded) return false;
  const unwrapped = unwrapExpression(node);
  if (matches(unwrapped, source)) return true;
  if (unwrapped.type !== "BinaryExpression") return false;
  if (unwrapped.operator === "+") {
    return hasPositiveTimestamp(unwrapped.left, excluded, matches, source) ||
      hasPositiveTimestamp(unwrapped.right, excluded, matches, source);
  }
  return unwrapped.operator === "-" && hasPositiveTimestamp(unwrapped.left, excluded, matches, source);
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

type WrapperFunction = ESTree.ArrowFunctionExpression | ESTree.Function;

function timerArgument(callee: Extract<Node, { type: "Identifier" }>, source: Readonly<SourceCode>): 0 | 1 | undefined {
  if (TIMER_NAMES.has(callee.name) && !hasLocalValueBinding(source, callee)) return 1;
  const binding = findVariable(source.getScope(callee), callee.name);
  const def = binding?.defs[0];
  if (binding?.defs.length !== 1 || def === undefined) return undefined;
  const imported = importedTimerArgument(def.node, TIMER_NAMES);
  if (imported !== undefined) return imported;
  if (binding.references.some((reference) => reference.isWrite() && reference.init !== true)) return undefined;
  const fn = sleepWrapperFunction(def);
  return fn !== null && isSleepWrapper(fn, source) ? 0 : undefined;
}

function sleepWrapperFunction(def: Readonly<Pick<TsDefinition, "type" | "node">>): WrapperFunction | null {
  if (def.type === "FunctionName" && def.node.type === "FunctionDeclaration") return def.node;
  const definition = def.node;
  if (definition.type !== "VariableDeclarator" || definition.id.type !== "Identifier" || definition.init === null) {
    return null;
  }
  const declaration = parentOf(definition);
  if (declaration?.type !== "VariableDeclaration" || declaration.kind !== "const") return null;
  const init = unwrapExpression(definition.init);
  return init.type === "ArrowFunctionExpression" || init.type === "FunctionExpression" ? init : null;
}

function isSleepWrapper(fn: WrapperFunction, source: Readonly<SourceCode>): boolean {
  const [param, extraParam] = fn.params;
  if (param === undefined || extraParam !== undefined || param.type !== "Identifier" || param.optional) return false;
  const promiseExpr = singlePromiseExpression(fn);
  if (promiseExpr === null) return false;
  const promise = unwrapExpression(promiseExpr);
  if (promise.type !== "NewExpression" || !isPromiseConstructor(promise.callee, source)) return false;
  const [executorArg, extraArg] = promise.arguments;
  if (executorArg === undefined || extraArg !== undefined || executorArg.type === "SpreadElement") return false;
  const executor = unwrapExpression(executorArg);
  if (executor.type !== "ArrowFunctionExpression" && executor.type !== "FunctionExpression") return false;
  const callExpr = singleExecutorExpression(executor);
  if (callExpr === null) return false;
  let call = unwrapExpression(callExpr);
  if (call.type === "UnaryExpression" && call.operator === "void") call = unwrapExpression(call.argument);
  if (call.type !== "CallExpression") return false;
  const delayArg = setTimeoutDelay(call, source);
  if (delayArg === undefined) return false;
  const target = unwrapExpression(delayArg);
  if (target.type !== "Identifier" || target.name !== param.name) return false;
  const declared = findVariable(source.getScope(param), param.name);
  return declared !== null && declared === findVariable(source.getScope(target), target.name);
}

function singlePromiseExpression(fn: WrapperFunction): Node | null {
  if (fn.body === null) return null;
  if (fn.body.type !== "BlockStatement") {
    const body = unwrapExpression(fn.body);
    return fn.async && body.type === "AwaitExpression" ? body.argument : body;
  }
  const [statement, extra] = fn.body.body;
  if (statement === undefined || extra !== undefined) return null;
  if (statement.type === "ReturnStatement" && statement.argument !== null) {
    const argument = unwrapExpression(statement.argument);
    return fn.async && argument.type === "AwaitExpression" ? argument.argument : argument;
  }
  if (fn.async && statement.type === "ExpressionStatement") {
    const expression = unwrapExpression(statement.expression);
    if (expression.type === "AwaitExpression") return expression.argument;
  }
  return null;
}

function singleExecutorExpression(executor: WrapperFunction): Node | null {
  if (executor.body === null) return null;
  if (executor.body.type !== "BlockStatement") return executor.body;
  const [statement, extra] = executor.body.body;
  if (statement === undefined || extra !== undefined) return null;
  if (statement.type === "ExpressionStatement") return statement.expression;
  return statement.type === "ReturnStatement" ? statement.argument : null;
}

function isPromiseConstructor(input: Node, source: Readonly<SourceCode>): boolean {
  const owner = unwrapExpression(input);
  if (owner.type === "Identifier") return owner.name === "Promise" && !hasLocalValueBinding(source, owner);
  return owner.type === "MemberExpression" && !owner.optional && getPropertyName(owner) === "Promise" &&
    isGlobalReceiver(unwrapExpression(owner.object), source);
}

function setTimeoutDelay(call: ESTree.CallExpression, source: Readonly<SourceCode>): Node | undefined {
  if (call.optional) return undefined;
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") {
    if (callee.name === "setTimeout" && !hasLocalValueBinding(source, callee)) {
      return positionalArgument(call.arguments, 1);
    }
    const binding = findVariable(source.getScope(callee), callee.name);
    const definition = binding?.defs[0]?.node;
    if (binding?.defs.length !== 1 || definition === undefined) return undefined;
    return importedTimerArgument(definition, TIMEOUT_ONLY) === 1 ? positionalArgument(call.arguments, 1) : undefined;
  }
  if (callee.type !== "MemberExpression" || callee.optional) return undefined;
  return getPropertyName(callee) === "setTimeout" && isGlobalReceiver(unwrapExpression(callee.object), source)
    ? positionalArgument(call.arguments, 1)
    : undefined;
}

function importedTimerArgument(definition: Node, allowed: ReadonlySet<string>): 0 | 1 | undefined {
  if (definition.type !== "ImportSpecifier" || definition.importKind === "type") return undefined;
  const declaration = parentOf(definition);
  if (
    declaration?.type !== "ImportDeclaration" ||
    declaration.importKind === "type" ||
    !allowed.has(importSpecifierName(definition))
  ) {
    return undefined;
  }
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
