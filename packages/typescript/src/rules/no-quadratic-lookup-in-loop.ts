/**
 * @fileoverview no-quadratic-lookup-in-loop — Hoist repeated Array lookups out of loops into a Set or Map.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { forEachAstChild, isWrittenOrDeleted, outerExpression, parentOf, unwrapChain } from "../utils/ast.js";
import { type NativeTypes, nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import {
  behindConstants,
  enclosingFunction,
  type StableConstInitializer,
  stableConstInitializer,
  stableValueBinding,
  writtenMember,
} from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import {
  type TsrsFile,
  type TsrsRequest,
  tsrsServices,
  type TsrsServices,
  type TsrsTupleType,
  type TsrsType,
} from "../utils/tsrs-services.js";
import { hasFewPossibleElements, isShortImportedList } from "./_fixed-list-size.js";
import { type QuadraticIncludesFix, quadraticIncludesFix } from "./_quadratic-includes-fix.js";
import { zodFactory } from "./_zod-schema.js";

const NAME = "no-quadratic-lookup-in-loop";
const SUMMARY = "Hoist repeated Array lookups out of loops into a Set or Map.";
const SMALL_LITERAL_LIMIT = 8;
const VALUE_LOOKUP_METHODS: ReadonlySet<string> = new Set(["includes", "indexOf", "lastIndexOf"]);
const PREDICATE_LOOKUP_METHODS: ReadonlySet<string> = new Set([
  "find", "findIndex", "findLast", "findLastIndex", "some", "filter",
]);
/** Lookups that only make sense in a list with repeats, which can be long even when its elements are a few literals. */
const REPEAT_METHODS: ReadonlySet<string> = new Set(["filter", "findLast", "findLastIndex", "lastIndexOf"]);
const LOOKUP_TEXT_RE = /\.(?:includes|indexOf|lastIndexOf|find|findIndex|findLast|findLastIndex|some|filter)\s*\(/;
const LOOP_TYPES: ReadonlySet<string> = new Set([
  "DoWhileStatement", "ForInStatement", "ForOfStatement", "ForStatement", "WhileStatement",
]);
const ITERATION_CALLBACK_METHODS: ReadonlySet<string> = new Set([
  "every", "filter", "find", "findIndex", "findLast", "findLastIndex", "flatMap", "forEach", "map", "reduce", "reduceRight", "some", "sort", "toSorted",
]);
const NON_EXPANDING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "filter", "map", "slice", "toSorted", "toReversed", "sort", "reverse", "with",
]);
const OBJECT_COLLECTION_METHODS: ReadonlySet<string> = new Set(["keys", "values", "entries"]);
const MUTATING_ARRAY_METHODS: ReadonlySet<string> = new Set([
  "copyWithin", "fill", "pop", "push", "reverse", "shift", "sort", "splice", "unshift",
]);
const GROWING_METHODS: ReadonlySet<string> = new Set(["add", "push", "set", "unshift"]);
const STATIC_ITERATION_CALLBACKS: ReadonlyMap<string, string> = new Map([
  ["Array", "from"],
  ["Map", "groupBy"],
  ["Object", "groupBy"],
]);

type LookupMethod =
  | "includes"
  | "indexOf"
  | "lastIndexOf"
  | "find"
  | "findIndex"
  | "findLast"
  | "findLastIndex"
  | "some"
  | "filter";

type MessageId =
  | "quadraticIncludes"
  | "quadraticIndexOf"
  | "quadraticFind"
  | "quadraticFindIndex"
  | "quadraticSome"
  | "quadraticFilter"
  | "quadraticInvariantLookup"
  | "quadraticCompositeLookup"
  | "quadraticCompositeIndex"
  | "quadraticChangingLookup";

interface IterationContext {
  readonly node: Node;
  readonly body: Node;
  readonly iterable: Node | null;
  readonly arrayLikeIterable?: boolean;
  readonly isLoopStatement: boolean;
  /** The value that a `reduce` callback carries from one element to the next. */
  readonly accumulator: Node | null;
}

interface LookupCallMatch {
  readonly receiver: Node;
  readonly method: LookupMethod;
  /** The value each condition of the predicate compares with a key of the element; null for a value lookup. */
  readonly predicateKeys: readonly Node[] | null;
}

interface LookupCandidate {
  readonly call: ESTree.CallExpression;
  readonly receiver: Node;
  readonly iterable: Node | null;
  readonly method: LookupMethod;
  readonly invariantKey: boolean;
  readonly compositeKey: boolean;
  readonly changing: boolean;
  readonly hoist: QuadraticIncludesFix | null;
}

interface CandidateVerdict {
  readonly reported: boolean;
  readonly fixable: boolean;
}

type ArrayChange = "none" | "appended" | "rearranged";

type RootBinding =
  | { readonly kind: "identifier"; readonly id: Identifier }
  | { readonly kind: "this" };

type ExitScanResult = "exited" | "continue" | "fallthrough";

interface ExitStepState {
  readonly inSwitch: boolean;
  readonly exited: boolean;
}

interface StatementScanMode {
  readonly inSwitch: boolean;
  readonly stopOnBreak: boolean;
}

interface CandidateTypes {
  readonly receiverTypes: readonly (TsrsType | undefined)[];
  readonly iterableTypes: readonly (TsrsType | undefined)[];
  readonly bindingTypes: readonly (TsrsType | undefined)[];
  readonly allTypes: readonly (TsrsType | undefined)[];
}

interface ConstituentKinds {
  readonly isArrayMap: ReadonlyMap<number, boolean>;
  readonly tupleKindMap: ReadonlyMap<number, "small" | "large">;
}

interface NumericRange {
  readonly min: number;
  readonly max: number;
}

function unwrapNonExpandingIterable(node: Node): Node {
  let current = unwrapChain(node);
  for (let steps = 0; steps < 4; steps += 1) {
    if (current.type !== "CallExpression" || current.optional) break;
    const callee = unwrapChain(current.callee);
    if (callee.type !== "MemberExpression" || callee.computed) break;
    const method = getPropertyName(callee);
    if (method === null || !NON_EXPANDING_ARRAY_METHODS.has(method)) break;
    current = unwrapChain(callee.object);
  }
  return current;
}

function isUnshadowedGlobal(node: Node, name: string, sourceCode: Readonly<SourceCode>): boolean {
  const value = unwrapChain(node);
  if (value.type !== "Identifier" || value.name !== name) return false;
  const variable = findVariable(sourceCode.getScope(value), name);
  return variable === null || variable.defs.length === 0;
}

function isInsideNode(child: Node, container: Node): boolean {
  return container.range[0] <= child.range[0] && child.range[1] <= container.range[1];
}

function isFunctionOrLoop(node: Node): boolean {
  return (
    node.type === "ArrowFunctionExpression" ||
    node.type === "FunctionExpression" ||
    node.type === "FunctionDeclaration" ||
    LOOP_TYPES.has(node.type)
  );
}

