/** @fileoverview _module-mock-members — match Vitest mocks to the module members they replace. */

import type { ESTree, Node, SourceCode } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { isPresent } from "../utils/is-present.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { IDENTIFIER_NAME } from "../utils/syntax-kinds.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

export const MOCK_CONFIGURATION = /^mock(?:ReturnValue|ResolvedValue|RejectedValue|Implementation)(?:Once)?$/u;
const MOCK_METHOD = /^(?:mock[A-Z]|withImplementation$)/u;
const MOCK_STATE: ReadonlySet<string> = new Set([
  "calls", "contexts", "instances", "invocationCallOrder", "lastCall", "results", "settledResults",
]);

export interface ModuleMember {
  readonly spec: string;
  readonly type: string;
  readonly query: boolean;
  /** Named by a factory property itself rather than through a result or an enclosing object. */
  readonly direct: boolean;
  /** Reached through a mock that itself stands for several members. */
  readonly ambiguous: boolean;
}

/** A position inside the value a variable declarator creates, shared by its declaration and every reference to it. */
interface Slot { readonly root: Node; readonly path: readonly string[] }
interface Replacement extends Slot { readonly member: ModuleMember }

interface Configuration { readonly call: ESTree.CallExpression; readonly slot: Slot }

/** A use the resolver cannot trace, so the mock has no single contract. */
const UNTRACED: ModuleMember = { spec: "", type: "", query: false, direct: false, ambiguous: true };

/** Statements and values of one test file that decide which member a mock replaces. */
export interface MockUses {
  readonly configurations: ESTree.CallExpression[];
  readonly writes: Node[];
  readonly declarators: ESTree.VariableDeclarator[];
}

interface Members {
  readonly source: SourceCode;
  /** Positions assigned after their declaration, such as `mocks.load = other`. */
  readonly written: readonly Slot[];
  /** Mocks written inside a factory or configured result. */
  readonly nested: Map<Node, ModuleMember>;
  readonly replacements: Replacement[];
  /** Reference expressions already traced to a member. */
  readonly traced: Set<Node>;
}

/** The configuration call chained onto a mock expression, such as `mock.mockReturnValue(1)`. */
export function mockConfiguration(node: Node): ESTree.CallExpression | null {
  const expression = outerExpression(node);
  const member = parentOf(expression);
  if (member?.type !== "MemberExpression" || member.object !== expression ||
      !MOCK_CONFIGURATION.test(getPropertyName(member) ?? "")) return null;
  const invocation = parentOf(member);
  return invocation?.type === "CallExpression" && invocation.callee === member ? invocation : null;
}

/** Resolve mocks to the single module member they replace, following factories and configured results. */
export function moduleMockMembers(source: SourceCode, uses: MockUses): (mock: Node, chain: Node) => ModuleMember | null {
  const members = factoryMembers(source, uses.writes.flatMap((write) => writtenSlots(source, write)));
  const configurations = uses.configurations.flatMap((call) => {
    const slot = referencedSlot(source, configuredRoot(source, call));
    return slot === null ? [] : [{ call, slot }];
  });
  const resolved = new Map<Configuration, ModuleMember>();
  bindConfigurations(members, configurations, resolved);
  for (const declarator of uses.declarators) {
    for (const slot of untracedSlots(members, declarator)) members.replacements.push({ ...slot, member: UNTRACED });
  }
  bindConfigurations(members, configurations, resolved);
  return (mock, chain) => {
    const slot = declaredSlot(source, chain);
    const member = (slot === null ? null : directMember(members, slot)) ?? members.nested.get(mock) ?? (slot === null ? null : replacedMember(members, slot));
    return member === null || member.ambiguous ? null : member;
  };
}

function factoryMembers(source: SourceCode, written: readonly Slot[]): Members {
  const members: Members = { source, written, nested: new Map(), replacements: [], traced: new Set() };
  for (const statement of source.ast.body) {
    const call = statement.type === "ExpressionStatement" ? statement.expression : null;
    if (call?.type !== "CallExpression" || testVitestMockMethod(source, call) !== "mock") continue;
    const [specifier, factory] = call.arguments;
    const replacement = factoryResult(factory);
    if (replacement === null || specifier?.type !== "Literal" || typeof specifier.value !== "string") continue;
    const spec = specifier.value;
    bind(members, replacement, { spec, type: `typeof import(${JSON.stringify(spec)})`, query: true, direct: true, ambiguous: false });
  }
  return members;
}

