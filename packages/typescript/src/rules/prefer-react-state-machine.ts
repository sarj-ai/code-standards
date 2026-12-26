/** @fileoverview prefer-react-state-machine — report coupled boolean, status-union, and nullable useState lifecycle clusters. */

import type { Type } from "tsrs/sync";

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes, type NativeTypes, unionMembers } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";
import { staticString } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "prefer-react-state-machine";
const MAX_SOURCE_LENGTH = 200_000;
const MIN_CLUSTER_SIZE = 2;
const LARGE_CLUSTER_SIZE = 3;
const MIN_TRANSITION_SITES = 2;
const MIN_STATUS_UNION_MEMBERS = 2;

type Owner = ESTree.ArrowFunctionExpression | ESTree.Function;
type SlotKind = "boolean" | "nullable" | "status";
type WritePolarity = "active" | "inactive" | "toggle" | "other";

interface LifecycleSlot {
  readonly owner: Owner;
  readonly value: Identifier;
  readonly setter: TsVariable;
  readonly kind: SlotKind;
  readonly initialStatusLiteral: string | null;
  readonly unresolvedStatusTypeNode: Node | null;
}

interface RawSlotWrite {
  readonly slot: LifecycleSlot;
  readonly scope: Owner;
  readonly call: ESTree.CallExpression;
  readonly polarity: WritePolarity;
  readonly statusLiteral: string | null;
}

interface SlotWrite extends RawSlotWrite {
  readonly site: string;
}

interface ExitCapabilities {
  readonly allowBreak: boolean;
  readonly allowContinue: boolean;
  readonly allowThrow: boolean;
}

const FULL_EXITS: ExitCapabilities = {
  allowBreak: true,
  allowContinue: true,
  allowThrow: true,
};

interface CoupledCluster {
  readonly slots: readonly LifecycleSlot[];
  readonly transitions: number;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Model coupled boolean, status-union, and nullable useState lifecycle hooks as one discriminated state union.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferReactStateMachine:
        "Coupled lifecycle state hooks (`{{fields}}`) are updated together across {{transitions}} transitions. Replace them with one discriminated state union (or `useReducer`) so illegal combinations are unrepresentable.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    const slots: LifecycleSlot[] = [];
    const awaitsByScope = new Map<Owner, number[]>();
    const localStringUnions = new Map<string, boolean>();
    return {
      before() {
        tsrs = null;
        slots.length = 0;
        awaitsByScope.clear();
        localStringUnions.clear();
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          source.text.length > MAX_SOURCE_LENGTH ||
          isTestFile(file) ||
          isGeneratedFile(file, source.text) ||
          !importsReactValue(source)
        ) {
          return false;
        }
        collectLocalStringLiteralUnions(source.ast, localStringUnions);
        tsrs = tsrsServices(context);
        return true;
      },
      AwaitExpression(node: Node) {
        recordAwait(awaitsByScope, node);
      },
      ForOfStatement(node: Node) {
        if (node.type === "ForOfStatement" && node.await) recordAwait(awaitsByScope, node);
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression") return;
        const slot = lifecycleSlot(context.sourceCode, node, localStringUnions);
        if (slot !== null) slots.push(slot);
      },
      "Program:exit"() {
        if (slots.length < MIN_CLUSTER_SIZE) return;
        const resolvedSlots = resolveUnresolvedStatusSlots(slots, tsrs);
        if (resolvedSlots.length < MIN_CLUSTER_SIZE) return;
        for (const ownerSlots of groupByOwner(resolvedSlots)) {
          if (ownerSlots.length < MIN_CLUSTER_SIZE) continue;
          for (const cluster of findCoupledClusters(ownerSlots, awaitsByScope)) {
            context.report({
              node: cluster.slots[0]!.value,
              messageId: "preferReactStateMachine",
              data: {
                fields: cluster.slots.map((slot) => slot.value.name).join("`, `"),
                transitions: String(cluster.transitions),
              },
            });
          }
        }
      },
    };
  },
});

function collectLocalStringLiteralUnions(program: ESTree.Program, map: Map<string, boolean>): void {
  for (const stmt of program.body) {
    const decl = stmt.type === "ExportNamedDeclaration" ? stmt.declaration : stmt;
    if (decl?.type === "TSTypeAliasDeclaration" && isFiniteStringLiteralUnionNode(decl.typeAnnotation, map)) {
      map.set(decl.id.name, true);
    }
  }
}