function rootBinding(node: Node): RootBinding | null {
  let current = unwrapChain(node);
  while (current.type === "MemberExpression") {
    if (current.computed) return null;
    current = unwrapChain(current.object);
  }
  if (current.type === "Identifier") return { kind: "identifier", id: current };
  if (current.type === "ThisExpression") return { kind: "this" };
  return null;
}

function isSmallStaticArray(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  return staticNodeArrayLength(node, sourceCode, 0) !== null;
}

function staticNodeArrayLength(node: Node, sourceCode: Readonly<SourceCode>, depth: number): number | null {
  if (depth > 3) return null;
  const sliced = staticSliceLength(node, sourceCode);
  if (sliced !== null) return sliced;
  const value = unwrapNonExpandingIterable(node);
  switch (value.type) {
    case "ArrayExpression":
      return staticArrayLength(value, sourceCode, depth);
    case "Identifier": {
      const local = stableConstInitializer(sourceCode, value) ?? hoistedModuleConst(sourceCode, value);
      return local !== null && !growsInIteration(local, sourceCode, depth)
        ? staticNodeArrayLength(local.value, sourceCode, depth + 1)
        : null;
    }
    case "MemberExpression":
      return staticEnumOptionsLength(value, sourceCode, depth);
    case "ConditionalExpression": {
      const branches = [value.consequent, value.alternate].map((branch) => staticNodeArrayLength(branch, sourceCode, depth + 1));
      return branches.includes(null) ? null : Math.max(...branches.map(Number));
    }
    case "NewExpression":
      return staticCollectionConstructorLength(value, sourceCode, depth);
    case "CallExpression":
      return staticObjectCallLength(value, sourceCode, depth);
    default:
      return null;
  }
}

// Length bound for `.slice(start, end)` (including behind non-expanding wrappers like `.filter`/`.map`) when both bounds are small non-negative integers.
function staticSliceLength(node: Node, sourceCode: Readonly<SourceCode>): number | null {
  let current = unwrapChain(node);
  for (let steps = 0; steps < 4; steps += 1) {
    if (current.type !== "CallExpression" || current.optional) break;
    const callee = unwrapChain(current.callee);
    if (callee.type !== "MemberExpression" || callee.computed) break;
    const method = getPropertyName(callee);
    if (method === "slice") {
      const span = smallSliceSpan(current.arguments, sourceCode);
      if (span !== null) return span;
    }
    if (method === null || !NON_EXPANDING_ARRAY_METHODS.has(method)) break;
    current = unwrapChain(callee.object);
  }
  return null;
}

function smallSliceSpan(args: readonly ESTree.Argument[], sourceCode: Readonly<SourceCode>): number | null {
  const [startArg, endArg] = args;
  if (startArg === undefined || endArg === undefined || startArg.type === "SpreadElement" || endArg.type === "SpreadElement") {
    return null;
  }
  const start = staticNumericRange(startArg, sourceCode, 0);
  const end = staticNumericRange(endArg, sourceCode, 0);
  if (start === null || end === null || start.min < 0 || end.min < 0) {
    return null;
  }
  const span = Math.max(0, end.max - start.min);
  return span <= SMALL_LITERAL_LIMIT ? span : null;
}

/** Whether a loop or a spread adds an unknown number of elements to a collection that starts as a literal. */
function growsInIteration(
  { variable, declaration }: StableConstInitializer,
  sourceCode: Readonly<SourceCode>,
  depth: number,
): boolean {
  return variable.references.some((reference) => {
    const outer = outerExpression(reference.identifier);
    const member = parentOf(outer);
    if (member?.type !== "MemberExpression" || member.object !== outer) return false;
    const method = getPropertyName(member);
    const callee = outerExpression(member);
    const call = parentOf(callee);
    if (method === null || !GROWING_METHODS.has(method) || call?.type !== "CallExpression" || call.callee !== callee) {
      return false;
    }
    return (
      call.arguments.some((arg) => arg.type === "SpreadElement" && staticNodeArrayLength(arg.argument, sourceCode, depth + 1) === null) ||
      isRepeated(call, declaration, sourceCode, depth)
    );
  });
}

function isRepeated(node: Node, declaration: Node, sourceCode: Readonly<SourceCode>, depth: number): boolean {
  for (
    let iteration = enclosingIteration(node, sourceCode);
    iteration !== null && !isInsideNode(declaration, iteration.node);
    iteration = enclosingIteration(iteration.node, sourceCode)
  ) {
    const fewPasses = iteration.iterable === null
      ? hasSmallBound(iteration.node, sourceCode)
      : (iteration.arrayLikeIterable === true && staticArrayLikeLength(iteration.iterable, sourceCode) !== null) ||
        staticNodeArrayLength(iteration.iterable, sourceCode, depth + 1) !== null;
    if (!fewPasses && !(iteration.isLoopStatement && isUnconditionalLoopExitAfter(node, iteration.node, sourceCode))) return true;
  }
  return false;
}

/** A `for` or `while` loop that counts up to a small positive integer literal or stable constant, such as `i < 3` or `i < TICKS`. */
function hasSmallBound(loop: Node, sourceCode: Readonly<SourceCode>): boolean {
  if (loop.type !== "ForStatement" && loop.type !== "WhileStatement" && loop.type !== "DoWhileStatement") return false;
  const { test } = loop;
  if (test?.type !== "BinaryExpression" || (test.operator !== "<" && test.operator !== "<=")) return false;
  const bound = staticNumericRange(test.right, sourceCode, 0);
  if (bound === null || bound.min <= 0 || bound.max > SMALL_LITERAL_LIMIT) return false;
  if (loop.type === "ForStatement" && test.left.type === "Identifier") {
    return isNonNegativeForInit(loop.init, test.left.name, sourceCode) && isPositiveIntegerStep(loop.update, test.left.name, sourceCode);
  }
  return true;
}

function isNonNegativeForInit(init: ESTree.ForStatement["init"], name: string, sourceCode: Readonly<SourceCode>): boolean {
  if (init?.type !== "VariableDeclaration") return false;
  const declarator = init.declarations.find((decl) => decl.id.type === "Identifier" && decl.id.name === name);
  if (declarator?.init == null) return false;
  const start = staticNumericRange(declarator.init, sourceCode, 0);
  return start !== null && start.min >= 0;
}

function isPositiveIntegerStep(update: ESTree.ForStatement["update"], name: string, sourceCode: Readonly<SourceCode>): boolean {
  if (update === null) return false;
  if (update.type === "UpdateExpression") {
    return update.operator === "++" && update.argument.type === "Identifier" && update.argument.name === name;
  }
  if (update.type === "AssignmentExpression" && update.operator === "+=" && update.left.type === "Identifier" && update.left.name === name) {
    const step = staticNumericRange(update.right, sourceCode, 0);
    return step !== null && step.min >= 1;
  }
  return false;
}