/**
 * Bind configured results until nothing changes. A configuration only moves from unresolved to one member to
 * ambiguous, so the outcome does not depend on statement order.
 */
function bindConfigurations(
  members: Members, configurations: readonly Configuration[], resolved: Map<Configuration, ModuleMember>,
): void {
  for (let changed = true; changed;) {
    changed = false;
    for (const configuration of configurations) {
      const previous = resolved.get(configuration);
      const member = previous?.ambiguous === true ? null : replacedMember(members, configuration.slot);
      if (member === null || (member.type === previous?.type && !member.ambiguous)) continue;
      const next = previous === undefined ? member : { ...member, ambiguous: true };
      resolved.set(configuration, next);
      bindConfiguration(members, configuration.call, next);
      changed = true;
    }
  }
}

function factoryResult(factory: Node | undefined): Node | null {
  if ((factory?.type !== "ArrowFunctionExpression" && factory?.type !== "FunctionExpression") ||
      isPresent(factory.returnType) || factory.body === null) return null;
  if (factory.body.type !== "BlockStatement") return factory.body;
  const last = factory.body.body.at(-1);
  return last?.type === "ReturnStatement" ? last.argument : null;
}

/** Record that a value stands in for a module member. */
function bind(members: Members, value: Node, member: ModuleMember): void {
  const node = mockedValue(members.source, value);
  switch (node.type) {
    case "ObjectExpression":
      for (const property of node.properties) {
        if (property.type !== "Property") continue;
        const name = property.computed ? null : propertyKey(property);
        if (name !== null && IDENTIFIER_NAME.test(name)) bind(members, property.value, memberOf(member, name));
      }
      return;
    case "ArrowFunctionExpression":
      bindArrow(members, node, member);
      return;
    case "Identifier":
    case "MemberExpression": {
      const slot = referencedSlot(members.source, node);
      if (slot === null) return;
      members.traced.add(node);
      members.replacements.push({ ...slot, member });
      return;
    }
    case "CallExpression":
      bindCall(members, node, member);
      return;
    default:
  }
}

/** An object an arrow returns, directly or through `Promise.resolve`, names its members like a factory does. */
function bindArrow(members: Members, arrow: ESTree.ArrowFunctionExpression, member: ModuleMember): void {
  if (arrow.body.type === "BlockStatement") return;
  const body = unwrapExpression(arrow.body);
  const [resolved] = body.type === "CallExpression" && isGlobalCall(members.source, body, "Promise", "resolve")
    ? body.arguments : [body];
  const direct = member.direct && resolved !== undefined && unwrapExpression(resolved).type === "ObjectExpression";
  const result = resultOf(member);
  bind(members, body, { ...(arrow.async ? awaited(result) : result), direct });
}

function bindCall(members: Members, call: ESTree.CallExpression, member: ModuleMember): void {
  const [first] = call.arguments;
  if (isAssignedObject(members.source, call)) {
    for (const argument of call.arguments) bind(members, argument, { ...member, direct: false });
  } else if (isGlobalCall(members.source, call, "Promise", "resolve")) {
    if (first !== undefined) bind(members, first, awaited(member));
  } else if (testVitestMockMethod(members.source, call) === "fn") {
    const previous = members.nested.get(call);
    const conflict = previous !== undefined && (previous.ambiguous || previous.type !== member.type);
    members.nested.set(call, conflict ? { ...member, ambiguous: true } : member);
    if (first !== undefined) bind(members, first, { ...member, direct: false });
  } else if (call.callee.type === "MemberExpression" && MOCK_CONFIGURATION.test(getPropertyName(call.callee) ?? "")) {
    bindConfiguration(members, call, member);
    bind(members, call.callee.object, member);
  }
}

function bindConfiguration(members: Members, call: ESTree.CallExpression, mock: ModuleMember): void {
  const member = { ...mock, direct: false };
  const [value] = call.arguments;
  if (value === undefined || call.callee.type !== "MemberExpression") return;
  switch (getPropertyName(call.callee)?.replace(/Once$/u, "")) {
    case "mockImplementation":
      bind(members, value, member);
      return;
    case "mockReturnValue":
      bind(members, value, resultOf(member));
      return;
    case "mockResolvedValue":
      bind(members, value, awaited(resultOf(member)));
      return;
    default:
  }
}

