/**
 * @fileoverview stepdown — a private helper with one direct same-scope caller belongs below that caller.
 *
 * Port of the 18.x `stepdown` rule. The rule is untyped, so the port
 * covers all of it.
 */

import type { Fix, Fixer } from "@oxlint/plugins";

import { defineRule, type Context, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { tsVariable } from "../types.js";
import { forEachAstChild, isFunction, parentOf, type VisitorKeys } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, isUnshadowedGlobal } from "../utils/static-string.js";
import { isImportedCall } from "./_import-binding.js";

const REACT_DEFERRED_WRAPPERS: ReadonlySet<string> = new Set(["memo", "forwardRef", "useCallback"]);
const REACT_MODULES: ReadonlySet<string> = new Set(["react"]);
const PURE_UNARY_OPERATORS: ReadonlySet<string> = new Set(["-", "+", "!", "~", "void"]);
const PURE_BINARY_OPERATORS: ReadonlySet<string> = new Set([
  "+", "-", "*", "/", "%", "**",
  "|", "^", "&", "<<", ">>", ">>>",
  "==", "!=", "===", "!==", "<", "<=", ">", ">=",
]);

type FunctionNode = ESTree.ArrowFunctionExpression | ESTree.Function;
type ReportFix = (fixer: Fixer) => Fix;
type ClassNode = ESTree.Class;
type MethodNode = ESTree.MethodDefinition;
type DeclarationScope = ESTree.Program | ESTree.FunctionBody;
type ScopeStatement = DeclarationScope["body"][number];
type CallGraph = ReadonlyMap<string, ReadonlySet<string>>;
type PureKind = "string" | "primitive" | "array" | "object" | "set" | "other";
type PureBindings = ReadonlyMap<TsVariable, PureKind>;

interface Definition {
  readonly key: string;
  readonly name: string;
  readonly node: Node;
  readonly functionNode?: FunctionNode;
  readonly methodFunctions?: readonly FunctionNode[];
  readonly bindingNode?: ESTree.Function | ESTree.VariableDeclarator | ESTree.Class;
  readonly callerOnly?: boolean;
  readonly nonHoistedDeferred?: boolean;
}

/** A helper and its only caller in the same scope. */
interface SoleCall {
  readonly helper: Definition;
  readonly caller: Definition;
}

/** A statement with the comments above it and the comments that end its last line. */
interface StatementBlock {
  readonly statement: ScopeStatement;
  readonly range: readonly [number, number];
  /** The whitespace above it. */
  readonly gap: string;
  readonly movable: boolean;
}

interface ScopeFix {
  readonly moved: ReadonlySet<Definition>;
  readonly fix: ReportFix;
}

// Comments whose meaning depends on the statements around them, or that switch this rule off.
const POSITIONAL_COMMENT_RE =
  /(?:es|ox)lint-(?:enable|disable(?!-(?:next-)?line\s+[@\w]))|\bstepdown\b|^\s*#?(?:end)?region\b|\bignore[- ](?:start|stop|end)\b|^\s*@ts-(?:no)?check\b|^\/\s*</u;