function staticNumericRange(node: Node, sourceCode: Readonly<SourceCode>, depth: number): NumericRange | null {
  if (depth > 3) return null;
  const value = unwrapChain(node);
  if (value.type === "Literal" && typeof value.value === "number") {
    return Number.isInteger(value.value) ? { min: value.value, max: value.value } : null;
  }
  if (value.type === "Identifier") {
    const local = stableConstInitializer(sourceCode, value) ?? hoistedModuleConst(sourceCode, value);
    return local === null ? null : staticNumericRange(local.value, sourceCode, depth + 1);
  }
  if (value.type === "ConditionalExpression") {
    const consequent = staticNumericRange(value.consequent, sourceCode, depth + 1);
    const alternate = staticNumericRange(value.alternate, sourceCode, depth + 1);
    if (consequent === null || alternate === null) return null;
    return { min: Math.min(consequent.min, alternate.min), max: Math.max(consequent.max, alternate.max) };
  }
  return null;
}

// Resolves a forward-referenced module-level `const` when read inside a deferred function (stepdown order).
function hoistedModuleConst(sourceCode: Readonly<SourceCode>, identifier: Identifier): StableConstInitializer | null {
  if (!isDeferredExecution(identifier, sourceCode)) return null;
  const variable = findVariable(sourceCode.getScope(identifier), identifier.name);
  if (variable === null || variable.defs.length !== 1 || !stableValueBinding(variable)) return null;
  const declaration = variable.defs[0]?.node;
  if (
    declaration?.type !== "VariableDeclarator" ||
    declaration.id.type !== "Identifier" ||
    declaration.init === null ||
    isInsideNode(identifier, declaration)
  ) {
    return null;
  }
  const declList = parentOf(declaration);
  if (declList?.type !== "VariableDeclaration" || declList.kind !== "const") return null;
  const container = parentOf(declList);
  const isModuleTopLevel =
    container?.type === "Program" ||
    (container?.type === "ExportNamedDeclaration" && parentOf(container)?.type === "Program");
  return isModuleTopLevel ? { variable, declaration, value: declaration.init } : null;
}

// Whether `node` runs inside a deferred function rather than synchronously during module evaluation (IIFE or top-level array callback).
function isDeferredExecution(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  for (let fn = enclosingFunction(node); fn !== null; fn = enclosingFunction(fn)) {
    if (fn.type === "FunctionDeclaration") return true;
    const outer = parentOf(outerExpression(fn));
    if ((outer?.type === "CallExpression" && unwrapChain(outer.callee) === fn) || callbackIteration(fn, sourceCode) !== null) {
      continue;
    }
    return true;
  }
  return false;
}

// Length of `<schema>.options` when `<schema>` resolves locally to a `z.enum(...)` call over a short static array.
function staticEnumOptionsLength(
  node: ESTree.MemberExpression,
  sourceCode: Readonly<SourceCode>,
  depth: number,
): number | null {
  if (node.optional || getPropertyName(node) !== "options") return null;
  let schema = unwrapChain(node.object);
  for (let steps = 0; steps < 3 && schema.type === "Identifier"; steps += 1) {
    const local = stableConstInitializer(sourceCode, schema) ?? hoistedModuleConst(sourceCode, schema);
    if (local === null) break;
    schema = unwrapChain(local.value);
  }
  if (schema.type !== "CallExpression" || schema.optional || zodFactory(schema.callee, sourceCode) !== "enum") {
    return null;
  }
  const [first] = schema.arguments;
  return first !== undefined && first.type !== "SpreadElement"
    ? staticNodeArrayLength(first, sourceCode, depth + 1)
    : null;
}

function staticCollectionConstructorLength(
  node: ESTree.NewExpression,
  sourceCode: Readonly<SourceCode>,
  depth: number,
): number | null {
  const [first, extra] = node.arguments;
  if (first === undefined || extra !== undefined || first.type === "SpreadElement") return null;
  const isSetOrMap =
    isUnshadowedGlobal(node.callee, "Set", sourceCode) ||
    isUnshadowedGlobal(node.callee, "Map", sourceCode);
  return isSetOrMap ? staticNodeArrayLength(first, sourceCode, depth + 1) : null;
}

function staticObjectCallLength(
  node: ESTree.CallExpression,
  sourceCode: Readonly<SourceCode>,
  depth: number,
): number | null {
  if (node.optional) return null;
  const [first, extra] = node.arguments;
  const callee = unwrapChain(node.callee);
  if (
    first === undefined ||
    first.type === "SpreadElement" ||
    callee.type !== "MemberExpression" ||
    callee.optional
  ) {
    return null;
  }
  const method = getPropertyName(callee);
  if (method === "from" && isUnshadowedGlobal(callee.object, "Array", sourceCode)) {
    return staticArrayLikeLength(first, sourceCode) ?? staticNodeArrayLength(first, sourceCode, depth + 1);
  }
  if (extra !== undefined || !isUnshadowedGlobal(callee.object, "Object", sourceCode)) {
    return null;
  }
  if (method === "freeze") return staticNodeArrayLength(first, sourceCode, depth + 1);
  if (method !== null && OBJECT_COLLECTION_METHODS.has(method)) {
    return staticObjectPropertyCount(first, sourceCode, depth + 1);
  }
  return null;
}

// Length of `{ length: N }` passed to `Array.from` when `N` is a small non-negative integer literal or stable constant.
function staticArrayLikeLength(node: Node, sourceCode: Readonly<SourceCode>): number | null {
  const value = unwrapChain(node);
  if (value.type !== "ObjectExpression") return null;
  let lengthValue: Node | null = null;
  for (const prop of value.properties) {
    if (prop.type === "SpreadElement") return null;
    const name = getPropertyName(prop);
    if (name === null || (name === "__proto__" && !prop.computed)) return null;
    if (name === "length") lengthValue = prop.kind === "init" ? prop.value : null;
  }
  if (lengthValue === null) return null;
  const bound = staticNumericRange(lengthValue, sourceCode, 0);
  return bound !== null && bound.min >= 0 && bound.max <= SMALL_LITERAL_LIMIT ? bound.max : null;
}

function staticObjectPropertyCount(node: Node, sourceCode: Readonly<SourceCode>, depth: number): number | null {
  if (depth > 3) return null;
  const value = unwrapChain(node);
  if (value.type === "ObjectExpression") {
    if (value.properties.length > SMALL_LITERAL_LIMIT) return null;
    for (const prop of value.properties) {
      if (prop.type === "SpreadElement") return null;
    }
    return value.properties.length;
  }
  if (value.type === "Identifier") {
    const local = stableConstInitializer(sourceCode, value);
    return local !== null && !growsInIteration(local, sourceCode, depth)
      ? staticObjectPropertyCount(local.value, sourceCode, depth + 1)
      : null;
  }
  if (value.type === "CallExpression" && !value.optional) {
    const [first, extra] = value.arguments;
    const callee = unwrapChain(value.callee);
    if (
      first !== undefined &&
      extra === undefined &&
      first.type !== "SpreadElement" &&
      callee.type === "MemberExpression" &&
      !callee.optional &&
      getPropertyName(callee) === "freeze" &&
      isUnshadowedGlobal(callee.object, "Object", sourceCode)
    ) {
      return staticObjectPropertyCount(first, sourceCode, depth + 1);
    }
  }
  return null;
}

