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

interface SlotWrite {
  readonly slot: LifecycleSlot;
  readonly site: string;
  readonly polarity: WritePolarity;
  readonly statusLiteral: string | null;
}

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
    const firstAwaits = new Map<Owner, number>();
    const localStringUnions = new Map<string, boolean>();
    return {
      before() {
        tsrs = null;
        slots.length = 0;
        firstAwaits.clear();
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
        recordFirstAwait(firstAwaits, node);
      },
      ForOfStatement(node: Node) {
        if (node.type === "ForOfStatement" && node.await) recordFirstAwait(firstAwaits, node);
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
          for (const cluster of findCoupledClusters(ownerSlots, firstAwaits)) {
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
  const byOwner = new Map<Owner, LifecycleSlot[]>();
  for (const slot of slots) {
    const group = byOwner.get(slot.owner) ?? [];
    group.push(slot);
    byOwner.set(slot.owner, group);
  }
  return [...byOwner.values()];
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

function classifyInit(
  call: ESTree.CallExpression,
  localStringUnions: ReadonlyMap<string, boolean>,
): InitClassification | null {
  const [arg] = call.arguments;
  if (arg === undefined) {
    return { kind: "nullable", initialStatusLiteral: null, unresolvedStatusTypeNode: null };
  }
  if (arg.type === "SpreadElement") return null;
  const unwrapped = unwrapExpression(arg);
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

function recordFirstAwait(firstAwaits: Map<Owner, number>, node: Node): void {
  const owner = enclosingFunction(node);
  if (owner === null) return;
  const start = node.range[0];
  const previous = firstAwaits.get(owner);
  if (previous === undefined || start < previous) firstAwaits.set(owner, start);
}

function findCoupledClusters(
  ownerSlots: readonly LifecycleSlot[],
  firstAwaits: ReadonlyMap<Owner, number>,
): readonly CoupledCluster[] {
  const writesBySlot = new Map<LifecycleSlot, readonly SlotWrite[]>();
  const slotsByScope = new Map<string, Set<LifecycleSlot>>();
  for (const slot of ownerSlots) {
    const writes = collectSlotWrites(slot, firstAwaits);
    writesBySlot.set(slot, writes);
    for (const write of writes) {
      const bucket = slotsByScope.get(write.site) ?? new Set<LifecycleSlot>();
      bucket.add(slot);
      slotsByScope.set(write.site, bucket);
    }
  }
  const adjacency = buildCoTransitionGraph(slotsByScope);
  const visited = new Set<LifecycleSlot>();
  const clusters: CoupledCluster[] = [];
  for (const start of ownerSlots) {
    if (visited.has(start) || !adjacency.has(start)) continue;
    const component = collectComponent(start, adjacency, visited);
    const transitions = countSharedScopes(component, slotsByScope);
    if (isLifecycleCluster(component, transitions, writesBySlot)) {
      component.sort((left, right) => left.value.range[0] - right.value.range[0]);
      clusters.push({ slots: component, transitions });
    }
  }
  return clusters;
}

// An async handler that writes the hooks before its first `await` and again after it settles performs two
// transitions (start and settle), so each half is its own transition site.
function collectSlotWrites(slot: LifecycleSlot, firstAwaits: ReadonlyMap<Owner, number>): readonly SlotWrite[] {
  const writes: SlotWrite[] = [];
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
    const firstAwait = firstAwaits.get(scope);
    const settled = firstAwait !== undefined && call.range[1] > firstAwait;
    writes.push({
      slot,
      site: `${String(scope.range[0])}:${settled ? "settled" : "started"}`,
      polarity: classifyWritePolarity(slot.kind, argument),
      statusLiteral,
    });
  }
  return writes;
}

function classifyWritePolarity(kind: SlotKind, arg: ESTree.Expression): WritePolarity {
  const unwrapped = unwrapExpression(arg);
  if (kind === "boolean") {
    if (unwrapped.type === "Literal" && typeof unwrapped.value === "boolean") {
      return unwrapped.value ? "active" : "inactive";
    }
    return isBooleanToggle(unwrapped) ? "toggle" : "other";
  }
  if (kind === "status") {
    return staticString(unwrapped) !== null ? "active" : "other";
  }
  if (
    (unwrapped.type === "Literal" && unwrapped.value === null) ||
    (unwrapped.type === "Identifier" && unwrapped.name === "undefined")
  ) {
    return "inactive";
  }
  return "active";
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
  slotsByScope: ReadonlyMap<string, ReadonlySet<LifecycleSlot>>,
): Map<LifecycleSlot, Set<LifecycleSlot>> {
  const adjacency = new Map<LifecycleSlot, Set<LifecycleSlot>>();
  for (const bucket of slotsByScope.values()) {
    if (bucket.size < 2) continue;
    for (const left of bucket) {
      const neighbors = adjacency.get(left) ?? new Set<LifecycleSlot>();
      for (const right of bucket) {
        if (left !== right) neighbors.add(right);
      }
      adjacency.set(left, neighbors);
    }
  }
  return adjacency;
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
  slotsByScope: ReadonlyMap<string, ReadonlySet<LifecycleSlot>>,
): number {
  const memberSet = new Set(component);
  let shared = 0;
  for (const bucket of slotsByScope.values()) {
    let overlap = 0;
    for (const slot of bucket) {
      if (memberSet.has(slot)) overlap += 1;
    }
    if (overlap >= 2) shared += 1;
  }
  return shared;
}

function isLifecycleCluster(
  component: readonly LifecycleSlot[],
  transitions: number,
  writesBySlot: ReadonlyMap<LifecycleSlot, readonly SlotWrite[]>,
): boolean {
  if (component.length < MIN_CLUSTER_SIZE || transitions < MIN_TRANSITION_SITES) return false;
  const hasDiscriminator = component.some((slot) => slot.kind === "boolean" || slot.kind === "status");
  if (!hasDiscriminator) return false;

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