function isFiniteStringLiteralUnionNode(
  node: Node,
  localStringUnions: ReadonlyMap<string, boolean>,
): boolean {
  if (node.type === "TSUnionType") {
    if (node.types.length < MIN_STATUS_UNION_MEMBERS) return false;
    return node.types.every(
      (member) =>
        member.type === "TSLiteralType" &&
        member.literal.type === "Literal" &&
        typeof member.literal.value === "string",
    );
  }
  if (node.type === "TSTypeReference" && node.typeName.type === "Identifier") {
    return localStringUnions.get(node.typeName.name) === true;
  }
  return false;
}

function groupByOwner(slots: readonly LifecycleSlot[]): readonly (readonly LifecycleSlot[])[] {
  return [...Map.groupBy(slots, ({ owner }) => owner).values()];
}

function lifecycleSlot(
  source: SourceCode,
  call: ESTree.CallExpression,
  localStringUnions: ReadonlyMap<string, boolean>,
): LifecycleSlot | null {
  if (call.optional || call.arguments.length > 1 || !reactHook(source, call.callee, "useState")) return null;
  const init = classifyInit(call, localStringUnions);
  if (init === null) return null;
  const declaration = parentOf(outerExpression(call));
  const statement = declaration === null ? null : parentOf(declaration);
  if (
    declaration?.type !== "VariableDeclarator" ||
    statement?.type !== "VariableDeclaration" ||
    statement.kind !== "const" ||
    declaration.id.type !== "ArrayPattern" ||
    declaration.id.elements.length !== 2
  ) {
    return null;
  }
  const [value, setter] = declaration.id.elements;
  if (value?.type !== "Identifier" || setter?.type !== "Identifier") return null;
  const owner = enclosingFunction(call);
  if (owner === null || parentOf(statement) !== owner.body) return null;
  const variables = source.getDeclaredVariables(declaration) as TsVariable[];
  const state = variables.find((variable) => variable.identifiers.includes(value));
  const update = variables.find((variable) => variable.identifiers.includes(setter));
  if (
    state === undefined ||
    update === undefined ||
    !stableValueBinding(state) ||
    !stableValueBinding(update) ||
    !state.references.some((reference) => reference.isRead() && !typeOnlyReference(reference))
  ) {
    return null;
  }
  return {
    owner,
    value,
    setter: update,
    kind: init.kind,
    initialStatusLiteral: init.initialStatusLiteral,
    unresolvedStatusTypeNode: init.unresolvedStatusTypeNode,
  };
}

interface InitClassification {
  readonly kind: SlotKind;
  readonly initialStatusLiteral: string | null;
  readonly unresolvedStatusTypeNode: Node | null;
}

type InitializerValue =
  | { readonly kind: "expression"; readonly node: Node }
  | { readonly kind: "implicit-undefined" };

function classifyInit(
  call: ESTree.CallExpression,
  localStringUnions: ReadonlyMap<string, boolean>,
): InitClassification | null {
  const [arg] = call.arguments;
  if (arg === undefined) {
    return { kind: "nullable", initialStatusLiteral: null, unresolvedStatusTypeNode: null };
  }
  if (arg.type === "SpreadElement") return null;
  const initValue = unwrapInitializerArgument(arg);
  if (initValue === null) return null;
  if (initValue.kind === "implicit-undefined") {
    return { kind: "nullable", initialStatusLiteral: null, unresolvedStatusTypeNode: null };
  }
  const unwrapped = initValue.node;
  if (unwrapped.type === "Identifier" && unwrapped.name === "undefined") {
    return { kind: "nullable", initialStatusLiteral: null, unresolvedStatusTypeNode: null };
  }
  if (unwrapped.type !== "Literal") return null;
  if (typeof unwrapped.value === "boolean") {
    return { kind: "boolean", initialStatusLiteral: null, unresolvedStatusTypeNode: null };
  }
  if (unwrapped.value === null) {
    return { kind: "nullable", initialStatusLiteral: null, unresolvedStatusTypeNode: null };
  }
  return typeof unwrapped.value === "string"
    ? classifyStatusInit(call, unwrapped.value, localStringUnions)
    : null;
}

function unwrapInitializerArgument(arg: ESTree.Expression): InitializerValue | null {
  const unwrapped = unwrapExpression(arg);
  if (unwrapped.type !== "ArrowFunctionExpression" && unwrapped.type !== "FunctionExpression") {
    return { kind: "expression", node: unwrapped };
  }
  if (unwrapped.async || unwrapped.generator || unwrapped.params.length !== 0 || unwrapped.body === null) {
    return null;
  }
  if (unwrapped.body.type !== "BlockStatement") {
    return { kind: "expression", node: unwrapExpression(unwrapped.body) };
  }
  const [first] = unwrapped.body.body;
  if (unwrapped.body.body.length !== 1 || first?.type !== "ReturnStatement") return null;
  if (first.argument === null) return { kind: "implicit-undefined" };
  return { kind: "expression", node: unwrapExpression(first.argument) };
}