function staticArrayLength(
  node: ESTree.ArrayExpression,
  sourceCode: Readonly<SourceCode>,
  depth: number,
): number | null {
  let total = 0;
  for (const element of node.elements) {
    if (element === null || element.type !== "SpreadElement") {
      total += 1;
    } else {
      const spreadLen = staticNodeArrayLength(element.argument, sourceCode, depth + 1);
      if (spreadLen === null) return null;
      total += spreadLen;
    }
    if (total > SMALL_LITERAL_LIMIT) return null;
  }
  return total;
}

function enclosingIteration(node: Node, sourceCode: Readonly<SourceCode>): IterationContext | null {
  for (let current = parentOf(node); current !== null; current = parentOf(current)) {
    if (LOOP_TYPES.has(current.type)) return loopIteration(node, current);
    if (current.type === "ArrowFunctionExpression" || current.type === "FunctionExpression") {
      return callbackIteration(current, sourceCode);
    }
    if (current.type === "FunctionDeclaration") return null;
  }
  return null;
}

function loopIteration(node: Node, loop: Node): IterationContext | null {
  const body = (loop as { body?: Node }).body;
  if (body === undefined || !isInsideNode(node, body)) return null;
  const iterable = loop.type === "ForOfStatement" ? loop.right : null;
  return { node: loop, body, iterable, isLoopStatement: true, accumulator: null };
}

function callbackIteration(fn: ESTree.ArrowFunctionExpression | ESTree.Function, sourceCode: Readonly<SourceCode>): IterationContext | null {
  const outer = parentOf(fn);
  if (outer?.type !== "CallExpression") return null;
  const callee = unwrapChain(outer.callee);
  if (callee.type !== "MemberExpression") return null;
  const method = getPropertyName(callee);
  if (outer.arguments[0] === fn) {
    if (method === null || !ITERATION_CALLBACK_METHODS.has(method)) return null;
    const accumulator = method === "reduce" || method === "reduceRight" ? (fn.params[0] ?? null) : null;
    return { node: fn, body: fn, iterable: callee.object, isLoopStatement: false, accumulator };
  }
  if (outer.arguments[1] === fn && method !== null) {
    const [firstArg] = outer.arguments;
    const iterable = firstArg !== undefined && firstArg.type !== "SpreadElement" ? firstArg : null;
    for (const [globalName, expectedMethod] of STATIC_ITERATION_CALLBACKS) {
      if (method === expectedMethod && isUnshadowedGlobal(callee.object, globalName, sourceCode)) {
        return {
          node: fn,
          body: fn,
          iterable,
          arrayLikeIterable: globalName === "Array",
          isLoopStatement: false,
          accumulator: null,
        };
      }
    }
  }
  return null;
}

function isUnconditionalLoopExitAfter(call: Node, loop: Node, sourceCode: Readonly<SourceCode>): boolean {
  const ancestors = collectLoopAncestors(call, loop);
  if (ancestors === null) return false;
  const highestSwitchIndex = findHighestSwitchIndex(ancestors);
  let exited = false;
  for (let i = 0; i < ancestors.length; i += 1) {
    const current = ancestors[i];
    const child = i === 0 ? call : ancestors[i - 1];
    if (current === undefined || child === undefined) break;
    const step = evaluateAncestorExit(current, child, { inSwitch: i < highestSwitchIndex, exited }, sourceCode);
    if (step === "continue") return false;
    exited = step === "exited";
  }
  return exited;
}

function collectLoopAncestors(call: Node, loop: Node): Node[] | null {
  const ancestors: Node[] = [];
  for (let current = parentOf(call); current !== null && current !== loop; current = parentOf(current)) {
    if (isFunctionOrLoop(current)) return null;
    ancestors.push(current);
  }
  return ancestors;
}

function findHighestSwitchIndex(ancestors: readonly Node[]): number {
  for (let i = ancestors.length - 1; i >= 0; i -= 1) {
    if (ancestors[i]?.type === "SwitchStatement") return i;
  }
  return -1;
}

function evaluateAncestorExit(
  current: Node,
  child: Node,
  state: ExitStepState,
  sourceCode: Readonly<SourceCode>,
): ExitScanResult {
  if (current.type === "TryStatement") {
    return evaluateTryExit(current, child, state, sourceCode);
  }
  if (state.exited) return "exited";
  switch (current.type) {
    case "ReturnStatement":
    case "ThrowStatement":
      return "exited";
    case "IfStatement":
      return evaluateIfTestExit(current, child, state.inSwitch, sourceCode);
    case "SwitchStatement":
      return child === current.discriminant && switchCasesMayContinue(current, sourceCode) ? "continue" : "fallthrough";
    case "SwitchCase":
      return evaluateSwitchCaseExit(current, child, sourceCode);
    case "BlockStatement":
      return scanTrailingStatements(current.body, child, { inSwitch: state.inSwitch, stopOnBreak: false }, sourceCode);
    default:
      return "fallthrough";
  }
}

function evaluateTryExit(
  stmt: ESTree.TryStatement,
  child: Node,
  state: ExitStepState,
  sourceCode: Readonly<SourceCode>,
): ExitScanResult {
  if (stmt.finalizer !== null) {
    if (alwaysExitsLoop(stmt.finalizer, state.inSwitch, sourceCode)) return "exited";
    if (!state.exited && mayContinueLoop(stmt.finalizer, sourceCode)) return "continue";
  }
  if (child === stmt.block && stmt.handler !== null) {
    if (mayContinueLoop(stmt.handler.body, sourceCode)) return "continue";
    if (state.exited && !alwaysExitsLoop(stmt.handler.body, state.inSwitch, sourceCode)) return "fallthrough";
  }
  return state.exited ? "exited" : "fallthrough";
}

function evaluateIfTestExit(
  stmt: ESTree.IfStatement,
  child: Node,
  inSwitch: boolean,
  sourceCode: Readonly<SourceCode>,
): ExitScanResult {
  if (child !== stmt.test) return "fallthrough";
  if (alwaysExitsLoop(stmt, inSwitch, sourceCode)) return "exited";
  const branchContinues =
    mayContinueLoop(stmt.consequent, sourceCode) ||
    (stmt.alternate !== null && mayContinueLoop(stmt.alternate, sourceCode));
  return branchContinues ? "continue" : "fallthrough";
}

function switchCasesMayContinue(stmt: ESTree.SwitchStatement, sourceCode: Readonly<SourceCode>): boolean {
  return stmt.cases.some((switchCase) =>
    switchCase.consequent.some((statement) => mayContinueLoop(statement, sourceCode)),
  );
}

function evaluateSwitchCaseExit(
  switchCase: ESTree.SwitchCase,
  child: Node,
  sourceCode: Readonly<SourceCode>,
): ExitScanResult {
  if (child === switchCase.test) return "continue";
  return scanTrailingStatements(switchCase.consequent, child, { inSwitch: true, stopOnBreak: true }, sourceCode);
}