/** Remove erased wrappers and `vi.mocked`, which returns its argument. */
function mockedValue(source: SourceCode, node: Node): Node {
  const expression = unwrapExpression(node);
  const [argument] = expression.type === "CallExpression" && testVitestMockMethod(source, expression) === "mocked"
    ? expression.arguments : [];
  return argument === undefined ? expression : mockedValue(source, argument);
}

function configuredRoot(source: SourceCode, call: Node): Node {
  let current = unwrapExpression(call);
  while (current.type === "CallExpression" && current.callee.type === "MemberExpression" &&
    MOCK_CONFIGURATION.test(getPropertyName(current.callee) ?? "")) current = mockedValue(source, current.callee.object);
  return current;
}

function memberOf(member: ModuleMember, name: string): ModuleMember {
  return { ...member, type: member.query ? `${member.type}.${name}` : `${member.type}[${JSON.stringify(name)}]` };
}

function resultOf(member: ModuleMember): ModuleMember {
  return { ...member, type: `ReturnType<${member.type}>`, query: false };
}

function awaited(member: ModuleMember): ModuleMember {
  return /^Awaited<.*>$/u.test(member.type) ? member : { ...member, type: `Awaited<${member.type}>`, query: false };
}

function contains(outer: Slot, inner: Slot): boolean {
  return outer.root === inner.root && outer.path.every((name, index) => inner.path[index] === name);
}

/** The member whose factory property names exactly this mock. Later writes do not change what it replaces. */
function directMember(members: Members, slot: Slot): ModuleMember | null {
  const matches = members.replacements.filter((replacement) => replacement.member.direct &&
    replacement.path.length === slot.path.length && contains(replacement, slot));
  const first = matches[0]?.member;
  return first === undefined ? null : { ...first, ambiguous: matches.some(({ member }) => member.type !== first.type) };
}

function replacedMember(members: Members, slot: Slot): ModuleMember | null {
  const written = members.written.some((write) => contains(write, slot));
  const direct = directMember(members, slot);
  if (direct !== null) return { ...direct, ambiguous: direct.ambiguous || written };
  const candidates = members.replacements.filter((replacement) => contains(replacement, slot)).map(({ path, member }) => {
    const rest = slot.path.slice(path.length);
    return { ...rest.reduce(memberOf, member), ambiguous: member.ambiguous || !rest.every((name) => IDENTIFIER_NAME.test(name)) };
  });
  const [first] = candidates;
  return first === undefined ? null : {
    ...first, ambiguous: written || candidates.some((member) => member.ambiguous || member.type !== first.type),
  };
}

/** Positions of a declared value that a reference passes to somewhere this resolver does not follow. */
function untracedSlots(members: Members, declarator: ESTree.VariableDeclarator): readonly Slot[] {
  const { source } = members;
  if (!isTracedDeclarator(source, declarator)) return [{ root: declarator, path: [] }];
  return declaredNames(declarator.id).flatMap((name) => {
    const references = findVariable(source.getScope(name), name.name)?.references ?? [];
    return references.flatMap((reference) => {
      if (!reference.isRead()) return [];
      const value = mockReference(reference.identifier);
      if (isTracedUse(members, value)) return [];
      return referencedSlot(source, value) ?? [];
    });
  });
}

function declaredNames(pattern: Node): readonly ESTree.BindingIdentifier[] {
  if (pattern.type === "Identifier") return [pattern];
  if (pattern.type !== "ObjectPattern") return [];
  return pattern.properties.flatMap((property) => {
    if (property.type !== "Property") return [];
    const local = property.value.type === "AssignmentPattern" ? property.value.left : property.value;
    return local.type === "Identifier" ? [local] : [];
  });
}

/** Widen `mocks` to the mock it selects, stopping before Vitest's own `mock*` members. */
function mockReference(identifier: Node): Node {
  let value = identifier;
  for (let member = parentOf(outerExpression(value)); member?.type === "MemberExpression"; member = parentOf(outerExpression(value))) {
    const name = getPropertyName(member);
    if (member.object !== outerExpression(value) || name === null || name === "bind" || MOCK_METHOD.test(name) ||
      (name === "mock" && (isMockState(member) || parentOf(outerExpression(member))?.type !== "MemberExpression"))) break;
    value = member;
  }
  return value;
}