function classifyStatusInit(
  call: ESTree.CallExpression,
  initialValue: string,
  localStringUnions: ReadonlyMap<string, boolean>,
): InitClassification | null {
  const typeArg = call.typeArguments?.params[0];
  if (typeArg === undefined) return null;
  if (isFiniteStringLiteralUnionNode(typeArg, localStringUnions)) {
    return { kind: "status", initialStatusLiteral: initialValue, unresolvedStatusTypeNode: null };
  }
  if (typeArg.type === "TSTypeReference") {
    return { kind: "status", initialStatusLiteral: initialValue, unresolvedStatusTypeNode: typeArg };
  }
  return null;
}

function resolveUnresolvedStatusSlots(
  slots: readonly LifecycleSlot[],
  tsrs: TsrsServices | null,
): readonly LifecycleSlot[] {
  const unresolved = slots.filter((slot) => slot.unresolvedStatusTypeNode !== null);
  if (unresolved.length === 0) return slots;
  if (tsrs === null) return slots.filter((slot) => slot.unresolvedStatusTypeNode === null);
  const verdict = tsrs.run((file) => {
    const native = nativeTypes(file);
    return unresolved.map((slot) => isFiniteStringUnionTsrsNode(native, slot.value));
  });
  if (verdict === null) return slots.filter((slot) => slot.unresolvedStatusTypeNode === null);
  const confirmed = new Set<LifecycleSlot>();
  for (const [index, slot] of unresolved.entries()) {
    if (verdict[index] === true) confirmed.add(slot);
  }
  return slots.filter((slot) => slot.unresolvedStatusTypeNode === null || confirmed.has(slot));
}

function isFiniteStringUnionTsrsNode(native: NativeTypes, node: Node): boolean {
  const tsNode = native.outerNode(node);
  if (tsNode === undefined) return false;
  const type: Type = native.checker.getTypeAtLocation(tsNode);
  const flags = native.sync.TypeFlags;
  if ((type.flags & (flags.Any | flags.Unknown | flags.Never)) !== 0) return false;
  const members = unionMembers(type);
  if (members.length < MIN_STATUS_UNION_MEMBERS) return false;
  return members.every((member) => member.isStringLiteralType() || (member.flags & flags.EnumLiteral) !== 0);
}

function recordAwait(awaitsByScope: Map<Owner, number[]>, node: Node): void {
  const owner = enclosingFunction(node);
  if (owner === null) return;
  const offsets = awaitsByScope.get(owner);
  if (offsets === undefined) {
    awaitsByScope.set(owner, [node.range[0]]);
  } else {
    offsets.push(node.range[0]);
  }
}

function findCoupledClusters(
  ownerSlots: readonly LifecycleSlot[],
  awaitsByScope: ReadonlyMap<Owner, readonly number[]>,
): readonly CoupledCluster[] {
  const { writesBySlot, writesBySite } = indexSlotWrites(ownerSlots, awaitsByScope);
  const chainCache = new Map<SlotWrite, readonly Node[] | null>();
  const adjacency = buildCoTransitionGraph(writesBySite, chainCache);
  const visited = new Set<LifecycleSlot>();
  const clusters: CoupledCluster[] = [];
  for (const start of ownerSlots) {
    if (visited.has(start) || !adjacency.has(start)) continue;
    const component = collectComponent(start, adjacency, visited);
    const transitions = countSharedScopes(component, writesBySite, chainCache);
    if (isLifecycleCluster(component, transitions, writesBySlot, writesBySite, chainCache)) {
      component.sort((left, right) => left.value.range[0] - right.value.range[0]);
      clusters.push({ slots: component, transitions });
    }
  }
  return clusters;
}