function scanTrailingStatements(
  statements: readonly ESTree.Statement[],
  child: Node,
  mode: StatementScanMode,
  sourceCode: Readonly<SourceCode>,
): ExitScanResult {
  const idx = statements.indexOf(child as ESTree.Statement);
  if (idx === -1) return "fallthrough";
  for (let j = idx + 1; j < statements.length; j += 1) {
    const next = statements[j];
    if (next === undefined) continue;
    if (alwaysExitsLoop(next, mode.inSwitch, sourceCode)) return "exited";
    if (mayContinueLoop(next, sourceCode)) return "continue";
    if (mode.stopOnBreak && containsUnlabeledBreak(next, sourceCode)) break;
  }
  return "fallthrough";
}

function alwaysExitsLoop(stmt: Node, insideSwitch: boolean, sourceCode: Readonly<SourceCode>): boolean {
  switch (stmt.type) {
    case "ReturnStatement":
    case "ThrowStatement":
      return true;
    case "BreakStatement":
      return !insideSwitch && stmt.label === null;
    case "BlockStatement":
      return blockAlwaysExitsLoop(stmt.body, insideSwitch, sourceCode);
    case "IfStatement":
      return (
        alwaysExitsLoop(stmt.consequent, insideSwitch, sourceCode) &&
        stmt.alternate !== null &&
        alwaysExitsLoop(stmt.alternate, insideSwitch, sourceCode)
      );
    case "TryStatement":
      return tryAlwaysExitsLoop(stmt, insideSwitch, sourceCode);
    default:
      return false;
  }
}

function blockAlwaysExitsLoop(
  body: readonly ESTree.Statement[],
  insideSwitch: boolean,
  sourceCode: Readonly<SourceCode>,
): boolean {
  for (const child of body) {
    if (alwaysExitsLoop(child, insideSwitch, sourceCode)) return true;
    if (mayContinueLoop(child, sourceCode)) return false;
  }
  return false;
}

function tryAlwaysExitsLoop(
  stmt: ESTree.TryStatement,
  insideSwitch: boolean,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (stmt.finalizer !== null) {
    if (alwaysExitsLoop(stmt.finalizer, insideSwitch, sourceCode)) return true;
    if (mayContinueLoop(stmt.finalizer, sourceCode)) return false;
  }
  return (
    alwaysExitsLoop(stmt.block, insideSwitch, sourceCode) &&
    (stmt.handler === null || alwaysExitsLoop(stmt.handler.body, insideSwitch, sourceCode))
  );
}

function mayContinueLoop(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  if (node.type === "ContinueStatement") return true;
  if (isFunctionOrLoop(node)) return false;
  return forEachAstChild(node, sourceCode.visitorKeys, (child) => mayContinueLoop(child, sourceCode));
}

function containsUnlabeledBreak(node: Node, sourceCode: Readonly<SourceCode>): boolean {
  if (node.type === "BreakStatement") return node.label === null;
  if (isFunctionOrLoop(node) || node.type === "SwitchStatement") return false;
  return forEachAstChild(node, sourceCode.visitorKeys, (child) => containsUnlabeledBreak(child, sourceCode));
}

// Whether a direct early-exit length guard (`if (arr.length >= K) break`) caps a growing array to at most SMALL_LITERAL_LIMIT.
function hasSmallLengthCap(
  iteration: IterationContext,
  call: Node,
  receiver: Node,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (!iteration.isLoopStatement || iteration.body.type !== "BlockStatement") return false;
  const statements = iteration.body.body;
  const lookupIndex = statements.findIndex((stmt) => isInsideNode(call, stmt));
  if (lookupIndex === -1) return false;
  const receiverName = sourceCode.getText(receiver);
  for (let index = 0; index < statements.length; index += 1) {
    const stmt = statements[index];
    if (stmt === undefined || !isSmallLengthExitGuard(stmt, receiverName, sourceCode)) continue;
    if (
      index < lookupIndex ||
      (index > lookupIndex && !statements.slice(lookupIndex, index).some((step) => mayContinueLoop(step, sourceCode)))
    ) {
      return true;
    }
  }
  return false;
}

function isSmallLengthExitGuard(
  stmt: ESTree.Statement,
  receiverName: string,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (stmt.type !== "IfStatement" || stmt.alternate !== null || !alwaysExitsLoop(stmt.consequent, false, sourceCode)) {
    return false;
  }
  const test = unwrapChain(stmt.test);
  if (test.type !== "BinaryExpression") return false;
  if (isReceiverLength(test.left, receiverName, sourceCode)) {
    return isSmallUpperBound(test.right, test.operator, ">=", ">", sourceCode);
  }
  if (isReceiverLength(test.right, receiverName, sourceCode)) {
    return isSmallUpperBound(test.left, test.operator, "<=", "<", sourceCode);
  }
  return false;
}

function isReceiverLength(node: Node, receiverName: string, sourceCode: Readonly<SourceCode>): boolean {
  const member = unwrapChain(node);
  return (
    member.type === "MemberExpression" &&
    !member.optional &&
    getPropertyName(member) === "length" &&
    sourceCode.getText(unwrapChain(member.object)) === receiverName
  );
}

function isSmallUpperBound(
  node: Node,
  operator: string,
  inclusive: string,
  exclusive: string,
  sourceCode: Readonly<SourceCode>,
): boolean {
  if (operator !== inclusive && operator !== exclusive) return false;
  const bound = staticNumericRange(node, sourceCode, 0);
  if (bound === null || bound.min < 0) return false;
  const maxLength = operator === exclusive ? bound.max + 1 : bound.max;
  return maxLength <= SMALL_LITERAL_LIMIT;
}

function resolveLookupCall(node: ESTree.CallExpression, sourceCode: Readonly<SourceCode>): LookupCallMatch | null {
  if (node.optional || node.arguments.length === 0) return null;
  const callee = unwrapChain(node.callee);
  if (callee.type !== "MemberExpression" || callee.computed) return null;
  const method = getPropertyName(callee);
  if (method === null) return null;
  const isValueLookup = VALUE_LOOKUP_METHODS.has(method);
  const isPredicateLookup = !isValueLookup && PREDICATE_LOOKUP_METHODS.has(method);
  if (!isValueLookup && !isPredicateLookup) return null;
  const [firstArg] = node.arguments;
  if (firstArg === undefined || firstArg.type === "SpreadElement") return null;
  const predicateKeys = isPredicateLookup ? comparedKeys(firstArg, sourceCode) : null;
  if (isPredicateLookup && predicateKeys === null) return null;
  return {
    receiver: unwrapChain(callee.object),
    method: method as LookupMethod,
    predicateKeys,
  };
}

function comparedKeys(argument: Node, sourceCode: Readonly<SourceCode>): readonly Node[] | null {
  const fn = unwrapChain(argument);
  if (
    (fn.type !== "ArrowFunctionExpression" && fn.type !== "FunctionExpression") ||
    fn.async ||
    fn.generator ||
    fn.params.length !== 1 ||
    fn.params[0] === undefined
  ) {
    return null;
  }
  const paramNames = extractParamNames(fn.params[0]);
  if (paramNames === null) return null;
  let body: Node | null = fn.body;
  if (body?.type === "BlockStatement") {
    if (body.body.length !== 1 || body.body[0]?.type !== "ReturnStatement" || body.body[0].argument === null) {
      return null;
    }
    body = body.body[0].argument;
  }
  if (body === null) return null;
  const conditions = conjuncts(body);
  const keys = conditions.flatMap((condition) => comparedKey(condition, paramNames, sourceCode) ?? []);
  if (keys.length !== conditions.length) return null;
  // A literal beside another key usually selects one member of a union, and a group would lose that narrowing.
  return keys.length > 1 && keys.some((key) => unwrapChain(key).type === "Literal") ? null : keys;
}