/** Whether a reference is followed by this resolver or cannot hand the mock to another collaborator. */
function isTracedUse(members: Members, value: Node): boolean {
  if (members.traced.has(value)) return true;
  const expression = outerExpression(value);
  const parent = parentOf(expression);
  switch (parent?.type) {
    case "ExpressionStatement":
    case "TSTypeQuery":
    case "TSQualifiedName":
      return true;
    case "MemberExpression":
      return parent.object === expression && isMockAccess(members, parent);
    case "CallExpression":
      return parent.callee === expression || isExpectation(parent) ||
        (testVitestMockMethod(members.source, parent) === "mocked" && isTracedUse(members, parent));
    case "AssignmentExpression":
      return parent.left === expression;
    case "VariableDeclarator":
      return referencedSlot(members.source, mockedValue(members.source, expression)) !== null && isTracedDeclarator(members.source, parent);
    default:
      return false;
  }
}

/** `run.mock.calls` only reads, and `run.mockReset()` returns the mock, so its result must be traced as well. */
function isMockAccess(members: Members, member: ESTree.MemberExpression): boolean {
  if (isMockState(member)) return true;
  const call = parentOf(member);
  return MOCK_METHOD.test(getPropertyName(member) ?? "") && call?.type === "CallExpression" && call.callee === member &&
    isTracedUse(members, call);
}

function isMockState(member: ESTree.MemberExpression): boolean {
  const state = parentOf(outerExpression(member));
  return getPropertyName(member) === "mock" && state?.type === "MemberExpression" && MOCK_STATE.has(getPropertyName(state) ?? "");
}

function isExpectation(call: ESTree.CallExpression): boolean {
  const callee = call.callee.type === "MemberExpression" ? call.callee.object : call.callee;
  return callee.type === "Identifier" && callee.name === "expect";
}

/** Whether every name a private declarator declares resolves back to the declared value. */
function isTracedDeclarator(source: SourceCode, declarator: ESTree.VariableDeclarator): boolean {
  const { id } = declarator;
  const names = declaredNames(id);
  return parentOf(parentOf(declarator) ?? declarator)?.type !== "ExportNamedDeclaration" &&
    names.length === (id.type === "ObjectPattern" ? id.properties.length : 1) &&
    names.every((name) => referencedSlot(source, name) !== null);
}

/** Positions a statement assigns, such as `mocks.load = other`. A dynamic key may replace any member. */
function writtenSlots(source: SourceCode, target: Node): readonly Slot[] {
  const node = unwrapExpression(target);
  switch (node.type) {
    case "Identifier":
    case "MemberExpression": {
      const slot = referencedSlot(source, node.type === "MemberExpression" && getPropertyName(node) === null ? mockedValue(source, node.object) : node);
      return slot === null ? [] : [slot];
    }
    case "ObjectPattern":
      return node.properties.flatMap((property) => writtenSlots(source, property.type === "Property" ? property.value : property.argument));
    case "ArrayPattern":
      return node.elements.flatMap((element) => element === null ? [] : writtenSlots(source, element));
    case "AssignmentPattern":
      return writtenSlots(source, node.left);
    case "RestElement":
      return writtenSlots(source, node.argument);
    case "CallExpression":
      return assignedSlots(source, node);
    default:
      return [];
  }
}

/** `Object.assign(mocks, { load })` replaces the listed members, or any member when they are not all visible. */
function assignedSlots(source: SourceCode, call: ESTree.CallExpression): readonly Slot[] {
  const [target, ...values] = call.arguments;
  const slot = target === undefined || !isGlobalCall(source, call, "Object", "assign") ? null
    : referencedSlot(source, mockedValue(source, target));
  if (slot === null) return [];
  return values.flatMap((value) => {
    const properties = value.type === "ObjectExpression" ? value.properties : [null];
    return properties.map((property) => {
      const name = property?.type === "Property" ? getPropertyName(property) : null;
      return name === null ? slot : { root: slot.root, path: [...slot.path, name] };
    });
  });
}