const CONTINUES_PREVIOUS_LINE_RE = /^[([{`+\-/*<]/u;

/** Per-file state the visitors and helpers share. */
interface FileState {
  context: Context;
  sourceCode: SourceCode;
  /** Receiver alias chains by starting node; cleared for every file. */
  readonly aliasChains: Map<Node, AliasChain>;
}

/**
 * The immutable alias bindings `receiverOrigin` passes through from one node,
 * and where the walk ends when none of them is a known receiver.
 */
interface AliasChain {
  readonly variables: readonly TsVariable[];
  readonly end: Node | null;
}

// The original also erases instantiation expressions, unlike the shared helper.
function isErasedExpression(node: Node) {
  return node.type === "TSAsExpression" || node.type === "TSTypeAssertion" ||
    node.type === "TSSatisfiesExpression" || node.type === "TSNonNullExpression" ||
    node.type === "TSInstantiationExpression";
}

function unwrapExpression(node: Node): Node {
  let current = node;
  while (isErasedExpression(current)) current = current.expression;
  return current;
}

function wrappedExpression(node: Node): Node {
  let current = node;
  let parent = parentOf(current);
  while (parent !== null && isErasedExpression(parent) && parent.expression === current) {
    current = parent;
    parent = parentOf(current);
  }
  return current;
}

/** Nearest function ancestor, as `getAncestors(node).reverse().find(isFunction)`. */
function enclosingFunction(node: Node): FunctionNode | undefined {
  let current = parentOf(node);
  while (current !== null) {
    if (isFunction(current)) return current;
    current = parentOf(current);
  }
  return undefined;
}

// Scope variables do not change while a file is linted; `before()` clears this for each file.
const STABLE_VARIABLES = new Map<TsVariable, boolean>();

function stableVariable(variable: TsVariable): boolean {
  let stable = STABLE_VARIABLES.get(variable);
  if (stable === undefined) {
    stable = !variable.references.some((reference) => reference.isWrite() && reference.init !== true);
    STABLE_VARIABLES.set(variable, stable);
  }
  return stable;
}

function declaredVariable(state: FileState, node: Node): TsVariable | undefined {
  const variable = state.sourceCode.getDeclaredVariables(node)[0];
  return variable === undefined ? undefined : tsVariable(variable);
}

function soleCalls(
  candidates: readonly Definition[],
  scopeDefinitions: readonly Definition[],
  calls: CallGraph,
  pinned: ReadonlySet<string>,
): SoleCall[] {
  const byName = new Map(scopeDefinitions.map((definition) => [definition.key, definition]));
  const cycles = cycleComponents(calls);
  const callers = callersByCallee(calls);
  return candidates.flatMap((helper) => {
    const helperCallers = callers.get(helper.key);
    if (pinned.has(helper.key) || helperCallers?.size !== 1) return [];
    const callerName = helperCallers.values().next().value as string;
    const helperCycle = cycles.get(helper.key);
    if (helperCycle !== undefined && helperCycle === cycles.get(callerName)) return [];
    const caller = byName.get(callerName);
    return caller === undefined ? [] : [{ helper, caller }];
  });
}

function reportMisordered(
  state: FileState,
  pairs: readonly SoleCall[],
  canMove: (helper: Definition, caller: Definition) => boolean,
  orderFix?: () => ScopeFix | null,
): void {
  const misordered = pairs.filter(({ helper, caller }) =>
    helper.node.range[0] < caller.node.range[0] && canMove(helper, caller));
  if (misordered.length === 0) return;
  const order = orderFix?.();
  for (const { helper, caller } of misordered) {
    state.context.report({
      node: helper.node,
      messageId: "helperAboveOnlyCaller",
      data: { helper: helper.name, caller: caller.name },
      ...(order?.moved.has(helper) === true && { fix: order.fix }),
    });
  }
}

/** Invert the call graph, leaving out self recursion. */
function callersByCallee(calls: CallGraph): Map<string, Set<string>> {
  const callers = new Map<string, Set<string>>();
  for (const [caller, callees] of calls) {
    for (const callee of callees) {
      if (caller !== callee) addEdge(callers, { from: callee, to: caller });
    }
  }
  return callers;
}

function addEdge(graph: Map<string, Set<string>>, { from, to }: { readonly from: string; readonly to: string }): void {
  const targets = graph.get(from);
  if (targets === undefined) graph.set(from, new Set([to]));
  else targets.add(to);
}

// Move every hoisted helper of one scope below its caller at once, so that siblings keep their order.
function hoistedOrderFix(
  state: FileState,
  scope: DeclarationScope,
  pairs: readonly SoleCall[],
  statementIndex: (definition: Definition) => number | undefined,
): ScopeFix | null {
  const { sourceCode } = state;
  const blocks = statementBlocks(sourceCode, scope);
  if (blocks === null) return null;
  const movable = new Set<number>();
  const indexes = new Map<Definition, number>();
  const helpersByCaller = new Map<number, number[]>();
  for (const { helper, caller } of pairs) {
    const index = statementIndex(helper);
    const callerIndex = statementIndex(caller);
    if (index === undefined || callerIndex === undefined) return null;
    indexes.set(helper, index);
    const helpers = helpersByCaller.get(callerIndex);
    if (helpers === undefined) helpersByCaller.set(callerIndex, [index]);
    else helpers.push(index);
    if (blocks[index]?.movable === true && blocks[index + 1]?.gap.includes("\n") === true &&
      declaredVariable(state, helper.node)?.defs.length === 1) movable.add(index);
  }
  const { moved, order } = resolveOrder(blocks.length, helpersByCaller, movable);
  const first = order.findIndex((index, place) => index !== place);
  const last = order.findLastIndex((index, place) => index !== place);
  const firstBlock = blocks[first];
  const start = firstBlock === undefined ? undefined : first === 0 ? firstBlock.range[0] : firstBlock.range[0] - firstBlock.gap.length;
  const end = blocks[last]?.range[1];
  if (start === undefined || end === undefined ||
    order.some((index, place) => joinsPreviousStatement(sourceCode, blocks, { index, previous: order[place - 1] }))) return null;
  const gaps = reorderedGaps(blocks, moved);
  const replacement = order.slice(first, last + 1).map((index, offset) =>
    (offset === 0 && first === 0 ? "" : gaps[index] ?? "") + sourceCode.text.slice(...blocks[index]?.range ?? [0, 0])).join("");
  return {
    moved: new Set([...indexes].flatMap(([helper, index]) => moved.has(index) ? [helper] : [])),
    fix: (fixer) => fixer.replaceTextRange([start, end], replacement),
  };
}

// A run of moved helpers trades its first gap for the one below it, keeping the taller gap on both sides.
function reorderedGaps(blocks: readonly StatementBlock[], moved: ReadonlySet<number>): string[] {
  const gaps = blocks.map((block) => block.gap);
  let runStart = 0;
  for (const [index, block] of blocks.entries()) {
    if (moved.has(index)) continue;
    const runGap = blocks[runStart]?.gap ?? "";
    const taller = lineBreaks(runGap) > lineBreaks(block.gap) ? runGap : block.gap;
    gaps[index] = taller;
    gaps[runStart] = taller;
    runStart = index + 1;
  }
  return gaps;
}

function lineBreaks(text: string): number {
  return text.split("\n").length - 1;
}

// Repeat order resolution, withholding any moved caller that would strand a non-movable sole helper above it.
function resolveOrder(
  size: number,
  helpersByCaller: ReadonlyMap<number, readonly number[]>,
  movable: ReadonlySet<number>,
): { readonly moved: Set<number>; readonly order: number[] } {
  const allowed = new Set(movable);
  while (true) {
    const moved = movedStatements(helpersByCaller, allowed);
    const order = callerFirstOrder(size, helpersByCaller, moved);
    const finalPos: number[] = [];
    for (const [place, index] of order.entries()) finalPos[index] = place;
    let changed = false;
    for (const caller of moved) {
      const callerPos = finalPos[caller] ?? 0;
      if ((helpersByCaller.get(caller) ?? []).some((helper) => helper > caller && (finalPos[helper] ?? 0) < callerPos)) {
        allowed.delete(caller);
        changed = true;
      }
    }
    if (!changed) return { moved, order };
  }
}

// The helpers that are above the place of their caller, which may move itself.
function movedStatements(helpersByCaller: ReadonlyMap<number, readonly number[]>, movable: ReadonlySet<number>): Set<number> {
  const helpers = new Set([...helpersByCaller.values()].flat());
  const pending = [...helpersByCaller.keys()].filter((caller) => !helpers.has(caller))
    .map((index) => ({ index, place: index }));
  const moved = new Set<number>();
  for (const caller of pending) {
    for (const index of helpersByCaller.get(caller.index) ?? []) {
      const place = index < caller.place && movable.has(index) ? caller.place : index;
      if (place !== index) moved.add(index);
      pending.push({ index, place });
    }
  }
  return moved;
}

function callerFirstOrder(
  size: number,
  helpersByCaller: ReadonlyMap<number, readonly number[]>,
  moved: ReadonlySet<number>,
): number[] {
  const order: number[] = [];
  for (let root = 0; root < size; root += 1) {
    const pending = moved.has(root) ? [] : [root];
    for (let index = pending.pop(); index !== undefined; index = pending.pop()) {
      order.push(index);
      pending.push(...(helpersByCaller.get(index) ?? []).filter((helper) => moved.has(helper)).reverse());
    }
  }
  return order;
}

// The statements of a scope, or null when moving one could change how the others are read.
function statementBlocks(sourceCode: SourceCode, scope: DeclarationScope): StatementBlock[] | null {
  const statements: readonly ScopeStatement[] = scope.body;
  const fileStart = sourceCode.ast.body[0]?.range[0] ?? 0;
  if (statements.some((statement, index) => index > 0 && isStringStatement(statement) &&
    !isStringStatement(statements[index - 1])) || sourceCode.getAllComments().some((comment) =>
    comment.range[0] > fileStart && POSITIONAL_COMMENT_RE.test(comment.value))) return null;
  const blocks: StatementBlock[] = [];
  for (const [index, statement] of statements.entries()) {
    const previousEnd = blocks.at(-1)?.range[1];
    const firstAbove = sourceCode.getCommentsBefore(statement).find((comment) => comment.range[0] >= (previousEnd ?? 0));
    const sameLine = sourceCode.getCommentsAfter(statement).filter((comment) =>
      comment.loc.start.line === statement.loc.end.line);
    const start = (previousEnd === undefined ? statement : firstAbove ?? statement).range[0];
    const gap = previousEnd === undefined ? "" : sourceCode.text.slice(previousEnd, start);
    if (/\S/u.test(gap)) return null;
    blocks.push({
      statement,
      range: [start, (sameLine.at(-1) ?? statement).range[1]],
      gap,
      movable: statement.type === "FunctionDeclaration" && firstAbove === undefined && sameLine.length === 0 &&
        (index === 0 || gap.includes("\n")),
    });
  }
  return blocks;
}

// A string below other statements becomes a directive when they move away.
function isStringStatement(statement: ScopeStatement | undefined): boolean {
  return statement?.type === "ExpressionStatement" && statement.expression.type === "Literal";
}

// Without a semicolon, `const a = b` and a next line that starts with `(` are one statement.
function joinsPreviousStatement(
  sourceCode: SourceCode,
  blocks: readonly StatementBlock[],
  { index, previous }: { readonly index: number; readonly previous: number | undefined },
): boolean {
  if (previous === undefined || previous === index - 1) return false;
  const statement = blocks[index]?.statement;
  const above = blocks[previous]?.statement;
  return statement !== undefined && above !== undefined && above.type !== "FunctionDeclaration" &&
    CONTINUES_PREVIOUS_LINE_RE.test(sourceCode.getText(statement)) && !sourceCode.getText(above).endsWith(";");
}

/** Iterative Kosaraju SCC index; self recursion is not an ordering cycle. */
function cycleComponents(graph: CallGraph): ReadonlyMap<string, number> {
  const nodes = new Set<string>();
  const reverse = new Map<string, Set<string>>();
  for (const [caller, callees] of graph) {
    nodes.add(caller);
    for (const callee of callees) {
      nodes.add(callee);
      addEdge(reverse, { from: callee, to: caller });
    }
  }
  const components = new Map<string, number>();
  let nextComponent = 0;
  const assigned = new Set<string>();
  const order = finishOrder(graph, nodes);
  for (let index = order.length - 1; index >= 0; index -= 1) {
    const root = order[index] as string;
    if (assigned.has(root)) continue;
    const members = reachable(root, reverse, assigned);
    if (members.length > 1) {
      for (const cyclicName of members) components.set(cyclicName, nextComponent);
      nextComponent += 1;
    }
  }
  return components;
}

/** Depth-first finish order over the whole graph, without recursion. */
function finishOrder(graph: CallGraph, nodes: ReadonlySet<string>): string[] {
  const seen = new Set<string>();
  const order: string[] = [];
  for (const root of nodes) {
    if (seen.has(root)) continue;
    const pending: Array<{ readonly name: string; readonly exiting: boolean }> = [{ name: root, exiting: false }];
    for (let current = pending.pop(); current !== undefined; current = pending.pop()) {
      if (current.exiting) {
        order.push(current.name);
        continue;
      }
      if (seen.has(current.name)) continue;
      seen.add(current.name);
      pending.push({ name: current.name, exiting: true });
      for (const callee of graph.get(current.name) ?? []) {
        if (!seen.has(callee)) pending.push({ name: callee, exiting: false });
      }
    }
  }
  return order;
}

/** Nodes reachable from `root` that are not yet `assigned`; marks them assigned. */
function reachable(root: string, graph: CallGraph, assigned: Set<string>): string[] {
  const members: string[] = [];
  const pending = [root];
  assigned.add(root);
  for (let member = pending.pop(); member !== undefined; member = pending.pop()) {
    members.push(member);
    for (const next of graph.get(member) ?? []) {
      if (assigned.has(next)) continue;
      assigned.add(next);
      pending.push(next);
    }
  }
  return members;
}

/** A value is callable here only when every alias use remains a direct local call. */
function localCallCount(state: FileState, node: Node, owner: FunctionNode): number | null {
  const seen = new Set<TsVariable>();
  const pending = [node];
  let count = 0;
  for (let current = pending.pop(); current !== undefined; current = pending.pop()) {
    if (enclosingFunction(current) !== owner) return null;
    const expression = wrappedExpression(current);
    const parent = parentOf(expression);
    if (parent === null) return null;
    const role = directCallRole(expression, parent);
    if (role === "call") {
      count += 1;
      continue;
    }
    if (role === "close") continue;
    const variable = parent.type === "VariableDeclarator" && parent.init === expression ? constAlias(state, parent) : null;
    if (variable === null || seen.has(variable)) return null;
    seen.add(variable);
    for (const reference of variable.references) {
      if (reference.isRead()) pending.push(reference.identifier);
    }
  }
  return count;
}

// Direct invocation or JSX component render; closing tags match the opening render without pinning it.
function directCallRole(expression: Node, parent: Node): "call" | "close" | null {
  if (
    (parent.type === "CallExpression" && parent.callee === expression) ||
    (parent.type === "JSXOpeningElement" && parent.name === expression)
  ) {
    return "call";
  }
  if (parent.type === "JSXClosingElement" && parent.name === expression) return "close";
  return null;
}

/** The stable binding of `const alias = value`. */
function constAlias(state: FileState, declarator: ESTree.VariableDeclarator): TsVariable | null {
  if (declarator.id.type !== "Identifier" || declarator.parent.type !== "VariableDeclaration" ||
    declarator.parent.kind !== "const") return null;
  const variable = declaredVariable(state, declarator);
  return variable !== undefined && stableVariable(variable) ? variable : null;
}

function declarationScope(state: FileState, program: DeclarationScope): void {
  const declarations = moduleDefinitions(state, program);
  if (declarations.length < 2) return;
  const counts = new Map<string, number>();
  for (const node of declarations) counts.set(node.name, (counts.get(node.name) ?? 0) + 1);
  const overloadNames = new Set<string>();
  for (const statement of program.body) {
    const node = statement.type === "ExportNamedDeclaration" ? statement.declaration : statement;
    if (node?.type === "TSDeclareFunction" && node.id !== null) overloadNames.add(node.id.name);
  }
  const exported = program.type === "Program" ? exportedNames(program) : new Set<string>();
  const scopeDefinitions = declarations.filter((node) => counts.get(node.name) === 1);
  const definitions = scopeDefinitions.filter((definition) =>
    definition.callerOnly !== true && !exported.has(definition.name) && !overloadNames.has(definition.name));
  const { calls, pinned } = moduleCallGraph(state, scopeDefinitions);
  const statementIndexes = new Map<Node, number>(program.body.map((statement, index) => [statement, index]));
  const { barrierPrefix: runtimeBarrierPrefix, deferredClasses } = analyzeScopeStatements(state.sourceCode, program);
  const canMove = (helper: Definition, caller: Definition): boolean => {
    if (helper.node.type === "FunctionDeclaration") return true;
    // Non-hoisted callers whose bodies are deferred cannot invoke `helper` before `caller` initializes.
    if (caller.nonHoistedDeferred === true ||
      (caller.node.type === "ClassDeclaration" && deferredClasses.has(caller.node))) return true;
    const helperIndex = statementIndex(helper);
    const callerIndex = statementIndex(caller);
    if (helperIndex === undefined || callerIndex === undefined) return false;
    return runtimeBarrierPrefix[callerIndex + 1] === runtimeBarrierPrefix[helperIndex + 1];
  };

  const statementIndex = (definition: Definition): number | undefined => {
    let current = definition.node;
    let parent = parentOf(current);
    while (parent !== null && parent !== program) {
      current = parent;
      parent = parentOf(current);
    }
    return statementIndexes.get(current);
  };
  const pairs = soleCalls(definitions, scopeDefinitions, calls, pinned);
  reportMisordered(state, pairs, canMove, () => hoistedOrderFix(state, program, pairs, statementIndex));
}

function moduleCallGraph(
  state: FileState,
  scopeDefinitions: readonly Definition[],
): { calls: Map<string, Set<string>>; pinned: Set<string> } {
  const byFunction = callerMapByFunction(scopeDefinitions);
  const calls = new Map<string, Set<string>>();
  const pinned = new Set<string>();
  for (const definition of scopeDefinitions) {
    if (definition.bindingNode === undefined) continue;
    const variable = declaredVariable(state, definition.bindingNode);
    for (const reference of variable?.references ?? []) {
      recordDefinitionReference(state, definition, reference, { byFunction, calls, pinned });
    }
  }
  return { calls, pinned };
}

function callerMapByFunction(scopeDefinitions: readonly Definition[]): Map<FunctionNode, Definition> {
  const byFunction = new Map<FunctionNode, Definition>();
  for (const definition of scopeDefinitions) {
    if (definition.functionNode !== undefined) byFunction.set(definition.functionNode, definition);
    for (const methodFunction of definition.methodFunctions ?? []) byFunction.set(methodFunction, definition);
  }
  return byFunction;
}

function recordDefinitionReference(
  state: FileState,
  definition: Definition,
  reference: ReturnType<typeof tsVariable>["references"][number],
  graph: {
    readonly byFunction: ReadonlyMap<FunctionNode, Definition>;
    readonly calls: Map<string, Set<string>>;
    readonly pinned: Set<string>;
  },
): void {
  if (reference.isWrite() && reference.init !== true) {
    graph.pinned.add(definition.key);
    return;
  }
  if (!reference.isRead()) return;
  const callerFunction = enclosingFunction(reference.identifier);
  const callerDefinition = callerFunction === undefined ? undefined : graph.byFunction.get(callerFunction);
  if (callerFunction === undefined || callerDefinition === undefined || isInsideDecorator(reference.identifier, callerFunction)) {
    graph.pinned.add(definition.key);
    return;
  }
  if (definition.node.type === "ClassDeclaration") {
    if (isClassInvocation(reference.identifier, definition.node)) {
      addEdge(graph.calls, { from: callerDefinition.key, to: definition.key });
    }
    return;
  }
  const count = localCallCount(state, reference.identifier, callerFunction);
  if (count === null) {
    graph.pinned.add(definition.key);
  } else if (count > 0) {
    addEdge(graph.calls, { from: callerDefinition.key, to: definition.key });
  }
}

// Parameter decorators execute at class-definition time rather than when the method is called.
function isInsideDecorator(node: Node, boundary: FunctionNode): boolean {
  let current = parentOf(node);
  while (current !== null && current !== boundary) {
    if (current.type === "Decorator") return true;
    current = parentOf(current);
  }
  return false;
}

// Whether a class reference instantiates, renders, calls a static method on, or invokes a static accessor of the class.
function isClassInvocation(identifier: Node, classNode: ESTree.Class): boolean {
  const expression = wrappedExpression(identifier);
  const parent = parentOf(expression);
  if (parent === null) return false;
  if (
    (parent.type === "NewExpression" && parent.callee === expression) ||
    (parent.type === "JSXOpeningElement" && parent.name === expression)
  ) {
    return true;
  }
  if (parent.type === "MemberExpression" && parent.object === expression) {
    const memberExpression = wrappedExpression(parent);
    const memberParent = parentOf(memberExpression);
    if (memberParent?.type === "CallExpression" && memberParent.callee === memberExpression) return true;
    const propertyName = referencedPropertyName(parent);
    return propertyName !== null && hasStaticAccessor(classNode, propertyName);
  }
  return false;
}

function hasStaticAccessor(classNode: ESTree.Class, propertyName: string): boolean {
  return classNode.body.body.some((member) =>
    member.type === "MethodDefinition" &&
    member.static &&
    (member.kind === "get" || member.kind === "set") &&
    methodName(member) === propertyName);
}

function analyzeScopeStatements(
  sourceCode: SourceCode,
  scope: DeclarationScope,
): { readonly barrierPrefix: readonly number[]; readonly deferredClasses: ReadonlySet<ESTree.Class> } {
  const barrierPrefix = [0];
  const deferredClasses = new Set<ESTree.Class>();
  const pureBindings = new Map<TsVariable, PureKind>();
  for (const statement of scope.body) {
    const inner = statement.type === "ExportNamedDeclaration" || statement.type === "ExportDefaultDeclaration"
      ? statement.declaration : statement;
    if (inner?.type === "ClassDeclaration" && inner.id !== null && !inner.declare &&
      isDeferredClassDeclaration(sourceCode, inner, pureBindings)) {
      deferredClasses.add(inner);
    }
    const deferred = isDeferredModuleStatement(sourceCode, statement, pureBindings);
    barrierPrefix.push((barrierPrefix.at(-1) ?? 0) + (deferred ? 0 : 1));
  }
  return { barrierPrefix, deferredClasses };
}

function isDeferredModuleStatement(
  sourceCode: SourceCode,
  statement: ScopeStatement,
  pureBindings: Map<TsVariable, PureKind>,
): boolean {
  const node = statement.type === "ExportNamedDeclaration" || statement.type === "ExportDefaultDeclaration"
    ? statement.declaration : statement;
  if (node === null || node.type === "FunctionDeclaration" || node.type === "TSDeclareFunction" ||
    node.type === "TSInterfaceDeclaration" || node.type === "TSTypeAliasDeclaration" ||
    node.type === "ImportDeclaration" || node.type === "ExportAllDeclaration" || node.type === "EmptyStatement" ||
    (node.type === "VariableDeclaration" &&
      (node.kind === "const" || node.kind === "let" || node.kind === "var") &&
      deferredVariableDeclaration(sourceCode, node, pureBindings))) {
    return true;
  }
  dropNonPrimitiveBindings(pureBindings);
  return false;
}

function deferredVariableDeclaration(
  sourceCode: SourceCode,
  declarationList: ESTree.VariableDeclaration,
  pureBindings: Map<TsVariable, PureKind>,
): boolean {
  const staged = new Map<TsVariable, PureKind>();
  const visible = new Map(pureBindings);
  for (const declaration of declarationList.declarations) {
    if (declaration.id.type !== "Identifier") return false;
    if (declaration.init === null || isFunction(unwrapExpression(declaration.init))) continue;
    const kind = pureExpressionKind(sourceCode, declaration.init, visible);
    if (kind === null) return false;
    if (declarationList.kind === "const") {
      const raw = sourceCode.getDeclaredVariables(declaration)[0];
      const variable = raw === undefined ? undefined : tsVariable(raw);
      if (variable !== undefined && variable.defs.length === 1 && stableVariable(variable)) {
        staged.set(variable, kind);
        visible.set(variable, kind);
      }
    }
  }
  for (const [variable, kind] of staged) pureBindings.set(variable, kind);
  return true;
}

// Non-primitive bindings can be mutated by a barrier statement before a later spread or Set construction.
function dropNonPrimitiveBindings(pureBindings: Map<TsVariable, PureKind>): void {
  for (const [variable, kind] of pureBindings) {
    if (!isPurePrimitiveKind(kind)) pureBindings.delete(variable);
  }
}

// Side-effect-free literal expressions and prior same-scope pure consts that cannot invoke any function.
function pureExpressionKind(sourceCode: SourceCode, node: Node, pureBindings: PureBindings): PureKind | null {
  const expression = unwrapExpression(node);
  switch (expression.type) {
    case "Literal":
      return isRegexLiteral(expression) ? "other" : typeof expression.value === "string" ? "string" : "primitive";
    case "Identifier": {
      const variable = findVariable(sourceCode.getScope(expression), expression.name);
      return variable === null ? null : (pureBindings.get(variable) ?? null);
    }
    case "TemplateLiteral":
      return expression.expressions.every((part) => isPurePrimitiveKind(pureExpressionKind(sourceCode, part, pureBindings)))
        ? "string" : null;
    case "UnaryExpression":
      return PURE_UNARY_OPERATORS.has(expression.operator) && isPureUnaryArgument(sourceCode, expression.argument, pureBindings)
        ? "primitive" : null;
    case "BinaryExpression":
      return pureBinaryExpressionKind(sourceCode, expression, pureBindings);
    case "ArrayExpression":
      return expression.elements.every((element) => isPureArrayElement(sourceCode, element, pureBindings)) ? "array" : null;
    case "ObjectExpression":
      return expression.properties.every((property) => isPureObjectProperty(sourceCode, property, pureBindings)) ? "object" : null;
    case "NewExpression":
      return pureNewExpressionKind(sourceCode, expression, pureBindings);
    case "CallExpression":
      return pureObjectFreezeKind(sourceCode, expression, pureBindings);
    default:
      return null;
  }
}

function isPurePrimitiveKind(kind: PureKind | null): boolean {
  return kind === "string" || kind === "primitive";
}

function isPureUnaryArgument(sourceCode: SourceCode, node: Node, pureBindings: PureBindings): boolean {
  const expression = unwrapExpression(node);
  if (isRegexLiteral(expression)) return true;
  return isPurePrimitiveKind(pureExpressionKind(sourceCode, expression, pureBindings));
}

function pureBinaryExpressionKind(
  sourceCode: SourceCode,
  expression: Extract<Node, { type: "BinaryExpression" }>,
  pureBindings: PureBindings,
): PureKind | null {
  if (!PURE_BINARY_OPERATORS.has(expression.operator)) return null;
  const left = pureExpressionKind(sourceCode, expression.left, pureBindings);
  const right = pureExpressionKind(sourceCode, expression.right, pureBindings);
  if (!isPurePrimitiveKind(left) || !isPurePrimitiveKind(right)) return null;
  return expression.operator === "+" && (left === "string" || right === "string") ? "string" : "primitive";
}

function isPureArrayElement(
  sourceCode: SourceCode,
  element: ESTree.ArrayExpression["elements"][number],
  pureBindings: PureBindings,
): boolean {
  if (element === null) return true;
  if (element.type === "SpreadElement") {
    const kind = pureExpressionKind(sourceCode, element.argument, pureBindings);
    return kind === "array" || kind === "set";
  }
  return pureExpressionKind(sourceCode, element, pureBindings) !== null;
}

function isPureObjectProperty(
  sourceCode: SourceCode,
  property: ESTree.ObjectExpression["properties"][number],
  pureBindings: PureBindings,
): boolean {
  if (property.type === "SpreadElement") {
    return pureExpressionKind(sourceCode, property.argument, pureBindings) === "object";
  }
  return property.type === "Property" &&
    property.kind === "init" &&
    !property.computed &&
    !property.method &&
    pureExpressionKind(sourceCode, property.value, pureBindings) !== null;
}

// Built-in Set, Map, and RegExp constructors over pure literal arguments cannot execute user code.
function pureNewExpressionKind(
  sourceCode: SourceCode,
  expression: ESTree.NewExpression,
  pureBindings: PureBindings,
): PureKind | null {
  const callee = unwrapExpression(expression.callee);
  if (callee.type !== "Identifier" || !isUnshadowedGlobal(sourceCode, callee)) return null;
  if (callee.name === "Set") return isPureSetArguments(sourceCode, expression.arguments, pureBindings) ? "set" : null;
  if (callee.name === "Map") return isPureMapArguments(sourceCode, expression.arguments, pureBindings) ? "other" : null;
  if (callee.name === "RegExp") return isPureRegExpArguments(sourceCode, expression.arguments, pureBindings) ? "other" : null;
  return null;
}

function isPureSetArguments(
  sourceCode: SourceCode,
  args: ESTree.NewExpression["arguments"],
  pureBindings: PureBindings,
): boolean {
  if (args.length === 0) return true;
  if (args.length !== 1) return false;
  const [argument] = args;
  if (argument === undefined || argument.type === "SpreadElement") return false;
  const kind = pureExpressionKind(sourceCode, argument, pureBindings);
  return kind === "array" || kind === "set";
}

function isPureMapArguments(
  sourceCode: SourceCode,
  args: ESTree.NewExpression["arguments"],
  pureBindings: PureBindings,
): boolean {
  if (args.length === 0) return true;
  if (args.length !== 1) return false;
  const [argument] = args;
  if (argument === undefined || argument.type === "SpreadElement") return false;
  const unwrapped = unwrapExpression(argument);
  return unwrapped.type === "ArrayExpression" &&
    unwrapped.elements.every((entry) => isPureMapEntry(sourceCode, entry, pureBindings));
}

function isPureMapEntry(
  sourceCode: SourceCode,
  entry: ESTree.ArrayExpression["elements"][number],
  pureBindings: PureBindings,
): boolean {
  if (entry === null || entry.type === "SpreadElement") return false;
  const pair = unwrapExpression(entry);
  if (pair.type !== "ArrayExpression" || pair.elements.length !== 2) return false;
  const [key, value] = pair.elements;
  return key != null && key.type !== "SpreadElement" &&
    value != null && value.type !== "SpreadElement" &&
    pureExpressionKind(sourceCode, key, pureBindings) !== null &&
    pureExpressionKind(sourceCode, value, pureBindings) !== null;
}

function isPureRegExpArguments(
  sourceCode: SourceCode,
  args: ESTree.NewExpression["arguments"],
  pureBindings: PureBindings,
): boolean {
  if (args.length === 0 || args.length > 2) return false;
  const [pattern, flags] = args;
  if (
    pattern === undefined ||
    pattern.type === "SpreadElement" ||
    (pureExpressionKind(sourceCode, pattern, pureBindings) !== "string" && !isRegexLiteral(pattern))
  ) return false;
  return flags === undefined || (flags.type !== "SpreadElement" && pureExpressionKind(sourceCode, flags, pureBindings) === "string");
}

function isRegexLiteral(node: Node): boolean {
  const expression = unwrapExpression(node);
  return expression.type === "Literal" && "regex" in expression && expression.regex !== undefined;
}

// Unshadowed Object.freeze over a single fresh pure literal value freezes no pre-existing object and runs no user code.
function pureObjectFreezeKind(
  sourceCode: SourceCode,
  call: ESTree.CallExpression,
  pureBindings: PureBindings,
): PureKind | null {
  if (call.arguments.length !== 1) return null;
  const [argument] = call.arguments;
  if (argument === undefined || argument.type === "SpreadElement" || unwrapExpression(argument).type === "Identifier") {
    return null;
  }
  const callee = unwrapExpression(call.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.property.type !== "Identifier" ||
    callee.property.name !== "freeze"
  ) {
    return null;
  }
  const object = unwrapExpression(callee.object);
  return object.type === "Identifier" && object.name === "Object" && isUnshadowedGlobal(sourceCode, object)
    ? pureExpressionKind(sourceCode, argument, pureBindings) : null;
}

function exportedNames(program: ESTree.Program): Set<string> {
  const names = new Set<string>();
  for (const statement of program.body) {
    if (statement.type === "ExportNamedDeclaration") addNamedExports(statement, names);
    else if (statement.type === "ExportDefaultDeclaration") addDefaultExport(statement.declaration, names);
  }
  return names;
}

function addNamedExports(statement: ESTree.ExportNamedDeclaration, names: Set<string>): void {
  if (statement.exportKind === "type" || statement.source !== null) return;
  const declaration = statement.declaration;
  if (declaration?.type === "FunctionDeclaration" && declaration.id !== null) names.add(declaration.id.name);
  if (declaration?.type === "VariableDeclaration") {
    for (const declarator of declaration.declarations) {
      if (declarator.id.type === "Identifier") names.add(declarator.id.name);
    }
  }
  for (const specifier of statement.specifiers) {
    if (specifier.exportKind !== "type" && specifier.local.type === "Identifier") names.add(specifier.local.name);
  }
}

function addDefaultExport(declaration: ESTree.ExportDefaultDeclaration["declaration"], names: Set<string>): void {
  if (declaration.type === "Identifier") names.add(declaration.name);
  if (declaration.type === "FunctionDeclaration" && declaration.id !== null) names.add(declaration.id.name);
}

function moduleDefinitions(state: FileState, program: DeclarationScope): Definition[] {
  const definitions: Definition[] = [];
  for (const statement of program.body) {
    const node = statement.type === "ExportNamedDeclaration" || statement.type === "ExportDefaultDeclaration"
      ? statement.declaration : statement;
    if (node?.type === "FunctionDeclaration" && node.id !== null && node.body !== null) {
      definitions.push({ key: node.id.name, name: node.id.name, node, functionNode: node, bindingNode: node });
    } else if (node?.type === "ClassDeclaration" && node.id !== null && !node.declare) {
      definitions.push({
        key: node.id.name,
        name: node.id.name,
        node,
        methodFunctions: classMethodFunctions(node),
        bindingNode: node,
        callerOnly: true,
      });
    } else if (node?.type === "VariableDeclaration" && node.kind === "const" && node.declarations.length === 1) {
      definitions.push(...node.declarations.flatMap((declarator) => constFunctionDefinition(state, declarator)));
    } else if (statement.type === "ExportDefaultDeclaration" && node !== null) {
      const wrapped = unwrapReactDeferredWrapper(state.sourceCode, node);
      if (wrapped !== null && wrapped.type === "FunctionExpression" && wrapped.id !== null) {
        definitions.push({
          key: wrapped.id.name,
          name: wrapped.id.name,
          node: statement,
          functionNode: wrapped,
          callerOnly: true,
          nonHoistedDeferred: true,
        });
      }
    }
  }
  return definitions;
}

function classMethodFunctions(node: ESTree.Class): readonly FunctionNode[] {
  const functions: FunctionNode[] = [];
  for (const member of node.body.body) {
    if (member.type === "MethodDefinition" && isFunction(member.value)) functions.push(member.value);
  }
  return functions;
}

// A class without decorators, computed keys, static blocks, or non-pure static initializers executes no user code on definition.
function isDeferredClassDeclaration(sourceCode: SourceCode, node: ESTree.Class, pureBindings: PureBindings): boolean {
  if (node.decorators.length > 0) return false;
  for (const member of node.body.body) {
    if (member.type === "StaticBlock") return false;
    if (member.type === "MethodDefinition") {
      if (member.computed || member.decorators.length > 0 || hasParameterDecorators(member.value)) return false;
    } else if (member.type === "PropertyDefinition" || member.type === "AccessorProperty") {
      if (
        member.computed ||
        member.decorators.length > 0 ||
        (member.static && member.value !== null && pureExpressionKind(sourceCode, member.value, pureBindings) === null)
      ) {
        return false;
      }
    }
  }
  return true;
}

function hasParameterDecorators(value: Node): boolean {
  if (!isFunction(value)) return false;
  return value.params.some((parameter) => ((parameter as { decorators?: readonly Node[] }).decorators?.length ?? 0) > 0);
}

/** `const helper = () => …` or `const fn = memo/forwardRef/useCallback(…)` (through erased type wrappers). */
function constFunctionDefinition(state: FileState, declarator: ESTree.VariableDeclarator): Definition[] {
  if (declarator.id.type !== "Identifier" || declarator.init === null) return [];
  const initializer = unwrapExpression(declarator.init);
  const { name } = declarator.id;
  if (isFunction(initializer)) {
    return [{ key: name, name, node: declarator, functionNode: initializer, bindingNode: declarator, nonHoistedDeferred: true }];
  }
  const wrapped = unwrapReactDeferredWrapper(state.sourceCode, initializer);
  if (wrapped === null) return [];
  return [{ key: name, name, node: declarator, functionNode: wrapped, bindingNode: declarator, callerOnly: true, nonHoistedDeferred: true }];
}

// Unwrap React memo/forwardRef/useCallback calls (including nested memo(forwardRef(...))) to their inner function.
function unwrapReactDeferredWrapper(sourceCode: SourceCode, node: Node): FunctionNode | null {
  let current = unwrapExpression(node);
  let unwrappedAny = false;
  while (current.type === "CallExpression" && isReactDeferredWrapper(sourceCode, current)) {
    const [firstArg] = current.arguments;
    if (firstArg === undefined || firstArg.type === "SpreadElement") return null;
    unwrappedAny = true;
    current = unwrapExpression(firstArg);
  }
  return unwrappedAny && isFunction(current) ? current : null;
}

// Recognize memo/forwardRef/useCallback imported from "react", or React.* on an unshadowed global React.
function isReactDeferredWrapper(sourceCode: SourceCode, call: ESTree.CallExpression): boolean {
  if (isImportedCall(sourceCode, call, REACT_DEFERRED_WRAPPERS, REACT_MODULES)) return true;
  const callee = unwrapExpression(call.callee);
  if (
    callee.type !== "MemberExpression" ||
    callee.computed ||
    callee.property.type !== "Identifier" ||
    !REACT_DEFERRED_WRAPPERS.has(callee.property.name)
  ) {
    return false;
  }
  const object = unwrapExpression(callee.object);
  return object.type === "Identifier" && object.name === "React" && isUnshadowedGlobal(sourceCode, object);
}

function methodName(node: MethodNode): string | null {
  if (node.key.type === "PrivateIdentifier") return `#${node.key.name}`;
  if (!node.computed && node.key.type === "Identifier") return node.key.name;
  return node.key.type === "Literal" && typeof node.key.value === "string" ? node.key.value : null;
}

function methodKey(name: string, isStatic: boolean): string {
  return `${isStatic ? "static" : "instance"}:${name}`;
}

type Domain = boolean | "unrelated" | null;
type Receivers = ReadonlyMap<TsVariable, boolean>;

function receiverDomain(state: FileState, object: Node, receivers: Receivers, thisIsStatic: boolean): Domain {
  const unwrapped = unwrapExpression(object);
  if (unwrapped.type === "ThisExpression") return thisIsStatic;
  return externalReceiverDomain(state, unwrapped, receivers);
}

/** Resolve receiver identity through immutable bindings without guessing from property names. */
function externalReceiverDomain(state: FileState, object: Node, receivers: Receivers): Domain {
  const origin = receiverOrigin(state, object, receivers);
  if (origin === null || typeof origin === "boolean") return origin;
  if (origin.type === "NewExpression") {
    return receiverOrigin(state, origin.callee, receivers) === true ? false : null;
  }
  if (origin.type === "ObjectExpression" || origin.type === "ArrayExpression" || origin.type === "Literal" ||
    origin.type === "ArrowFunctionExpression" || origin.type === "FunctionExpression") return "unrelated";
  return null;
}

/** Follow immutable alias chains to a known class receiver or a concrete initializer. */
function receiverOrigin(state: FileState, object: Node, receivers: Receivers): Node | boolean | null {
  const chain = aliasChain(state, object);
  for (const variable of chain.variables) {
    const known = receivers.get(variable);
    if (known !== undefined) return known;
  }
  return chain.end;
}

/**
 * The original walks the chain again for every class and every receiver map.
 * The chain does not depend on the receivers, which only stop the walk early,
 * so it is computed once per node and replayed against each receiver map.
 */
function aliasChain(state: FileState, object: Node): AliasChain {
  const cached = state.aliasChains.get(object);
  if (cached !== undefined) return cached;
  const variables: TsVariable[] = [];
  const seen = new Set<TsVariable>();
  let current = object;
  let end: Node | null;
  while (true) {
    const unwrapped = unwrapExpression(current);
    if (unwrapped.type !== "Identifier") {
      end = unwrapped;
      break;
    }
    const variable = findVariable(state.sourceCode.getScope(unwrapped), unwrapped.name);
    if (variable === null) {
      end = null;
      break;
    }
    variables.push(variable);
    const initializer = immutableInitializer(variable, seen);
    if (initializer === null) {
      end = null;
      break;
    }
    current = initializer;
  }
  const chain = { variables, end };
  state.aliasChains.set(object, chain);
  return chain;
}

function immutableInitializer(variable: TsVariable, seen: Set<TsVariable>): Node | null {
  if (seen.has(variable) || !stableVariable(variable) || variable.defs.length !== 1) return null;
  seen.add(variable);
  const definition = variable.defs[0];
  const node = definition?.node;
  if (node?.type !== "VariableDeclarator" || node.parent.type !== "VariableDeclaration" ||
    node.parent.kind !== "const") return null;
  return node.init;
}

function referencedPropertyName(node: ESTree.MemberExpression): string | null {
  if (node.property.type === "PrivateIdentifier") return `#${node.property.name}`;
  if (!node.computed && node.property.type === "Identifier") return node.property.name;
  return node.computed && node.property.type === "Literal" && typeof node.property.value === "string"
    ? node.property.value : null;
}

function walk(
  node: Node,
  visitorKeys: VisitorKeys,
  visit: (node: Node, nestedFunction: boolean) => void,
  position: "direct" | "nested" = "direct",
): void {
  const nestedFunction = position === "nested";
  visit(node, nestedFunction);
  const nested = nestedFunction || isFunction(node) || node.type === "ClassDeclaration" ||
    node.type === "ClassExpression";
  forEachAstChild(node, visitorKeys, (child) => {
    walk(child, visitorKeys, visit, nested ? "nested" : "direct");
  });
}

function isPrivateMethod(node: Node): boolean {
  return node.type === "MethodDefinition" && (node.accessibility === "private" || node.key.type === "PrivateIdentifier");
}

function receiverDestructuring(node: Node): { binding: ESTree.ObjectPattern; value: Node } | null {
  if (node.type === "VariableDeclarator" && node.id.type === "ObjectPattern" && node.init !== null) {
    return { binding: node.id, value: node.init };
  }
  if ((node.type === "AssignmentPattern" || node.type === "AssignmentExpression") &&
    node.left.type === "ObjectPattern") {
    // Oxlint types an assignment's pattern as ObjectAssignmentTarget; its runtime shape is an ObjectPattern.
    return { binding: node.left as ESTree.ObjectPattern, value: node.right };
  }
  return null;
}

function classScope(
  state: FileState,
  node: ClassNode,
  computedReferences: readonly ESTree.MemberExpression[],
  privateBandOnly: boolean,
): void {
  const visitorKeys = state.sourceCode.visitorKeys;
  const methods = node.body.body.flatMap((member) => member.type === "MethodDefinition" ? [member] : []);
  const counts = classMethodCounts(node.body, methods);
  const implementations = methods.filter((method) => isFunction(method.value));
  const implementationCounts = classMethodCounts(node.body, implementations);
  const scopeDefinitions = implementations.flatMap((method) => {
    const name = methodName(method);
    const key = name === null ? null : methodKey(name, method.static);
    return name !== null && key !== null && implementationCounts.get(key) === 1
      ? [{ key, name, node: method }] : [];
  });
  const definitions = scopeDefinitions.filter(({ key, node: method }) =>
    isPrivateMethod(method) && counts.get(key) === 1 && method.decorators.length === 0 && !method.computed &&
    method.kind === "method");
  if (definitions.length === 0) return;
  const methodKeys = new Set(scopeDefinitions.map((definition) => definition.key));
  const calls = new Map<string, Set<string>>();
  const pinned = new Set<string>();
  const classReceivers = classReceiverBindings(state, node);
  const pinNames = (name: string | null, domain: boolean | null = null): void => {
    for (const definition of definitions) {
      if ((name === null || definition.name === name) && (domain === null || definition.node.static === domain)) {
        pinned.add(definition.key);
      }
    }
  };
  const pinDestructuredMembers = (binding: ESTree.ObjectPattern, domain: boolean | null): void => {
    for (const property of binding.properties) {
      if (property.type === "RestElement" || property.computed) {
        pinNames(null, domain);
      } else if (property.key.type === "Identifier") {
        pinNames(property.key.name, domain);
      } else if (property.key.type === "Literal" && typeof property.key.value === "string") {
        pinNames(property.key.value, domain);
      }
    }
  };
  const collectMethodCalls = (method: MethodNode): void => {
    const name = methodName(method);
    if (name === null) {
      pinNames(null);
      return;
    }
    const methodFunction = method.value;
    if (!isFunction(methodFunction) || methodFunction.body === null) return;
    const body = methodFunction.body;
    const caller = methodKey(name, method.static);
    const receivers = new Map(classReceivers);
    const parameterDecoratorNodes = new Set<Node>();
    for (const parameter of methodFunction.params) {
      for (const decorator of (parameter as { decorators?: readonly Node[] }).decorators ?? []) {
        walk(decorator, visitorKeys, (current) => parameterDecoratorNodes.add(current));
      }
    }
    const collectAlias = (current: Node, nestedFunction: boolean): void => {
      if (nestedFunction || current.type !== "VariableDeclarator" || current.init === null) return;
      const domain = receiverDomain(state, current.init, receivers, method.static);
      if (domain === null || domain === "unrelated") return;
      if (current.id.type === "ObjectPattern") {
        pinDestructuredMembers(current.id, domain);
        return;
      }
      if (current.id.type !== "Identifier") return;
      if (current.parent.type !== "VariableDeclaration" || current.parent.kind !== "const") {
        pinNames(null, domain);
        return;
      }
      const variable = declaredVariable(state, current);
      if (variable === undefined || !stableVariable(variable)) return;
      const local = variable.references.every((reference) => {
        if (!reference.isRead()) return true;
        const expression = wrappedExpression(reference.identifier);
        const parent = parentOf(expression);
        return enclosingFunction(reference.identifier) === methodFunction &&
          parent?.type === "MemberExpression" && parent.object === expression;
      });
      if (local) receivers.set(variable, domain);
      else pinNames(null, domain);
    };
    for (const statement of body.body) walk(statement, visitorKeys, collectAlias);

    const visitCall = (current: Node, nestedFunction: boolean): void => {
      const destructuring = receiverDestructuring(current);
      if (destructuring !== null) {
        const domain = receiverDomain(state, destructuring.value, receivers, method.static);
        if (domain !== "unrelated") pinDestructuredMembers(destructuring.binding, domain);
      }
      if (current.type !== "MemberExpression") return;
      const domain = receiverDomain(state, current.object, receivers, method.static);
      const targetName = referencedPropertyName(current);
      if (domain === "unrelated") return;
      if (domain === null) {
        pinNames(targetName);
        return;
      }
      if (targetName === null) {
        if (current.computed) pinNames(null, domain);
        return;
      }
      const target = methodKey(targetName, domain);
      if (!methodKeys.has(target)) return;
      if (current.computed || nestedFunction || parameterDecoratorNodes.has(current)) {
        pinned.add(target);
        return;
      }
      const count = localCallCount(state, current, methodFunction);
      if (count === null) {
        pinned.add(target);
      } else if (count > 0) {
        addEdge(calls, { from: caller, to: target });
      }
    };
    for (const decorator of method.decorators) walk(decorator, visitorKeys, visitCall, "nested");
    if (method.computed) walk(method.key, visitorKeys, visitCall, "nested");
    for (const parameter of methodFunction.params) walk(parameter, visitorKeys, visitCall);
    for (const statement of body.body) walk(statement, visitorKeys, visitCall);
  };
  for (const method of methods) collectMethodCalls(method);
  for (const member of node.body.body) {
    if (member.type === "MethodDefinition" || member.type === "TSAbstractMethodDefinition") continue;
    walk(member, visitorKeys, (current) => {
      if (current.type !== "MemberExpression" || externalReceiverDomain(state, current.object, classReceivers) === "unrelated") return;
      pinNames(referencedPropertyName(current));
    });
  }
  const externalReceivers = new Map(classReceivers);
  for (const variable of state.sourceCode.getDeclaredVariables(node)) {
    const binding = tsVariable(variable);
    if (stableVariable(binding)) externalReceivers.set(binding, true);
  }
  for (const reference of computedReferences) {
    if (hasAncestor(reference, node)) continue;
    const domain = externalReceiverDomain(state, reference.object, externalReceivers);
    if (domain === "unrelated") continue;
    const name = referencedPropertyName(reference);
    if (name !== null || domain !== null) pinNames(name, domain);
  }

  reportMisordered(state, soleCalls(definitions, scopeDefinitions, calls, pinned), classMemberMove(node.body, privateBandOnly));
}

/** A helper method may move below its caller only within one run of members between runtime barriers. */
function classMemberMove(body: ESTree.ClassBody, privateBandOnly: boolean): (helper: Definition, caller: Definition) => boolean {
  const memberIndexes = new Map<Node, number>(body.body.map((member, index) => [member, index]));
  const runtimeBarrierPrefix = barrierRuns(body.body, isClassRuntimeBarrier);
  return (helper, caller) => {
    if (privateBandOnly && !isPrivateMethod(caller.node)) return false;
    const helperIndex = memberIndexes.get(helper.node);
    const callerIndex = memberIndexes.get(caller.node);
    if (helperIndex === undefined || callerIndex === undefined) return false;
    return runtimeBarrierPrefix[callerIndex + 1] === runtimeBarrierPrefix[helperIndex + 1];
  };
}

/** Running counts of barriers before each item; two items share a run when their counts match. */
function barrierRuns<T>(items: readonly T[], isBarrier: (item: T) => boolean): readonly number[] {
  const runs = [0];
  for (const item of items) runs.push((runs.at(-1) ?? 0) + (isBarrier(item) ? 1 : 0));
  return runs;
}

function isClassRuntimeBarrier(member: ESTree.ClassElement): boolean {
  switch (member.type) {
    case "StaticBlock":
      return true;
    case "PropertyDefinition":
    case "AccessorProperty":
      return member.static || member.computed || member.decorators.length > 0 || member.value !== null;
    case "MethodDefinition":
      return member.computed || member.decorators.length > 0;
    default:
      return false;
  }
}

function classReceiverBindings(state: FileState, node: ClassNode): Map<TsVariable, boolean> {
  const classReceivers = new Map<TsVariable, boolean>();
  if (node.id !== null) {
    const internal = findVariable(state.sourceCode.getScope(node), node.id.name);
    if (internal !== null && stableVariable(internal)) classReceivers.set(internal, true);
  }
  const parent = node.parent;
  if (node.type === "ClassExpression" && parent.type === "VariableDeclarator" && parent.id.type === "Identifier" &&
    parent.parent.type === "VariableDeclaration" && parent.parent.kind === "const") {
    const outer = findVariable(state.sourceCode.getScope(parent), parent.id.name);
    if (outer !== null && stableVariable(outer)) classReceivers.set(outer, true);
  }
  return classReceivers;
}

function classMethodCounts(body: ESTree.ClassBody, methods: readonly MethodNode[]): Map<string, number> {
  const counts = new Map<string, number>();
  for (const method of methods) {
    const name = methodName(method);
    if (name !== null) {
      const key = methodKey(name, method.static);
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  for (const member of body.body) {
    if (member.type !== "TSAbstractMethodDefinition") continue;
    const name = !member.computed && member.key.type === "Identifier" ? member.key.name : null;
    if (name !== null) {
      const key = methodKey(name, member.static);
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  return counts;
}

function hasAncestor(node: Node, ancestor: Node): boolean {
  let current = parentOf(node);
  while (current !== null) {
    if (current === ancestor) return true;
    current = parentOf(current);
  }
  return false;
}

export default defineRule({
  meta: {
    defaultOptions: [{}],
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Place a private helper below its sole direct same-scope caller.",
      url: docsUrl("stepdown"),
    },
    schema: [
      {
        type: "object",
        additionalProperties: false,
        properties: {
          privateBandOnly: {
            type: "boolean",
            description:
              "Restrict class reports to private callers when another rule owns accessibility-band ordering.",
          },
        },
      },
    ],
    messages: {
      helperAboveOnlyCaller:
        "Private helper `{{helper}}` is defined above its only caller `{{caller}}`; move it below the caller.",
    },
  },
  createOnce(context) {
    const state = { context, aliasChains: new Map() } as unknown as FileState;
    let privateBandOnly = false;
    let classes: ClassNode[] = [];
    let functionBodies: ESTree.FunctionBody[] = [];
    let computedReferences: ESTree.MemberExpression[] = [];
    const collectBody = (node: FunctionNode): void => {
      if (node.body?.type === "BlockStatement") functionBodies.push(node.body);
    };
    const collectClass = (node: ClassNode): void => {
      classes.push(node);
    };
    return {
      before() {
        const sourceCode = context.sourceCode;
        if (isTestFile({ filename: context.filename, cwd: context.cwd }) ||
          isGeneratedFile({ filename: context.filename, cwd: context.cwd }, sourceCode.text)) return false;
        state.sourceCode = sourceCode;
        state.aliasChains.clear();
        STABLE_VARIABLES.clear();
        const options = context.options[0] as { readonly privateBandOnly?: boolean } | undefined;
        privateBandOnly = options?.privateBandOnly === true;
        classes = [];
        functionBodies = [];
        computedReferences = [];
        return undefined;
      },
      ClassDeclaration: collectClass,
      ClassExpression: collectClass,
      FunctionDeclaration: collectBody,
      FunctionExpression: collectBody,
      ArrowFunctionExpression: collectBody,
      // The original walks the whole program for these once it has seen a class.
      MemberExpression(node) {
        if (node.computed) computedReferences.push(node);
      },
      "Program:exit"(program) {
        declarationScope(state, program);
        for (const body of functionBodies) declarationScope(state, body);
        for (const node of classes) classScope(state, node, computedReferences, privateBandOnly);
      },
    };
  },
});