function conjuncts(expr: Node): readonly Node[] {
  const value = unwrapChain(expr);
  return value.type === "LogicalExpression" && value.operator === "&&"
    ? [...conjuncts(value.left), ...conjuncts(value.right)]
    : [value];
}

function comparedKey(condition: Node, paramNames: ReadonlySet<string>, sourceCode: Readonly<SourceCode>): Node | null {
  const operands = equalityOperands(condition, sourceCode);
  if (operands === null) return null;
  const { left, right } = operands;
  if (isParamKeyAccess(left, paramNames) && !referencesAnyParam(right, paramNames, sourceCode)) return right;
  if (isParamKeyAccess(right, paramNames) && !referencesAnyParam(left, paramNames, sourceCode)) return left;
  return null;
}

function equalityOperands(
  expr: Node,
  sourceCode: Readonly<SourceCode>,
): { readonly left: Node; readonly right: Node } | null {
  if (expr.type === "BinaryExpression" && (expr.operator === "===" || expr.operator === "==")) {
    return { left: expr.left, right: expr.right };
  }
  if (expr.type === "CallExpression" && !expr.optional && expr.arguments.length === 2) {
    const callee = unwrapChain(expr.callee);
    const [first, second] = expr.arguments;
    if (
      callee.type === "MemberExpression" &&
      !callee.optional &&
      getPropertyName(callee) === "is" &&
      isUnshadowedGlobal(callee.object, "Object", sourceCode) &&
      first !== undefined &&
      first.type !== "SpreadElement" &&
      second !== undefined &&
      second.type !== "SpreadElement"
    ) {
      return { left: first, right: second };
    }
  }
  return null;
}

function extractParamNames(param: ESTree.ArrowFunctionExpression["params"][number]): ReadonlySet<string> | null {
  if (param.type === "Identifier") return new Set([param.name]);
  if (param.type === "ObjectPattern") {
    const names = new Set<string>();
    return extractObjectPatternNames(param, names) ? names : null;
  }
  return null;
}

function extractObjectPatternNames(pattern: ESTree.ObjectPattern, out: Set<string>): boolean {
  if (pattern.properties.length === 0) return false;
  for (const prop of pattern.properties) {
    if (prop.type === "RestElement") return false;
    switch (prop.value.type) {
      case "Identifier":
        out.add(prop.value.name);
        break;
      case "ObjectPattern":
        if (!extractObjectPatternNames(prop.value, out)) return false;
        break;
      case "ArrayPattern":
      case "AssignmentPattern":
        return false;
    }
  }
  return true;
}

function isParamKeyAccess(node: Node, paramNames: ReadonlySet<string>): boolean {
  let current = unwrapChain(node);
  // `(row.key ?? "fallback")` still derives one key per element, so the scan can be pre-grouped on it.
  if (current.type === "LogicalExpression" && current.operator === "??" && staticString(current.right) !== null) {
    current = unwrapChain(current.left);
  }
  if (current.type === "Identifier") return paramNames.has(current.name);
  while (current.type === "MemberExpression") {
    if (current.computed && staticString(current.property) === null) return false;
    current = unwrapChain(current.object);
  }
  return current.type === "Identifier" && paramNames.has(current.name);
}

function referencesAnyParam(node: Node, paramNames: ReadonlySet<string>, sourceCode: Readonly<SourceCode>): boolean {
  if (node.type === "Identifier") return paramNames.has(node.name);
  if (node.type === "MemberExpression" && !node.computed) {
    return referencesAnyParam(node.object, paramNames, sourceCode);
  }
  if (node.type === "Property" && !node.computed && !node.shorthand) {
    return referencesAnyParam(node.value, paramNames, sourceCode);
  }
  return forEachAstChild(node, sourceCode.visitorKeys, (child) =>
    referencesAnyParam(child, paramNames, sourceCode),
  );
}

function isStableOuterReceiver(
  receiver: Node,
  iterationNode: Node,
  accumulator: Node | null,
  sourceCode: Readonly<SourceCode>,
): boolean {
  const root = rootBinding(receiver);
  if (root === null) return false;
  if (root.kind === "this") return true;
  const binding = findVariable(sourceCode.getScope(root.id), root.id.name);
  const definition = binding?.defs[0];
  const isAccumulator = accumulator !== null && definition?.name === accumulator;
  return !(
    (definition !== undefined && !isAccumulator && isInsideNode(definition.node, iterationNode)) ||
    binding?.references.some((reference) => reference.isWrite() && isInsideNode(reference.identifier, iterationNode)) === true
  );
}

function isPureLoopInvariant(expr: Node, iterationNode: Node, sourceCode: Readonly<SourceCode>): boolean {
  const value = unwrapChain(expr);
  if (value.type === "Literal" || (value.type === "TemplateLiteral" && value.expressions.length === 0)) return true;
  const root = rootBinding(value);
  if (root === null) return false;
  if (root.kind === "this") return !hasWrittenThisMember(iterationNode, sourceCode);
  const binding = findVariable(sourceCode.getScope(root.id), root.id.name);
  if (binding === null) return false;
  const defNode = binding.defs[0]?.node;
  if (defNode !== undefined && isInsideNode(defNode, iterationNode)) return false;
  return !hasWrittenReferenceIn(binding, iterationNode);
}

function hasWrittenReferenceIn(variable: TsVariable, container: Node): boolean {
  return variable.references.some((reference) => {
    if (!isInsideNode(reference.identifier, container)) return false;
    if (reference.isWrite()) return true;
    const outer = outerExpression(reference.identifier);
    const parent = parentOf(outer);
    return parent?.type === "MemberExpression" && parent.object === outer && writtenMember(parent);
  });
}

/** How the code changes the array itself. A write to a field of one element is not a change of the array. */
function arrayChange(container: Node, receiver: Node, sourceCode: Readonly<SourceCode>): ArrayChange {
  const name = sourceCode.getText(receiver);
  let change: ArrayChange = "none";
  const visit = (node: Node): boolean => {
    if (node.type === "MemberExpression" && sourceCode.getText(unwrapChain(node.object)) === name) {
      const method = getPropertyName(node);
      if (method === "push") change = "appended";
      else if (isWrittenOrDeleted(node) || (method !== null && MUTATING_ARRAY_METHODS.has(method))) {
        change = "rearranged";
        return true;
      }
    }
    return forEachAstChild(node, sourceCode.visitorKeys, visit);
  };
  visit(container);
  return change;
}

