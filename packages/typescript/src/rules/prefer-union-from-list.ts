/**
 * @fileoverview prefer-union-from-list — derive a string union from the constant list that holds all its members.
 *
 * Syntactic for a union that the list's file writes. Types find a union of another module, one that a field of a type
 * has, and one that is derived from another list or from a Zod enum; they are asked only about a list that passes every
 * other check. The list becomes a readonly tuple, so a read that often stops compiling or gets a narrower type silences
 * the rule. A call or a component that keeps the exact type, and reads in other files, are not seen; the compiler shows
 * those.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsReference, type TsVariable, tsVariable } from "../types.js";
import { forEachAstChild, isConstAssertion, isErasedExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { isConstDeclaration, writtenMember } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { findTypeBinding } from "../utils/type-binding.js";
import { type Advice, hasMemberComment, isSame, sameOrder, typedAdvice, type Union, unionOf } from "./_union-list-source.js";
import { MUTATING_METHODS } from "./prefer-immutable-module-constant.js";

const NAME = "prefer-union-from-list";
/** Two members are mostly pairs such as `"ar" | "en"`, which nobody extends. */
const MIN_MEMBERS = 3;
/** Calls that remember the exact type of their first value. */
const STATE_CALLS: ReadonlySet<string> = new Set(["createContext", "useOptimistic", "useReducer", "useRef", "useState"]);
const MAX_CONST_HOPS = 8;

type Alias = ESTree.TSTypeAliasDeclaration;

interface List {
  readonly node: ESTree.VariableDeclarator;
  readonly name: string;
  readonly element: Node;
  /** `View` or `Claim["benefit"]`. */
  readonly union: string;
  readonly typeBinding: TsVariable | null;
  /** The union, when this file writes its members. */
  readonly alias: Alias | undefined;
  readonly entries: ReadonlySet<string>;
  readonly order: readonly string[];
  readonly isTopLevel: boolean;
  readonly isReadonly: boolean;
  readonly isFrozen: boolean;
  /** Comments may say why the list is written again. */
  readonly hasComment: boolean;
}

