/** @fileoverview prefer-react-state-machine — report coupled boolean/nullable useState lifecycle clusters. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { importsReactValue, reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction, stableValueBinding, typeOnlyReference } from "../utils/stable-value-binding.js";

const NAME = "prefer-react-state-machine";
const MAX_SOURCE_LENGTH = 200_000;
const MIN_CLUSTER_SIZE = 3;
const MIN_TRANSITION_SITES = 2;

type Owner = ESTree.ArrowFunctionExpression | ESTree.Function;
type SlotKind = "boolean" | "nullable";
type WritePolarity = "active" | "inactive" | "other";

interface LifecycleSlot {
  readonly owner: Owner;
  readonly value: Identifier;
  readonly setter: TsVariable;
  readonly kind: SlotKind;
}

interface SlotWrite {
  readonly slot: LifecycleSlot;
  readonly scope: Owner;
  readonly polarity: WritePolarity;
}

interface CoupledCluster {
  readonly slots: readonly LifecycleSlot[];
  readonly transitions: number;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Model coupled boolean and nullable useState lifecycle hooks as one discriminated state union.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      preferReactStateMachine:
        "Coupled lifecycle state hooks (`{{fields}}`) are updated together across {{transitions}} transitions. Replace them with one discriminated state union (or `useReducer`) so illegal combinations are unrepresentable.",
    },
  },
  createOnce(context) {
    const slots: LifecycleSlot[] = [];
    return {
      before() {
        slots.length = 0;
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return (
          source.text.length <= MAX_SOURCE_LENGTH &&
          !isTestFile(file) &&
          !isGeneratedFile(file, source.text) &&
          importsReactValue(source)
        );
      },
      CallExpression(node: Node) {
        if (node.type !== "CallExpression") return;
        const slot = lifecycleSlot(context.sourceCode, node);
        if (slot !== null) slots.push(slot);
      },
      "Program:exit"() {
        if (slots.length < MIN_CLUSTER_SIZE) return;
        for (const ownerSlots of groupByOwner(slots)) {
          if (ownerSlots.length < MIN_CLUSTER_SIZE) continue;
          for (const cluster of findCoupledClusters(ownerSlots)) {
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

function groupByOwner(slots: readonly LifecycleSlot[]): readonly (readonly LifecycleSlot[])[] {
  const byOwner = new Map<Owner, LifecycleSlot[]>();
  for (const slot of slots) {
    const group = byOwner.get(slot.owner) ?? [];
    group.push(slot);
    byOwner.set(slot.owner, group);
  }
  return [...byOwner.values()];
}

function lifecycleSlot(source: SourceCode, call: ESTree.CallExpression): LifecycleSlot | null {
  if (call.optional || call.arguments.length > 1 || !reactHook(source, call.callee, "useState")) return null;
  const kind = classifyInit(call);
  if (kind === null) return null;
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
  return { owner, value, setter: update, kind };
}

function classifyInit(call: ESTree.CallExpression): SlotKind | null {
  if (call.arguments.length === 0) return "nullable";
  const arg = call.arguments[0];
  if (arg === undefined || arg.type === "SpreadElement") return null;
  const unwrapped = unwrapExpression(arg);
  if (unwrapped.type === "Literal") {
    if (typeof unwrapped.value === "boolean") return "boolean";
    if (unwrapped.value === null) return "nullable";
  }
  if (unwrapped.type === "Identifier" && unwrapped.name === "undefined") return "nullable";
  return null;
}

function findCoupledClusters(ownerSlots: readonly LifecycleSlot[]): readonly CoupledCluster[] {
  const writesBySlot = new Map<LifecycleSlot, readonly SlotWrite[]>();
  const slotsByScope = new Map<Owner, Set<LifecycleSlot>>();
  for (const slot of ownerSlots) {
    const writes = collectSlotWrites(slot);
    writesBySlot.set(slot, writes);
    for (const write of writes) {
      const bucket = slotsByScope.get(write.scope) ?? new Set<LifecycleSlot>();
      bucket.add(slot);
      slotsByScope.set(write.scope, bucket);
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

function collectSlotWrites(slot: LifecycleSlot): readonly SlotWrite[] {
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
    writes.push({ slot, scope, polarity: classifyWritePolarity(slot.kind, argument) });
  }
  return writes;
}

function classifyWritePolarity(kind: SlotKind, arg: ESTree.Expression): WritePolarity {
  const unwrapped = unwrapExpression(arg);
  if (kind === "boolean") {
    return unwrapped.type === "Literal" && typeof unwrapped.value === "boolean"
      ? unwrapped.value
        ? "active"
        : "inactive"
      : "other";
  }
  if (
    (unwrapped.type === "Literal" && unwrapped.value === null) ||
    (unwrapped.type === "Identifier" && unwrapped.name === "undefined")
  ) {
    return "inactive";
  }
  return "active";
}

function buildCoTransitionGraph(
  slotsByScope: ReadonlyMap<Owner, ReadonlySet<LifecycleSlot>>,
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
  slotsByScope: ReadonlyMap<Owner, ReadonlySet<LifecycleSlot>>,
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
  if (
    component.length < MIN_CLUSTER_SIZE ||
    transitions < MIN_TRANSITION_SITES ||
    !component.some((slot) => slot.kind === "boolean")
  ) {
    return false;
  }
  const togglingCount = component.filter((slot) => hasContrastingWrites(writesBySlot.get(slot) ?? [])).length;
  return togglingCount >= 2;
}

function hasContrastingWrites(writes: readonly SlotWrite[]): boolean {
  let sawActive = false;
  let sawInactive = false;
  for (const write of writes) {
    if (write.polarity === "active") sawActive = true;
    else if (write.polarity === "inactive") sawInactive = true;
    if (sawActive && sawInactive) return true;
  }
  return false;
}