function hasWrittenThisMember(container: Node, sourceCode: Readonly<SourceCode>): boolean {
  return forEachAstChild(container, sourceCode.visitorKeys, (child) => {
    if (
      child.type === "FunctionDeclaration" ||
      child.type === "FunctionExpression" ||
      child.type === "ArrowFunctionExpression"
    ) {
      return false;
    }
    if (child.type === "ThisExpression") {
      const outer = outerExpression(child);
      const parent = parentOf(outer);
      return parent?.type === "MemberExpression" && parent.object === outer && writtenMember(parent);
    }
    return hasWrittenThisMember(child, sourceCode);
  });
}

function classifyTypes(file: TsrsFile, candidates: readonly LookupCandidate[], sourceCode: SourceCode): CandidateVerdict[] {
  const { receiverTypes, iterableTypes, bindingTypes, allTypes } = fetchCandidateTypes(file, candidates);
  const unionMembers = expandUniqueUnions(file, allTypes);
  const nullishFlags = file.flags.Null | file.flags.Undefined;
  const primitiveFlags =
    file.flags.StringLike |
    file.flags.NumberLike |
    file.flags.BooleanLike |
    file.flags.BigIntLike |
    file.flags.ESSymbolLike |
    file.flags.VoidLike |
    nullishFlags |
    file.flags.Never |
    file.flags.Any |
    file.flags.Unknown;

  const constituentsOf = (type: TsrsType | undefined): readonly TsrsType[] => {
    if (type === undefined) return [];
    const members = type.isUnionType() ? (unionMembers.get(type.id) ?? []) : [type];
    return members.filter((member) => (member.flags & nullishFlags) === 0);
  };

  const { isArrayMap, tupleKindMap } = queryConstituentKinds(
    file,
    receiverTypes,
    iterableTypes,
    primitiveFlags,
    constituentsOf,
  );

  const native = nativeTypes(file);
  return candidates.map((candidate, index) => {
    const iterConstituents = constituentsOf(iterableTypes[index]);
    if (
      iterConstituents.length > 0 &&
      iterConstituents.every((member) => tupleKindMap.get(member.id) === "small")
    ) {
      return { reported: false, fixable: false };
    }
    const receiverType = receiverTypes[index];
    const recvConstituents = constituentsOf(receiverType);
    const isLinear = recvConstituents.length > 0 &&
      recvConstituents.every((member) => isArrayMap.get(member.id) === true || tupleKindMap.get(member.id) === "large");
    return {
      reported: isLinear && !isShortList(candidate, native, sourceCode),
      fixable:
        // An iterator or stream runs its callback later, after the array may have changed.
        iterConstituents.length > 0 &&
        iterConstituents.every((member) => isArrayMap.get(member.id) === true || tupleKindMap.has(member.id)) &&
        receiverType !== undefined && isArrayMap.get(receiverType.id) === true && bindingTypes[index]?.id === receiverType.id,
    };
  });
}

function isShortList({ receiver, iterable, method }: LookupCandidate, native: NativeTypes, sourceCode: SourceCode): boolean {
  return (
    isShortImportedList(receiver, SMALL_LITERAL_LIMIT, native) ||
    (iterable !== null && isShortImportedList(iterable, SMALL_LITERAL_LIMIT, native)) ||
    (!REPEAT_METHODS.has(method) && !isProjection(receiver, sourceCode) && hasFewPossibleElements(receiver, SMALL_LITERAL_LIMIT, native))
  );
}

// A column such as `rows.map((row) => row.status)` repeats its values as often as the list is long.
function isProjection(list: Node, sourceCode: SourceCode): boolean {
  const value = behindConstants(list, sourceCode);
  if (value.type !== "CallExpression") return false;
  const callee = unwrapChain(value.callee);
  const method = callee.type === "MemberExpression" ? getPropertyName(callee) : null;
  return method === "map" || method === "flatMap";
}

function fetchCandidateTypes(file: TsrsFile, candidates: readonly LookupCandidate[]): CandidateTypes {
  const allNodes: Node[] = candidates.map((candidate) => candidate.receiver);
  const iterableSlots: number[] = [];
  for (const candidate of candidates) {
    if (candidate.iterable !== null) {
      iterableSlots.push(allNodes.length);
      allNodes.push(candidate.iterable);
    } else {
      iterableSlots.push(-1);
    }
  }
  const bindingSlots = candidates.map(({ hoist }) => (hoist === null ? -1 : allNodes.push(hoist.binding) - 1));
  const allTypes = file.typesOf(allNodes);
  return {
    receiverTypes: allTypes.slice(0, candidates.length),
    iterableTypes: iterableSlots.map((slot) => (slot >= 0 ? allTypes[slot] : undefined)),
    bindingTypes: bindingSlots.map((slot) => (slot >= 0 ? allTypes[slot] : undefined)),
    allTypes,
  };
}

function expandUniqueUnions(
  file: TsrsFile,
  types: readonly (TsrsType | undefined)[],
): ReadonlyMap<number, readonly TsrsType[]> {
  const uniqueUnions = new Map<number, TsrsType>();
  for (const type of types) {
    if (type !== undefined && type.isUnionType() && !uniqueUnions.has(type.id)) {
      uniqueUnions.set(type.id, type);
    }
  }
  const unionList = [...uniqueUnions.values()];
  const unionResults = file.batch(unionList.map((type) => type.getTypes.gen()));
  return new Map(unionList.map((type, index) => [type.id, unionResults[index] ?? []]));
}

function queryConstituentKinds(
  file: TsrsFile,
  receiverTypes: readonly (TsrsType | undefined)[],
  iterableTypes: readonly (TsrsType | undefined)[],
  primitiveFlags: number,
  constituentsOf: (type: TsrsType | undefined) => readonly TsrsType[],
): ConstituentKinds {
  const arrayCheckTypes = new Map<number, TsrsType>();
  const tupleTargetTypes = new Map<number, TsrsType>();
  collectConstituents(receiverTypes, primitiveFlags, constituentsOf, tupleTargetTypes, arrayCheckTypes);
  collectConstituents(iterableTypes, primitiveFlags, constituentsOf, tupleTargetTypes, arrayCheckTypes);

  const arrayList = [...arrayCheckTypes.values()];
  const tupleList = [...tupleTargetTypes.values()];
  const requests: TsrsRequest<boolean | TsrsTupleType | undefined>[] = [
    ...arrayList.map((type) => file.checker.isArrayType.gen(type)),
    ...tupleList.map((type) => type.getTarget.gen()),
  ];
  const responses = file.batch(requests);

  const isArrayMap = new Map(arrayList.map((type, index) => [type.id, responses[index] === true]));
  const tupleKindMap = new Map<number, "small" | "large">();
  const variableFlag = file.sync.ElementFlags.Variable;
  for (const [index, type] of tupleList.entries()) {
    const target = responses[arrayList.length + index] as TsrsTupleType | undefined;
    if (target === undefined) continue;
    const isSmall =
      target.elementFlags.length <= SMALL_LITERAL_LIMIT &&
      target.elementFlags.every((flag) => (flag & variableFlag) === 0);
    tupleKindMap.set(type.id, isSmall ? "small" : "large");
  }
  return { isArrayMap, tupleKindMap };
}