// An async handler that writes hooks before an `await` and again after it settles performs two
// transitions (start and settle), split at the first `await` after the scope's earliest slot write.
function indexSlotWrites(
  ownerSlots: readonly LifecycleSlot[],
  awaitsByScope: ReadonlyMap<Owner, readonly number[]>,
): {
  readonly writesBySlot: Map<LifecycleSlot, readonly SlotWrite[]>;
  readonly writesBySite: Map<string, SlotWrite[]>;
} {
  const rawBySlot = new Map<LifecycleSlot, readonly RawSlotWrite[]>();
  const earliestWriteEndByScope = new Map<Owner, number>();
  for (const slot of ownerSlots) {
    const rawWrites = collectRawSlotWrites(slot);
    rawBySlot.set(slot, rawWrites);
    for (const raw of rawWrites) {
      const end = raw.call.range[1];
      const previous = earliestWriteEndByScope.get(raw.scope);
      if (previous === undefined || end < previous) earliestWriteEndByScope.set(raw.scope, end);
    }
  }
  const splitAwaitByScope = new Map<Owner, number>();
  for (const [scope, earliestWriteEnd] of earliestWriteEndByScope) {
    const awaits = awaitsByScope.get(scope);
    if (awaits === undefined) continue;
    const split = findSplitAwait(awaits, earliestWriteEnd);
    if (split !== undefined) splitAwaitByScope.set(scope, split);
  }
  const writesBySlot = new Map<LifecycleSlot, readonly SlotWrite[]>();
  const writesBySite = new Map<string, SlotWrite[]>();
  for (const [slot, rawWrites] of rawBySlot) {
    const assigned = rawWrites.map((raw) => {
      const splitAwait = splitAwaitByScope.get(raw.scope);
      const settled = splitAwait !== undefined && raw.call.range[1] > splitAwait;
      return { ...raw, site: `${String(raw.scope.range[0])}:${settled ? "settled" : "started"}` };
    });
    writesBySlot.set(slot, assigned);
    for (const write of assigned) {
      const bucket = writesBySite.get(write.site) ?? [];
      bucket.push(write);
      writesBySite.set(write.site, bucket);
    }
  }
  return { writesBySlot, writesBySite };
}

function collectRawSlotWrites(slot: LifecycleSlot): readonly RawSlotWrite[] {
  const writes: RawSlotWrite[] = [];
  for (const reference of slot.setter.references) {
    if (typeOnlyReference(reference) || (reference.init === true && reference.isWrite() && !reference.isRead())) {
      continue;
    }
    const callee = outerExpression(reference.identifier);
    const call = parentOf(callee);
    if (call?.type !== "CallExpression" || call.optional || call.callee !== callee || call.arguments.length !== 1) {
      continue;
    }
    const argument = call.arguments[0];
    if (argument === undefined || argument.type === "SpreadElement") continue;
    const scope = enclosingFunction(call);
    if (scope === null) continue;
    const statusLiteral = slot.kind === "status" ? staticString(argument) : null;
    writes.push({
      slot,
      scope,
      call,
      polarity: classifyWritePolarity(slot.kind, argument),
      statusLiteral,
    });
  }
  return writes;
}

function findSplitAwait(awaits: readonly number[], earliestWriteEnd: number): number | undefined {
  let split: number | undefined;
  for (const offset of awaits) {
    if (offset >= earliestWriteEnd && (split === undefined || offset < split)) {
      split = offset;
    }
  }
  return split;
}

function classifyWritePolarity(kind: SlotKind, arg: ESTree.Expression): WritePolarity {
  const unwrapped = unwrapExpression(arg);
  switch (kind) {
    case "boolean":
      if (unwrapped.type === "Literal" && typeof unwrapped.value === "boolean") {
        return unwrapped.value ? "active" : "inactive";
      }
      return isBooleanToggle(unwrapped) ? "toggle" : "other";
    case "status":
      return staticString(unwrapped) !== null ? "active" : "other";
    case "nullable":
      if (
        (unwrapped.type === "Literal" && unwrapped.value === null) ||
        (unwrapped.type === "Identifier" && unwrapped.name === "undefined")
      ) {
        return "inactive";
      }
      return "active";
  }
}

function isBooleanToggle(updater: Node): boolean {
  if (updater.type !== "ArrowFunctionExpression" || updater.async || updater.params.length !== 1) return false;
  const [previous] = updater.params;
  if (previous?.type !== "Identifier" || updater.body.type === "BlockStatement") return false;
  const body = unwrapExpression(updater.body);
  if (body.type !== "UnaryExpression" || body.operator !== "!") return false;
  const operand = unwrapExpression(body.argument);
  return operand.type === "Identifier" && operand.name === previous.name;
}

function buildCoTransitionGraph(
  writesBySite: ReadonlyMap<string, readonly SlotWrite[]>,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): Map<LifecycleSlot, Set<LifecycleSlot>> {
  const adjacency = new Map<LifecycleSlot, Set<LifecycleSlot>>();
  for (const writes of writesBySite.values()) {
    if (writes.length < 2) continue;
    for (let leftIndex = 0; leftIndex < writes.length; leftIndex += 1) {
      const left = writes[leftIndex]!;
      for (let rightIndex = leftIndex + 1; rightIndex < writes.length; rightIndex += 1) {
        const right = writes[rightIndex]!;
        if (left.slot === right.slot || areMutuallyExclusive(left, right, chainCache)) continue;
        addUndirectedEdge(adjacency, left.slot, right.slot);
      }
    }
  }
  return adjacency;
}