function referencedSlot(source: SourceCode, node: Node, seen: ReadonlySet<Node> = new Set()): Slot | null {
  if (node.type === "MemberExpression") {
    const name = getPropertyName(node);
    const owner = name === null ? null : referencedSlot(source, mockedValue(source, node.object), seen);
    return owner === null || name === null ? null : { root: owner.root, path: [...owner.path, name] };
  }
  if (node.type !== "Identifier") return null;
  const variable = findVariable(source.getScope(node), node.name);
  const values = variable?.defs.filter(({ node: { type } }) => type !== "TSTypeAliasDeclaration" && type !== "TSInterfaceDeclaration" &&
    type !== "TSModuleDeclaration") ?? [];
  const declarator = values.length === 1 ? values[0]?.node : undefined;
  if (declarator?.type !== "VariableDeclarator" || seen.has(declarator)) return null;
  const path = declaredPath(declarator.id, node.name);
  if (path === null) return null;
  const initializer = declarator.init === null ? null : mockedValue(source, declarator.init);
  const owner = initializer?.type === "Identifier" || initializer?.type === "MemberExpression"
    ? referencedSlot(source, initializer, new Set([...seen, declarator])) : null;
  return owner === null ? { root: declarator, path } : { root: owner.root, path: [...owner.path, ...path] };
}

function declaredPath(pattern: Node, name: string): readonly string[] | null {
  if (pattern.type === "Identifier") return [];
  if (pattern.type !== "ObjectPattern") return null;
  for (const property of pattern.properties) {
    if (property.type !== "Property") continue;
    const local = property.value.type === "AssignmentPattern" ? property.value.left : property.value;
    const key = local.type === "Identifier" && local.name === name ? propertyKey(property) : null;
    if (key !== null) return [key];
  }
  return null;
}

/** Locate a mock inside its declarator's initializer or the object its hoisted factory returns. */
function declaredSlot(source: SourceCode, value: Node, path: readonly string[] = []): Slot | null {
  const current = outerExpression(value);
  const parent = parentOf(current);
  switch (parent?.type) {
    case "VariableDeclarator":
      return parent.init === current ? { root: parent, path } : null;
    case "Property": {
      const name = parent.value === current ? propertyKey(parent) : null;
      const object = parentOf(parent);
      return name === null || object === null ? null : declaredSlot(source, object, [name, ...path]);
    }
    case "CallExpression":
      return isAssignedObject(source, parent) && hasOwnBase(source, parent) ? declaredSlot(source, parent, path) : null;
    case "ArrowFunctionExpression":
    case "ReturnStatement": {
      const call = hoistedCall(source, parent);
      return call === null ? null : declaredSlot(source, call, path);
    }
    default:
      return null;
  }
}

/** The `vi.hoisted` call whose factory produces its value at this arrow body or final return. */
function hoistedCall(source: SourceCode, result: ESTree.ArrowFunctionExpression | ESTree.ReturnStatement): Node | null {
  const block = result.type === "ReturnStatement" ? parentOf(result) : null;
  const factory = block === null ? result : parentOf(block);
  if (factory === null || (block !== null && block.type !== "BlockStatement")) return null;
  const call = directArgumentCall(factory);
  return call !== null && testVitestMockMethod(source, call) === "hoisted" ? call : null;
}

function propertyKey(property: Extract<Node, { type: "Property" }>): string | null {
  return property.kind === "init" ? getPropertyName(property) : null;
}

/** `Object.assign(vi.fn(), { error: vi.fn() })` gives a callable mock its own members. */
function isAssignedObject(source: SourceCode, call: ESTree.CallExpression): boolean {
  return call.arguments.length === 2 && call.arguments[0]?.type !== "ObjectExpression" && isGlobalCall(source, call, "Object", "assign");
}

/** Whether the assigned object starts from a function no other binding shares. */
function hasOwnBase(source: SourceCode, call: ESTree.CallExpression): boolean {
  const [target] = call.arguments;
  if (target === undefined) return false;
  const base = configuredRoot(source, target);
  return base.type === "ArrowFunctionExpression" || base.type === "FunctionExpression" ||
    (base.type === "CallExpression" && testVitestMockMethod(source, base) === "fn");
}

function isGlobalCall(source: SourceCode, call: ESTree.CallExpression, object: string, method: "assign" | "resolve"): boolean {
  return call.callee.type === "MemberExpression" && call.callee.object.type === "Identifier" &&
    call.callee.object.name === object && getPropertyName(call.callee) === method &&
    (findVariable(source.getScope(call), object)?.defs.length ?? 0) === 0;
}