function collectConstituents(
  types: readonly (TsrsType | undefined)[],
  primitiveFlags: number,
  constituentsOf: (type: TsrsType | undefined) => readonly TsrsType[],
  tupleTargetTypes: Map<number, TsrsType>,
  arrayCheckTypes: Map<number, TsrsType>,
): void {
  for (const type of types) {
    for (const member of constituentsOf(type)) {
      if ((member.flags & primitiveFlags) !== 0) continue;
      if (member.isTupleType()) {
        tupleTargetTypes.set(member.id, member);
      } else {
        arrayCheckTypes.set(member.id, member);
      }
    }
  }
}

function messageFor(candidate: LookupCandidate): MessageId {
  if (candidate.changing) return "quadraticChangingLookup";
  if (candidate.invariantKey) return "quadraticInvariantLookup";
  if (candidate.compositeKey) {
    return candidate.method === "findIndex" || candidate.method === "findLastIndex"
      ? "quadraticCompositeIndex"
      : "quadraticCompositeLookup";
  }
  switch (candidate.method) {
    case "includes":
      return "quadraticIncludes";
    case "indexOf":
    case "lastIndexOf":
      return "quadraticIndexOf";
    case "find":
    case "findLast":
      return "quadraticFind";
    case "findIndex":
    case "findLastIndex":
      return "quadraticFindIndex";
    case "some":
      return "quadraticSome";
    case "filter":
      return "quadraticFilter";
  }
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: {
      quadraticIncludes:
        "Linear `.includes()` lookup on array `{{name}}` inside an iteration is O(n*m). Hoist `new Set({{name}})` before the loop for O(1) membership checks.",
      quadraticIndexOf:
        "Linear `.{{method}}()` lookup on array `{{name}}` inside an iteration is O(n*m). Index `{{name}}` into a `Set` or `Map` before the loop for O(1) lookups.",
      quadraticFind:
        "Linear `.{{method}}()` key lookup on array `{{name}}` inside an iteration is O(n*m). Index `{{name}}` into a `Map` before the loop for O(1) lookups.",
      quadraticFindIndex:
        "Linear `.{{method}}()` key lookup on array `{{name}}` inside an iteration is O(n*m). Index `{{name}}` keys to indices in a `Map` before the loop for O(1) lookups.",
      quadraticSome:
        "Linear `.some()` key lookup on array `{{name}}` inside an iteration is O(n*m). Hoist a `Set` of keys from `{{name}}` before the loop for O(1) membership checks.",
      quadraticFilter:
        "Linear `.filter()` key lookup on array `{{name}}` inside an iteration is O(n*m). Pre-group `{{name}}` with `Map.groupBy()` before the loop for O(1) bucket lookups.",
      quadraticInvariantLookup:
        "Loop-invariant `.{{method}}()` lookup on array `{{name}}` repeats an O(m) scan on every iteration. Hoist the lookup result before the loop.",
      quadraticCompositeLookup:
        "Linear `.{{method}}()` lookup on array `{{name}}` inside an iteration is O(n*m). Group `{{name}}` by a key that changes with the loop, using `Map.groupBy()` before it, then check the other keys within that group.",
      quadraticCompositeIndex:
        "Linear `.{{method}}()` lookup on array `{{name}}` inside an iteration is O(n*m). Before the loop, group `{{name}}.entries()` by a key that changes with it, using `Map.groupBy()`, then check the other keys within that group and read the stored index.",
      quadraticChangingLookup:
        "Linear `.{{method}}()` lookup on array `{{name}}` inside an iteration is O(n*m). The iteration also changes `{{name}}`, so an index built before it would go stale. Keep a `Set` or `Map` of the keys beside `{{name}}` and update both together.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let tsrs: TsrsServices | null = null;
    let candidates: LookupCandidate[] = [];

    function checkCall(node: ESTree.CallExpression): void {
      const lookup = resolveLookupCall(node, sourceCode);
      if (lookup === null) return;
      const iteration = enclosingIteration(node, sourceCode);
      if (
        iteration === null ||
        (iteration.isLoopStatement && isUnconditionalLoopExitAfter(node, iteration.node, sourceCode))
      ) {
        return;
      }
      const outerIterable = iteration.iterable !== null ? unwrapNonExpandingIterable(iteration.iterable) : null;
      const smallOuter = iteration.iterable === null
        ? hasSmallBound(iteration.node, sourceCode)
        : (iteration.arrayLikeIterable === true && staticArrayLikeLength(iteration.iterable, sourceCode) !== null) ||
          isSmallStaticArray(iteration.iterable, sourceCode);
      if (isSmallStaticArray(lookup.receiver, sourceCode) || smallOuter) {
        return;
      }
      const change = arrayChange(iteration.body, lookup.receiver, sourceCode);
      // Neither an index built earlier nor one kept beside the array fits elements that move or leave.
      if (change === "rearranged") return;
      const changing = change === "appended";
      if (
        (changing && hasSmallLengthCap(iteration, node, lookup.receiver, sourceCode)) ||
        !isStableOuterReceiver(lookup.receiver, iteration.node, changing ? iteration.accumulator : null, sourceCode)
      ) {
        return;
      }
      const invariantKey = (lookup.predicateKeys ?? node.arguments).every(
        (key) => key.type !== "SpreadElement" && isPureLoopInvariant(key, iteration.node, sourceCode),
      );
      const compositeKey = (lookup.predicateKeys?.length ?? 0) > 1;
      // A lookup that never varies may search for elements that the loop changes.
      if (invariantKey && (compositeKey || changing)) return;

      candidates.push({
        call: node,
        receiver: lookup.receiver,
        iterable: outerIterable,
        method: lookup.method,
        invariantKey,
        compositeKey,
        changing,
        hoist: iteration.isLoopStatement || invariantKey ? null : quadraticIncludesFix(sourceCode, node, iteration.node),
      });
    }

    return {
      before(): boolean {
        candidates = [];
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isGeneratedFile(file, sourceCode.text) || !LOOKUP_TEXT_RE.test(sourceCode.text)) {
          return false;
        }
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      CallExpression: checkCall,
      "Program:exit"() {
        const list = candidates;
        candidates = [];
        if (tsrs === null || list.length === 0) return;
        const results = tsrs.run((file) => classifyTypes(file, list, sourceCode));
        if (results === null) return;
        const hoisted = new Set<string>();
        for (const [index, candidate] of list.entries()) {
          const verdict = results[index];
          if (verdict?.reported !== true) continue;
          // One Set per name and pass: a second fix in the same block would declare it twice.
          const hoist = verdict.fixable && !hoisted.has(candidate.hoist?.setName ?? "") ? candidate.hoist : null;
          if (hoist !== null) hoisted.add(hoist.setName);
          context.report({
            node: candidate.call,
            messageId: messageFor(candidate),
            data: {
              method: candidate.method,
              name: sourceCode.getText(candidate.receiver),
            },
            ...(hoist !== null && { fix: hoist.fix }),
          });
        }
      },
    };
  },
});