function addUndirectedEdge(
  adjacency: Map<LifecycleSlot, Set<LifecycleSlot>>,
  left: LifecycleSlot,
  right: LifecycleSlot,
): void {
  const leftNeighbors = adjacency.get(left) ?? new Set<LifecycleSlot>();
  leftNeighbors.add(right);
  adjacency.set(left, leftNeighbors);
  const rightNeighbors = adjacency.get(right) ?? new Set<LifecycleSlot>();
  rightNeighbors.add(left);
  adjacency.set(right, rightNeighbors);
}

function collectComponent(
  start: LifecycleSlot,
  adjacency: ReadonlyMap<LifecycleSlot, ReadonlySet<LifecycleSlot>>,
  visited: Set<LifecycleSlot>,
): LifecycleSlot[] {
  const component: LifecycleSlot[] = [];
  const queue: LifecycleSlot[] = [start];
  visited.add(start);
  while (queue.length > 0) {
    const current = queue.pop()!;
    component.push(current);
    for (const next of adjacency.get(current) ?? []) {
      if (visited.has(next)) continue;
      visited.add(next);
      queue.push(next);
    }
  }
  return component;
}

function countSharedScopes(
  component: readonly LifecycleSlot[],
  writesBySite: ReadonlyMap<string, readonly SlotWrite[]>,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): number {
  const memberSet = new Set(component);
  let shared = 0;
  for (const writes of writesBySite.values()) {
    if (hasCoTransitionPair(writes, memberSet, chainCache)) shared += 1;
  }
  return shared;
}

function hasCoTransitionPair(
  writes: readonly SlotWrite[],
  memberSet: ReadonlySet<LifecycleSlot>,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): boolean {
  for (let leftIndex = 0; leftIndex < writes.length; leftIndex += 1) {
    const left = writes[leftIndex]!;
    if (!memberSet.has(left.slot)) continue;
    for (let rightIndex = leftIndex + 1; rightIndex < writes.length; rightIndex += 1) {
      const right = writes[rightIndex]!;
      if (left.slot === right.slot || !memberSet.has(right.slot)) continue;
      if (!areMutuallyExclusive(left, right, chainCache)) return true;
    }
  }
  return false;
}

function areMutuallyExclusive(
  left: SlotWrite,
  right: SlotWrite,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): boolean {
  if (left.scope !== right.scope || left.call === right.call) return false;
  const leftChain = cachedChainFromScope(left, chainCache);
  const rightChain = cachedChainFromScope(right, chainCache);
  if (leftChain === null || rightChain === null) return false;
  const lcaIndex = findNonLoopLcaIndex(leftChain, rightChain);
  if (lcaIndex === -1) return false;
  const lca = leftChain[lcaIndex]!;
  const leftChild = leftChain[lcaIndex + 1]!;
  const rightChild = rightChain[lcaIndex + 1]!;
  if (lca.type === "IfStatement" || lca.type === "ConditionalExpression") {
    return (
      (leftChild === lca.consequent && rightChild === lca.alternate) ||
      (leftChild === lca.alternate && rightChild === lca.consequent)
    );
  }
  if (lca.type === "SwitchStatement") {
    return areMutuallyExclusiveSwitchCases(lca, leftChain, rightChain, lcaIndex);
  }
  if (lca.type === "BlockStatement") {
    return areMutuallyExclusiveStatements(lca.body, leftChain, rightChain, lcaIndex);
  }
  if (lca.type === "SwitchCase") {
    return areMutuallyExclusiveStatements(lca.consequent, leftChain, rightChain, lcaIndex);
  }
  return false;
}

function cachedChainFromScope(
  write: SlotWrite,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): readonly Node[] | null {
  const cached = chainCache.get(write);
  if (cached !== undefined) return cached;
  const chain = ancestorChainFromScope(write.call, write.scope);
  chainCache.set(write, chain);
  return chain;
}

function ancestorChainFromScope(node: Node, scope: Owner): readonly Node[] | null {
  const reversed: Node[] = [];
  for (let current: Node | null = node; current !== null; current = parentOf(current)) {
    reversed.push(current);
    if (current === scope) return reversed.reverse();
  }
  return null;
}

function findNonLoopLcaIndex(leftChain: readonly Node[], rightChain: readonly Node[]): number {
  let lcaIndex = 0;
  while (
    lcaIndex + 1 < leftChain.length &&
    lcaIndex + 1 < rightChain.length &&
    leftChain[lcaIndex + 1] === rightChain[lcaIndex + 1]
  ) {
    lcaIndex += 1;
  }
  if (lcaIndex + 1 >= leftChain.length || lcaIndex + 1 >= rightChain.length) return -1;
  for (let idx = 1; idx <= lcaIndex; idx += 1) {
    if (isLoopStatement(leftChain[idx]!)) return -1;
  }
  return lcaIndex;
}