function collectLists(program: ESTree.Program, aliases: readonly Alias[], source: SourceCode): readonly List[] {
  const found: List[] = [];
  const visit = (node: Node): void => {
    if (node.type.startsWith("TS") && !isErasedExpression(node)) return;
    if (node.type === "VariableDeclaration" && isConstDeclaration(node)) {
      for (const declarator of node.declarations) {
        const list = typedList(declarator, aliases, source);
        if (list !== null) found.push(list);
      }
    }
    forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(program);
  return found;
}

function typedList(node: ESTree.VariableDeclarator, aliases: readonly Alias[], source: SourceCode): List | null {
  if (node.init === null || node.id.type !== "Identifier") return null;
  const frozen = frozenArgument(node.init, source);
  const target = frozen ?? node.init;
  const list = unwrapExpression(target);
  if (list.type !== "ArrayExpression") return null;
  const annotation = node.id.typeAnnotation?.typeAnnotation;
  const satisfied = node.init.type === "TSSatisfiesExpression"
    ? node.init.typeAnnotation
    : target.type === "TSSatisfiesExpression" ? target.typeAnnotation : null;
  const matched = unionElementOf(annotation ?? satisfied, source);
  if (matched === null) return null;
  const order: string[] = [];
  for (const item of list.elements) {
    const text = textOf(item);
    if (text === null) return null;
    order.push(text);
  }
  const entries = new Set(order);
  if (entries.size !== order.length || entries.size < MIN_MEMBERS) return null;
  const isReadonly = annotation === undefined
    ? frozen !== null || node.init.type === "TSSatisfiesExpression" && isConstAssertion(node.init.expression)
    : isReadonlyType(annotation, source);
  const statement = statementOf(node);
  const typeBinding = findTypeBinding(source.getScope(matched.element), matched.union.replace(/\[.*/u, ""));
  const hasComment = hasMemberComment(source.text, list.range[0], list.range[1]) || source.getCommentsBefore(statement).length > 0;
  return {
    node,
    name: node.id.name,
    element: matched.element,
    union: matched.union,
    typeBinding,
    alias: matchingAlias(matched.union, typeBinding, aliases),
    entries,
    order,
    isTopLevel: parentOf(statement)?.type === "Program",
    isReadonly,
    isFrozen: frozen !== null,
    hasComment,
  };
}

function matchingAlias(
  union: string,
  typeBinding: TsVariable | null,
  aliases: readonly Alias[],
): Alias | undefined {
  const candidate = aliases.find(({ id }) => id.name === union);
  return candidate !== undefined && typeBinding?.defs.some((def) => def.node === candidate) ? candidate : undefined;
}

function frozenArgument(node: Node, source: SourceCode): Node | null {
  const unwrapped = unwrapExpression(node);
  return unwrapped.type === "CallExpression" && unwrapped.callee.type === "MemberExpression" &&
    !unwrapped.callee.computed && unwrapped.callee.object.type === "Identifier" &&
    unwrapped.callee.object.name === "Object" && isUnshadowedGlobal(source, unwrapped.callee.object) &&
    unwrapped.callee.property.type === "Identifier" && unwrapped.callee.property.name === "freeze" &&
    unwrapped.arguments[0] !== undefined
    ? unwrapped.arguments[0] : null;
}

function unionElementOf(type: Node | null | undefined, source: SourceCode): { readonly element: Node; readonly union: string } | null {
  const element = type == null ? null : elementOf(type, source);
  const union = element === null ? null : unionNameOf(element);
  return element !== null && union !== null ? { element, union } : null;
}

function isUnshadowedGlobalType(source: SourceCode, typeName: Node & { readonly name: string }): boolean {
  const binding = findTypeBinding(source.getScope(typeName), typeName.name);
  return binding === null || binding.defs.length === 0;
}

function isReadonlyType(type: Node, source: SourceCode): boolean {
  if (type.type === "TSParenthesizedType") return isReadonlyType(type.typeAnnotation, source);
  if (type.type === "TSTypeOperator") return type.operator === "readonly";
  return type.type === "TSTypeReference" && type.typeName.type === "Identifier" &&
    (type.typeName.name === "Readonly" || type.typeName.name === "ReadonlyArray") &&
    isUnshadowedGlobalType(source, type.typeName);
}

function isReadonlyCastTarget(type: Node, source: SourceCode): boolean {
  if (type.type === "TSParenthesizedType") return isReadonlyCastTarget(type.typeAnnotation, source);
  return type.type === "TSUnknownKeyword" || isReadonlyType(type, source);
}

function statementOf({ parent }: ESTree.VariableDeclarator): Node {
  const outer = parentOf(parent);
  return outer?.type === "ExportNamedDeclaration" ? outer : parent;
}

function elementOf(type: Node, source: SourceCode): Node | null {
  if (type.type === "TSParenthesizedType") return elementOf(type.typeAnnotation, source);
  if (type.type === "TSArrayType") return type.elementType;
  if (type.type === "TSTypeOperator") return type.operator === "readonly" ? elementOf(type.typeAnnotation, source) : null;
  const argument = type.type === "TSTypeReference" ? type.typeArguments?.params[0] : undefined;
  if (type.type !== "TSTypeReference" || argument === undefined || type.typeName.type !== "Identifier" ||
    !isUnshadowedGlobalType(source, type.typeName)) return null;
  if (type.typeName.name === "Readonly") return elementOf(argument, source);
  return type.typeName.name === "Array" || type.typeName.name === "ReadonlyArray" ? argument : null;
}

function unionNameOf(type: Node): string | null {
  if (type.type === "TSParenthesizedType") return unionNameOf(type.typeAnnotation);
  if (type.type === "TSTypeReference") {
    return type.typeName.type === "Identifier" && type.typeArguments == null ? type.typeName.name : null;
  }
  if (type.type !== "TSIndexedAccessType") return null;
  const key = literalTypeTextOf(type.indexType);
  const owner = key === null ? null : unionNameOf(type.objectType);
  return owner === null ? null : `${owner}[${JSON.stringify(key)}]`;
}

function literalTypeTextOf(type: Node): string | null {
  if (type.type === "TSParenthesizedType") return literalTypeTextOf(type.typeAnnotation);
  return type.type === "TSLiteralType" ? textOf(type.literal) : null;
}

function textOf(node: Node | null): string | null {
  if (node?.type === "Literal" && typeof node.value === "string") return node.value;
  return node?.type === "TemplateLiteral" && node.expressions.length === 0 && node.quasis.length === 1
    ? node.quasis[0]?.value.cooked ?? null : null;
}

function membersOf(type: Node): readonly (string | null)[] {
  if (type.type === "TSParenthesizedType") return membersOf(type.typeAnnotation);
  if (type.type === "TSUnionType") return type.types.flatMap(membersOf);
  return [literalTypeTextOf(type)];
}

function localAdvice(
  list: List,
  lists: readonly List[],
  program: ESTree.Program,
  all: readonly List[],
  source: SourceCode,
  targets: TargetTracker,
): Advice | null {
  if (!list.alias) return null;
  const siblings = lists.filter((other) => other.alias === list.alias);
  const canonical = siblings.find((other) => other.isTopLevel) ?? siblings[0];
  if (canonical !== undefined && canonical !== list) {
    if (list.hasComment) return null;
    const sourceName = canonical.isTopLevel ? canonical.name : targetNameFor(canonical, canonical.union, program, all, source, targets);
    return { messageId: "reuse", union: list.union, source: sourceName };
  }
  if (list.isTopLevel) return { messageId: "derive", union: list.union };
  return { messageId: "hoist", union: list.union, target: targetNameFor(list, list.union, program, all, source, targets) };
}

interface TargetTracker {
  readonly assigned: Map<List, string>;
  readonly claimed: Set<string>;
}

function targetNameFor(
  list: List,
  union: string,
  program: ESTree.Program,
  all: readonly List[],
  source: SourceCode,
  targets: TargetTracker,
): string {
  const existing = targets.assigned.get(list);
  if (existing !== undefined) return existing;
  const collidesWithSibling = !list.isTopLevel && all.some((other) =>
    other !== list && !other.isTopLevel && other.name === list.name && !sameSyntacticUnion(list, other),
  );
  const isTaken = (candidate: string): boolean =>
    targets.claimed.has(candidate) ||
    isValueBoundInEnclosingScopes(source, list, program, candidate) ||
    candidate === list.name && collidesWithSibling;
  const derived = toUpperSnake(union);
  const primary = derived.length > 0 ? `${derived}_LIST` : "LIST";
  const chosen = pickFreeCandidate([list.name, primary, "LIST"], isTaken);
  targets.assigned.set(list, chosen);
  targets.claimed.add(chosen);
  return chosen;
}

function pickFreeCandidate(candidates: readonly string[], isTaken: (name: string) => boolean): string {
  for (const candidate of candidates) {
    if (!isTaken(candidate)) return candidate;
  }
  for (let suffix = 2; ; suffix++) {
    const candidate = `LIST_${suffix}`;
    if (!isTaken(candidate)) return candidate;
  }
}

function isValueBoundInEnclosingScopes(source: SourceCode, list: List, program: ESTree.Program, name: string): boolean {
  const moduleScope = source.scopeManager.scopes.find((candidate) => candidate.type === "module") ?? source.getScope(program);
  let scope = source.getScope(list.node);
  for (;;) {
    if (scopeHasOtherValueBinding(scope, name, list.node)) return true;
    if (scope === moduleScope || scope.upper === null) break;
    scope = scope.upper;
  }
  return scope !== moduleScope && scopeHasOtherValueBinding(moduleScope, name, list.node);
}

function scopeHasOtherValueBinding(scope: ReturnType<SourceCode["getScope"]>, name: string, ownDeclarator: ESTree.VariableDeclarator): boolean {
  const found = scope.set.get(name);
  if (found === undefined) return false;
  const variable = tsVariable(found);
  return (variable.isValueVariable || variable.defs.some((def) => def.isVariableDefinition)) &&
    variable.defs.some((def) => def.isVariableDefinition && def.node !== ownDeclarator);
}

function toUpperSnake(name: string): string {
  return name
    .replace(/([a-z0-9])([A-Z])/gu, "$1_$2")
    .replace(/([A-Z]+)([A-Z][a-z])/gu, "$1_$2")
    .replace(/[^A-Za-z0-9]+/gu, "_")
    .replace(/^_|_$/gu, "")
    .toUpperCase();
}

function sameSyntacticUnion(left: List, right: List): boolean {
  if (left.alias !== undefined || right.alias !== undefined) return left.alias === right.alias;
  return left.union === right.union && left.typeBinding !== null && left.typeBinding === right.typeBinding;
}

function isSafeRead(reference: TsReference, isReadonly: boolean, source: SourceCode): boolean {
  // `typeof LIST` is not a safe read: it may be a check that the list is complete.
  if (reference.init === true || !reference.isValueReference) return true;
  return isSafeUse(reference.identifier, isReadonly, source, new Set());
}

function isSafeUse(node: Node, isReadonly: boolean, source: SourceCode, seen: Set<TsVariable>): boolean {
  const parent = parentOf(node);
  if (parent === null) return true;
  if (parent.type === "TSAsExpression" || parent.type === "TSTypeAssertion") {
    return isReadonlyCastTarget(parent.typeAnnotation, source);
  }
  if (parent.type === "TSNonNullExpression") return isSafeUse(parent, isReadonly, source, seen);
  if (parent.type === "TSSatisfiesExpression") return isSafeSatisfies(parent, isReadonly, source, seen);
  switch (parent.type) {
    case "ForOfStatement":
      return parent.right === node;
    case "SpreadElement": {
      const container = parentOf(parent);
      if (container?.type === "CallExpression") return true;
      if (container?.type !== "ArrayExpression") return false;
      const constAssertion = enclosingConstAssertion(parent);
      if (constAssertion === null) return true;
      const inner = constAssertion.type === "TSAsExpression" || constAssertion.type === "TSTypeAssertion"
        ? unwrapExpression(constAssertion.expression) : null;
      return inner === container && isSafeUse(constAssertion, true, source, seen);
    }
    case "MemberExpression":
      return parent.object === node && isSafeMember(parent, source);
    case "NewExpression":
      return parent.callee.type === "Identifier" && parent.callee.name === "Set";
    case "ExportSpecifier":
    case "ExportDefaultDeclaration":
    case "JSXExpressionContainer":
      return isReadonly;
    case "VariableDeclarator":
      return isReadonly && parent.id.typeAnnotation != null;
    case "CallExpression":
      return parent.callee !== node && isReadonly && !isStateCall(parent.callee, source, new Set());
    default:
      return false;
  }
}

function enclosingConstAssertion(node: Node): Node | null {
  let current = parentOf(node);
  while (current !== null && (current.type === "ArrayExpression" || current.type === "ObjectExpression" ||
    current.type === "Property" || current.type === "SpreadElement" || current.type === "TSNonNullExpression")) {
    current = parentOf(current);
  }
  return current !== null && isConstAssertion(current) ? current : null;
}

function isSafeSatisfies(
  node: ESTree.TSSatisfiesExpression,
  isReadonly: boolean,
  source: SourceCode,
  seen: Set<TsVariable>,
): boolean {
  if (!isReadonlyCastTarget(node.typeAnnotation, source)) return false;
  const outer = parentOf(node);
  if (outer === null || outer.type === "ExpressionStatement") return true;
  if (outer.type === "VariableDeclarator" && outer.init === node && outer.id.type === "Identifier" &&
    outer.id.typeAnnotation == null && isConstDeclaration(parentOf(outer))) {
    if (!isReadonly && statementOf(outer).type === "ExportNamedDeclaration") return false;
    const alias = source.getDeclaredVariables(outer)[0];
    if (alias === undefined) return false;
    const variable = tsVariable(alias);
    if (seen.has(variable)) return false;
    seen.add(variable);
    return variable.references.every((ref) =>
      ref.init === true || !ref.isValueReference || isSafeUse(ref.identifier, isReadonly, source, seen),
    );
  }
  return isSafeUse(node, isReadonly, source, seen);
}

function isStateCall(callee: Node, source: SourceCode, seen: Set<TsVariable>): boolean {
  const target = unwrapExpression(callee);
  if (target.type !== "Identifier") return STATE_CALLS.has(getPropertyName(target) ?? "");
  if (STATE_CALLS.has(target.name)) return true;
  const variable = findVariable(source.getScope(target), target.name);
  if (variable === null || seen.has(variable) || variable.defs.length !== 1) return false;
  seen.add(variable);
  const [def] = variable.defs;
  if (def?.type === "ImportBinding" && def.node.type === "ImportSpecifier") {
    const { imported } = def.node;
    const name = imported.type === "Identifier" ? imported.name : imported.value;
    return typeof name === "string" && STATE_CALLS.has(name);
  }
  if (def?.type !== "Variable" || def.node.type !== "VariableDeclarator" || !isConstDeclaration(parentOf(def.node))) return false;
  if (def.node.id.type === "Identifier") return def.node.init !== null && isStateCall(def.node.init, source, seen);
  const propParent = parentOf(def.name);
  const valueNode = propParent?.type === "AssignmentPattern" && propParent.left === def.name ? propParent : def.name;
  const prop = valueNode === propParent ? parentOf(propParent) : propParent;
  const keyName = prop?.type === "Property" && prop.value === valueNode ? getPropertyName(prop) : null;
  return keyName !== null && STATE_CALLS.has(keyName);
}

function isSafeMember(member: ESTree.MemberExpression, source: SourceCode): boolean {
  // `LIST[0]` has the type of one member, unlike `LIST[index]`.
  const name = getPropertyName(member) ?? "";
  const { parent, property } = member;
  if (name === "length") return parent.type === "BinaryExpression" && !/^[!=]/u.test(parent.operator);
  return !MUTATING_METHODS.has(name) && !/^\d+$/u.test(name) &&
    !(member.computed && isConstantIndex(source, unwrapExpression(property))) && !writtenMember(member);
}

function isConstantIndex(source: SourceCode, key: Node): boolean {
  if (key.type === "Identifier") return constInitializerOf(source, key)?.type === "Literal";
  if (key.type !== "MemberExpression" || key.computed || key.property.type !== "Identifier") return false;
  const owner = unwrapExpression(key.object);
  if (owner.type !== "Identifier") return false;
  const ownerVariable = findVariable(source.getScope(owner), owner.name);
  if (ownerVariable?.defs.some((def) => def.node.type === "TSEnumDeclaration")) return true;
  const init = constInitializerOf(source, owner);
  if (init?.type !== "ObjectExpression") return false;
  const propName = key.property.name;
  for (const prop of init.properties) {
    if (prop.type === "Property" && !prop.computed && getPropertyName(prop) === propName) {
      const value = unwrapExpression(prop.value);
      return (value.type === "Identifier" ? constInitializerOf(source, value) : value)?.type === "Literal";
    }
  }
  return false;
}

function constInitializerOf(source: SourceCode, identifier: Node & { readonly name: string }): Node | null {
  let current: Node = identifier;
  const seen = new Set<TsVariable>();
  for (let depth = 0; current.type === "Identifier" && depth < MAX_CONST_HOPS; depth++) {
    const variable = findVariable(source.getScope(current), current.name);
    if (variable === null || seen.has(variable) || variable.defs.length !== 1) return null;
    seen.add(variable);
    const declaration = variable.defs[0]?.node;
    if (declaration?.type !== "VariableDeclarator" || declaration.id.type !== "Identifier" ||
      !isConstDeclaration(parentOf(declaration)) || declaration.init === null) return null;
    current = unwrapExpression(declaration.init);
  }
  return current.type === "Identifier" ? null : current;
}

function isCompetingList(list: List, other: List): boolean {
  return other !== list && isSame(other.entries, list.entries) && (other.isFrozen || !sameOrder(other.order, list.order));
}

function resolveSameFileFieldAdvice(
  list: List,
  found: Advice,
  program: ESTree.Program,
  all: readonly List[],
  source: SourceCode,
  targets: TargetTracker,
): Advice {
  if (list.isTopLevel) return found;
  const chosen = targetNameFor(list, found.union, program, all, source, targets);
  return chosen === list.name ? found : { messageId: "fieldRenamed", union: found.union, target: chosen };
}

function canonicalizeSameFileTyped(
  entries: readonly (readonly [List, Advice | null])[],
  unions: ReadonlyMap<List, Union | undefined>,
  currentFile: unknown,
  program: ESTree.Program,
  all: readonly List[],
  source: SourceCode,
  targets: TargetTracker,
): readonly (readonly [List, Advice | null])[] {
  const byDeclaration = new Map<unknown, List[]>();
  for (const [list, found] of entries) {
    if (!found || found.messageId === "reuse" || found.messageId === "share" || found.messageId === "shareRenamed") continue;
    const union = unions.get(list);
    if (!union || union.declaration.getSourceFile() !== currentFile) continue;
    const group = byDeclaration.get(union.declaration) ?? [];
    group.push(list);
    byDeclaration.set(union.declaration, group);
  }
  return entries.map(([list, found]) => {
    if (!found) return [list, null] as const;
    const union = unions.get(list);
    const group = union ? byDeclaration.get(union.declaration) : undefined;
    if (!group || group.length < 2) return [list, found] as const;
    const canonical = group.find((candidate) => candidate.isTopLevel) ?? group[0];
    if (canonical === undefined || canonical === list) return [list, found] as const;
    if (list.hasComment) return [list, null] as const;
    const sourceName = canonical.isTopLevel
      ? canonical.name
      : targetNameFor(canonical, found.union, program, all, source, targets);
    return [list, { messageId: "reuse", union: found.union, source: sourceName }] as const;
  });
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Derive a string union from the constant list that holds all its members, and write that list once.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      derive:
        "`{{list}}` and `{{union}}` repeat the same members by hand, and the type of `{{list}}` does not say when a member of `{{union}}` is missing from it. " +
        "Write the list without a type or `satisfies`, and derive the union from it: `const {{list}} = [...] as const; type {{union}} = (typeof {{list}})[number];`.",
      hoist:
        "`{{list}}` and `{{union}}` repeat the same members by hand, and the type of `{{list}}` does not say when a member of `{{union}}` is missing from it. " +
        "Move `{{list}}` beside `{{union}}` at module scope without a type or `satisfies`, and derive the union from it: `const {{target}} = [...] as const; type {{union}} = (typeof {{target}})[number];`.",
      field:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Beside the type that has this field, write `const {{list}} = [...] as const;`, and type the field `(typeof {{list}})[number]`. " +
        "If that type is in another file, export the list there, and import it here and wherever `{{list}}` is used. " +
        "If another file already has the list in a different order, this one may stay.",
      fieldRenamed:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Beside the type that has this field, write `const {{target}} = [...] as const;`, and type the field `(typeof {{target}})[number]`. " +
        "If that type is in another file, export the list there, and import it here and wherever `{{list}}` is used. " +
        "If another file already has the list in a different order, this one may stay.",
      share:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Beside the union, write `export const {{list}} = [...] as const; export type {{union}} = (typeof {{list}})[number];`, and import it here and wherever `{{list}}` is used. " +
        "If another file already has the list in a different order, this one may stay.",
      shareRenamed:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Beside the union, write `export const LIST = [...] as const; export type {{union}} = (typeof LIST)[number];`, and import it here and wherever `{{list}}` is used. " +
        "If another file already has the list in a different order, this one may stay.",
      reuse:
        "`{{list}}` repeats all members of `{{union}}`, and its type does not say when one is missing. " +
        "Use `{{source}}`, which has them in the same order, here and wherever `{{list}}` is used; export it if needed.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(path) && !isStoryFile(path) && !isGeneratedFile(path, context.sourceCode.text);
      },
      Program(program) {
        const source = context.sourceCode;
        const statements = program.body.map((statement) => statement.type === "ExportNamedDeclaration" ? statement.declaration : statement);
        const aliases = statements.flatMap((statement) => statement?.type === "TSTypeAliasDeclaration" && statement.typeParameters == null &&
          !membersOf(statement.typeAnnotation).includes(null) ? [statement] : []);
        const all = collectLists(program, aliases, source);
        const lists = all.filter((list) => {
          const { node, alias, typeBinding, entries, isReadonly, isFrozen } = list;
          const variable = source.getDeclaredVariables(node)[0];
          // Another file may change or cast a list that is exported without `readonly`.
          const isOpen = !isReadonly && statementOf(node).type === "ExportNamedDeclaration";
          if (isFrozen || variable === undefined || isOpen || all.some((other) => sameSyntacticUnion(list, other) && isCompetingList(list, other))) return false;
          const aliasStart = alias ? (source.getTokenAfter(alias.id)?.range[1] ?? alias.typeAnnotation.range[0]) : 0;
          const isCandidate = alias === undefined ? typeBinding !== null
            : isSame(entries, new Set(membersOf(alias.typeAnnotation))) && !hasMemberComment(source.text, aliasStart, alias.range[1]);
          return isCandidate && tsVariable(variable).references.every((reference) => isSafeRead(reference, isReadonly, source));
        });
        const targets: TargetTracker = { assigned: new Map(), claimed: new Set() };
        const needsTypes = lists.length > 0 && all.some(({ alias }) => alias === undefined);
        const typed = !needsTypes ? null : tsrsServices(context)?.run((file) => {
          const native = nativeTypes(file);
          const unions = new Map(all.map((list) => {
            const element = native.outerNode(list.element);
            return [list, element && unionOf(element, native)] as const;
          }));
          const raw = lists.map((list) => {
            const union = unions.get(list);
            const isRepeated = union !== undefined &&
              all.some((other) => unions.get(other)?.declaration === union.declaration && isCompetingList(list, other));
            if (isRepeated) return [list, null] as const;
            const found = list.alias
              ? localAdvice(list, lists, program, all, source, targets)
              : typedAdvice(list, union, native, context.cwd);
            if (found?.messageId === "field" && union?.declaration.getSourceFile() === native.source) {
              return [list, resolveSameFileFieldAdvice(list, found, program, all, source, targets)] as const;
            }
            return [list, found] as const;
          });
          return canonicalizeSameFileTyped(raw, unions, native.source, program, all, source, targets);
        });
        const advice = typed == null ? null : new Map(typed);
        for (const list of lists) {
          const found = advice === null ? localAdvice(list, lists, program, all, source, targets) : advice.get(list);
          if (!found) continue;
          const target = found.messageId === "hoist" || found.messageId === "fieldRenamed"
            ? (found.target ?? targetNameFor(list, found.union, program, all, source, targets)) : "";
          context.report({
            node: list.node,
            messageId: found.messageId,
            data: { list: list.name, union: found.union, source: found.source ?? "", target },
          });
        }
      },
    };
  },
});