function areMutuallyExclusiveSwitchCases(
  switchNode: ESTree.SwitchStatement,
  leftChain: readonly Node[],
  rightChain: readonly Node[],
  lcaIndex: number,
): boolean {
  const leftChild = leftChain[lcaIndex + 1]!;
  const rightChild = rightChain[lcaIndex + 1]!;
  const leftIndex = switchNode.cases.findIndex((entry) => entry === leftChild);
  const rightIndex = switchNode.cases.findIndex((entry) => entry === rightChild);
  if (leftIndex === -1 || rightIndex === -1 || leftIndex === rightIndex) return false;
  const [earlierIndex, laterIndex, earlierChain] =
    leftIndex < rightIndex
      ? [leftIndex, rightIndex, leftChain]
      : [rightIndex, leftIndex, rightChain];
  if (earlierChain[lcaIndex + 2] === switchNode.cases[earlierIndex]!.test) return false;
  if (pathExitsBeforeFollowing(earlierChain, lcaIndex + 1, FULL_EXITS)) return true;
  for (let idx = earlierIndex + 1; idx < laterIndex; idx += 1) {
    if (statementsAlwaysExit(switchNode.cases[idx]!.consequent, FULL_EXITS)) {
      return true;
    }
  }
  return false;
}

function areMutuallyExclusiveStatements(
  statements: readonly ESTree.Statement[],
  leftChain: readonly Node[],
  rightChain: readonly Node[],
  lcaIndex: number,
): boolean {
  const leftChild = leftChain[lcaIndex + 1]!;
  const rightChild = rightChain[lcaIndex + 1]!;
  const leftIndex = statements.findIndex((entry) => entry === leftChild);
  const rightIndex = statements.findIndex((entry) => entry === rightChild);
  if (leftIndex === -1 || rightIndex === -1 || leftIndex === rightIndex) return false;
  const [earlierIndex, laterIndex, earlierChain] =
    leftIndex < rightIndex
      ? [leftIndex, rightIndex, leftChain]
      : [rightIndex, leftIndex, rightChain];
  for (let idx = earlierIndex + 1; idx < laterIndex; idx += 1) {
    if (statementAlwaysExits(statements[idx]!, FULL_EXITS)) return true;
  }
  return pathExitsBeforeFollowing(earlierChain, lcaIndex + 1, FULL_EXITS);
}

function pathExitsBeforeFollowing(
  chain: readonly Node[],
  startIndex: number,
  initialCaps: ExitCapabilities,
): boolean {
  let caps = initialCaps;
  for (let idx = startIndex; idx < chain.length - 1; idx += 1) {
    const node = chain[idx]!;
    const next = chain[idx + 1]!;
    if (nodeExitsAfterChild(node, next, caps)) return true;
    if (finalizerMayBypassChild(node, next, caps)) return false;
    caps = narrowExitCapabilities(node, next, caps);
  }
  return false;
}

function finalizerMayBypassChild(node: Node, child: Node, caps: ExitCapabilities): boolean {
  if (
    node.type !== "TryStatement" ||
    (child !== node.block && child !== node.handler) ||
    node.finalizer === null
  ) {
    return false;
  }
  return finalizerMayBypass(node.finalizer, caps);
}

function finalizerMayBypass(finalizer: ESTree.BlockStatement, caps: ExitCapabilities): boolean {
  return (
    (!caps.allowThrow && finalizer.body.length > 0) || statementMayDisallowedJump(finalizer, caps)
  );
}

function nodeExitsAfterChild(node: Node, child: Node, caps: ExitCapabilities): boolean {
  if (
    caps.allowThrow &&
    (node.type === "ReturnStatement" ||
      node.type === "ThrowStatement" ||
      (node.type === "IfStatement" && child === node.test && statementAlwaysExits(node, caps)))
  ) {
    return true;
  }
  if (
    node.type === "TryStatement" &&
    (child === node.block || child === node.handler) &&
    node.finalizer !== null
  ) {
    return statementAlwaysExits(node.finalizer, caps);
  }
  if (node.type === "BlockStatement") {
    return hasExitingFollowingStatement(node.body, child, caps);
  }
  if (node.type === "SwitchCase") {
    return hasExitingFollowingStatement(node.consequent, child, caps);
  }
  return false;
}

function hasExitingFollowingStatement(
  statements: readonly ESTree.Statement[],
  child: Node,
  caps: ExitCapabilities,
): boolean {
  if (!caps.allowThrow) return false;
  const pos = statements.findIndex((entry) => entry === child);
  if (pos === -1 || statementMayDisallowedJump(statements[pos]!, caps)) return false;
  return statementsAlwaysExit(statements.slice(pos + 1), caps);
}

function statementsAlwaysExit(
  statements: readonly ESTree.Statement[],
  caps: ExitCapabilities,
): boolean {
  for (const stmt of statements) {
    if (statementAlwaysExits(stmt, caps)) return true;
    if (!caps.allowThrow || statementMayDisallowedJump(stmt, caps)) return false;
  }
  return false;
}

function narrowExitCapabilities(node: Node, child: Node, caps: ExitCapabilities): ExitCapabilities {
  if (isLoopStatement(node)) {
    return { ...caps, allowBreak: false, allowContinue: false };
  }
  if (node.type === "SwitchStatement") {
    return { ...caps, allowBreak: false };
  }
  if (
    node.type === "TryStatement" &&
    child === node.block &&
    node.handler !== null &&
    !statementAlwaysExits(node.handler.body, caps)
  ) {
    return { ...caps, allowThrow: false };
  }
  return caps;
}

function statementAlwaysExits(node: Node, caps: ExitCapabilities): boolean {
  switch (node.type) {
    case "ReturnStatement":
      return caps.allowThrow || node.argument === null;
    case "ThrowStatement":
      return caps.allowThrow;
    case "BreakStatement":
      return caps.allowBreak && node.label === null;
    case "ContinueStatement":
      return caps.allowContinue && node.label === null;
    case "BlockStatement":
      return statementsAlwaysExit(node.body, caps);
    case "IfStatement":
      return (
        caps.allowThrow &&
        node.alternate !== null &&
        statementAlwaysExits(node.consequent, caps) &&
        statementAlwaysExits(node.alternate, caps)
      );
    case "TryStatement":
      return tryAlwaysExits(node, caps);
    case "SwitchStatement":
      return caps.allowThrow && switchAlwaysExits(node, caps);
    default:
      return false;
  }
}

function tryAlwaysExits(node: ESTree.TryStatement, caps: ExitCapabilities): boolean {
  if (node.finalizer !== null) {
    if (statementAlwaysExits(node.finalizer, caps)) return true;
    if (finalizerMayBypass(node.finalizer, caps)) return false;
  }
  if (node.handler === null) return statementAlwaysExits(node.block, caps);
  return (
    statementAlwaysExits(node.block, { ...caps, allowThrow: true }) &&
    statementAlwaysExits(node.handler.body, caps)
  );
}

function switchAlwaysExits(switchNode: ESTree.SwitchStatement, caps: ExitCapabilities): boolean {
  if (!switchNode.cases.some((entry) => entry.test === null)) return false;
  const switchCaps: ExitCapabilities = { ...caps, allowBreak: false };
  let nextCaseExits = false;
  for (let idx = switchNode.cases.length - 1; idx >= 0; idx -= 1) {
    nextCaseExits = switchCaseAlwaysExits(switchNode.cases[idx]!, switchCaps, nextCaseExits);
    if (!nextCaseExits) return false;
  }
  return true;
}

function switchCaseAlwaysExits(
  switchCase: ESTree.SwitchCase,
  switchCaps: ExitCapabilities,
  nextCaseExits: boolean,
): boolean {
  for (const stmt of switchCase.consequent) {
    if (statementAlwaysExits(stmt, switchCaps)) return true;
    if (!switchCaps.allowThrow || statementMayDisallowedJump(stmt, switchCaps)) return false;
  }
  return nextCaseExits;
}

function statementMayDisallowedJump(node: Node, caps: ExitCapabilities): boolean {
  if (node.type === "BreakStatement") return node.label !== null || !caps.allowBreak;
  if (node.type === "ContinueStatement") return node.label !== null || !caps.allowContinue;
  if (node.type === "ThrowStatement") return !caps.allowThrow;
  const body = loopBody(node);
  if (body !== null) {
    return statementMayDisallowedJump(body, {
      ...caps,
      allowBreak: true,
      allowContinue: true,
    });
  }
  return compoundStatementMayDisallowedJump(node, caps);
}

function compoundStatementMayDisallowedJump(node: Node, caps: ExitCapabilities): boolean {
  switch (node.type) {
    case "BlockStatement":
      return node.body.some((stmt) => statementMayDisallowedJump(stmt, caps));
    case "IfStatement":
      return (
        statementMayDisallowedJump(node.consequent, caps) ||
        (node.alternate !== null && statementMayDisallowedJump(node.alternate, caps))
      );
    case "TryStatement":
      return tryMayDisallowedJump(node, caps);
    case "LabeledStatement":
      return statementMayDisallowedJump(node.body, caps);
    case "SwitchStatement": {
      const innerCaps: ExitCapabilities = { ...caps, allowBreak: true };
      return node.cases.some((entry) =>
        entry.consequent.some((stmt) => statementMayDisallowedJump(stmt, innerCaps)),
      );
    }
    default:
      return false;
  }
}

function tryMayDisallowedJump(node: ESTree.TryStatement, caps: ExitCapabilities): boolean {
  const blockCaps = node.handler !== null ? { ...caps, allowThrow: true } : caps;
  return (
    statementMayDisallowedJump(node.block, blockCaps) ||
    (node.handler !== null && statementMayDisallowedJump(node.handler.body, caps)) ||
    (node.finalizer !== null && statementMayDisallowedJump(node.finalizer, caps))
  );
}

function loopBody(node: Node): Node | null {
  switch (node.type) {
    case "ForStatement":
    case "ForInStatement":
    case "ForOfStatement":
    case "WhileStatement":
    case "DoWhileStatement":
      return node.body;
    default:
      return null;
  }
}

function isLoopStatement(node: Node): boolean {
  return loopBody(node) !== null;
}

function isLifecycleCluster(
  component: readonly LifecycleSlot[],
  transitions: number,
  writesBySlot: ReadonlyMap<LifecycleSlot, readonly SlotWrite[]>,
  writesBySite: ReadonlyMap<string, readonly SlotWrite[]>,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): boolean {
  if (
    component.length < MIN_CLUSTER_SIZE ||
    transitions < MIN_TRANSITION_SITES ||
    !hasActiveDiscriminator(component, writesBySite, chainCache)
  ) {
    return false;
  }

  if (component.length >= LARGE_CLUSTER_SIZE) {
    const togglingCount = component.filter((slot) =>
      hasContrastingWrites(slot, writesBySlot.get(slot) ?? []),
    ).length;
    return togglingCount >= 2;
  }

  // 2-slot cluster: require one boolean or finite-union status hook paired with one nullable payload hook,
  // with both hooks toggling across shared transitions.
  const hasNullable = component.some((slot) => slot.kind === "nullable");
  if (!hasNullable) return false;
  return component.every((slot) => hasContrastingWrites(slot, writesBySlot.get(slot) ?? []));
}

function hasActiveDiscriminator(
  component: readonly LifecycleSlot[],
  writesBySite: ReadonlyMap<string, readonly SlotWrite[]>,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): boolean {
  const memberSet = new Set(component);
  return component.some(
    (slot) =>
      isDiscriminatorSlot(slot) &&
      countSharedScopesForSlot(slot, memberSet, writesBySite, chainCache) >= MIN_TRANSITION_SITES,
  );
}

function isDiscriminatorSlot(slot: LifecycleSlot): boolean {
  return slot.kind === "boolean" || slot.kind === "status";
}

function countSharedScopesForSlot(
  target: LifecycleSlot,
  memberSet: ReadonlySet<LifecycleSlot>,
  writesBySite: ReadonlyMap<string, readonly SlotWrite[]>,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): number {
  let shared = 0;
  for (const writes of writesBySite.values()) {
    if (hasCoTransitionPairForSlot(target, writes, memberSet, chainCache)) shared += 1;
  }
  return shared;
}

function hasCoTransitionPairForSlot(
  target: LifecycleSlot,
  writes: readonly SlotWrite[],
  memberSet: ReadonlySet<LifecycleSlot>,
  chainCache: Map<SlotWrite, readonly Node[] | null>,
): boolean {
  for (const left of writes) {
    if (left.slot !== target) continue;
    for (const right of writes) {
      if (right.slot === target || !memberSet.has(right.slot)) continue;
      if (!areMutuallyExclusive(left, right, chainCache)) return true;
    }
  }
  return false;
}

function hasContrastingWrites(slot: LifecycleSlot, writes: readonly SlotWrite[]): boolean {
  if (slot.kind === "status") {
    const values = new Set<string>();
    if (slot.initialStatusLiteral !== null) values.add(slot.initialStatusLiteral);
    for (const write of writes) {
      if (write.statusLiteral !== null) values.add(write.statusLiteral);
      if (values.size >= MIN_STATUS_UNION_MEMBERS) return true;
    }
    return false;
  }
  let sawActive = false;
  let sawInactive = false;
  for (const write of writes) {
    if (write.polarity === "toggle") return true;
    if (write.polarity === "active") sawActive = true;
    else if (write.polarity === "inactive") sawInactive = true;
    if (sawActive && sawInactive) return true;
  }
  return false;
}
