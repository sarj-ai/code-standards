/** @fileoverview _native-timer-delay — Find the number that a caller hands to a native timer as its delay in milliseconds. */

import { type ESTree, type Identifier, type Node, type SourceCode, tsReference, type TsReference, type TsVariable } from "../types.js";
import { isWrittenOrDeleted, outerExpression, parentOf } from "../utils/ast.js";
import { isWireProperty } from "../utils/is-wire-property.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, isUnshadowedGlobal, staticPropertyName } from "../utils/static-string.js";
import { typeBinding } from "../utils/type-binding.js";

const SNAKE_CASE = /[a-z\d]_[a-z\d]/u;
const TIMERS: ReadonlySet<string> = new Set(["setTimeout", "setInterval"]);
const GLOBAL_OBJECTS: ReadonlySet<string> = new Set(["globalThis", "global", "window", "self"]);
// Oxlint reuses its SourceCode object across files.
const WRITTEN_GLOBAL_TIMERS = new WeakMap<ESTree.Program, ReadonlySet<string>>();

export interface NativeTimerDelay {
  readonly timer: string;
  /** Where the delay is declared: a parameter, or a variable taken out of an object. */
  readonly variable: Identifier;
  /** The variable has the name of a property, which others may have chosen. */
  readonly isShorthand: boolean;
}

/** The delay of a native timer, when it is a plain number that the code around it receives under a name of its own choice. */
export function nativeTimerDelay(
  call: ESTree.CallExpression,
  source: SourceCode,
  acceptsName: (name: string) => boolean,
): NativeTimerDelay | null {
  const read = timerArgument(call, source);
  if (read === null || !acceptsName(read.delay.name)) return null;
  const binding = valueReference(source, read.delay)?.resolved;
  const definition = binding?.defs[0];
  if (binding?.defs.length !== 1 || definition?.name.type !== "Identifier" || !stableValueBinding(binding)) return null;
  const variable = definition.name;
  if (!receivesNumber(variable, definition.node, source)) return null;
  const outer = parentOf(variable);
  const holder = outer?.type === "AssignmentPattern" ? parentOf(outer) : outer;
  return { timer: read.timer, variable, isShorthand: holder?.type === "Property" && holder.shorthand };
}

function timerArgument(call: ESTree.CallExpression, source: SourceCode): { readonly delay: Identifier; readonly timer: string } | null {
  const { callee } = call;
  const [first, second] = call.arguments;
  if (call.optional || first === undefined || first.type === "SpreadElement") return null;
  if (callee.type === "Identifier") {
    return second?.type === "Identifier" && TIMERS.has(callee.name) && isNativeTimer(callee, source)
      ? { delay: second, timer: callee.name } : null;
  }
  if (callee.type !== "MemberExpression" || callee.object.type !== "Identifier" || !isUnshadowedGlobal(source, callee.object)) return null;
  const method = staticPropertyName(callee, source);
  if (method === null) return null;
  if (callee.object.name === "AbortSignal") {
    return first.type === "Identifier" && method === "timeout" ? { delay: first, timer: "AbortSignal.timeout" } : null;
  }
  return second?.type === "Identifier" && GLOBAL_OBJECTS.has(callee.object.name) && TIMERS.has(method) &&
    !writtenGlobalTimers(source).has(method) ? { delay: second, timer: method } : null;
}

function isNativeTimer(callee: Identifier, source: SourceCode): boolean {
  const timer = valueReference(source, callee)?.resolved;
  if (timer === undefined || writtenGlobalTimers(source).has(callee.name)) return false;
  if (timer !== null) return timer.defs.length === 0 && stableValueBinding(timer);
  const unresolved = source.scopeManager.globalScope?.through ?? [];
  return !unresolved.some((reference) => reference.identifier.name === callee.name && reference.isWrite());
}

function receivesNumber(variable: Identifier, owner: Node, source: SourceCode): boolean {
  const outer = parentOf(variable);
  const withDefault = outer?.type === "AssignmentPattern" && outer.left === variable ? outer : null;
  const hasNumberDefault = withDefault?.right.type === "Literal" && typeof withDefault.right.value === "number";
  const holder = withDefault === null ? outer : parentOf(withDefault);
  if (holder === owner && owner.type !== "VariableDeclarator") {
    return variable.typeAnnotation == null ? hasNumberDefault : isNumberType(variable.typeAnnotation.typeAnnotation);
  }
  if (holder?.type !== "Property" || holder.computed || isWireProperty(source, holder.key)) return false;
  const pattern = parentOf(holder);
  const name = getPropertyName(holder);
  if (pattern?.type !== "ObjectPattern" || name === null) return false;
  // Somebody else names a key in snake_case, and the type of a nested pattern is out of sight.
  if (SNAKE_CASE.test(name) || parentOf(pattern)?.type === "Property") return false;
  const type = patternType(pattern, source);
  return type === undefined ? hasNumberDefault : isNumberType(memberType(type, name, source));
}

function isNumberType(type: Node | null | undefined): boolean {
  if (type?.type !== "TSUnionType") return type?.type === "TSNumberKeyword";
  const present = type.types.filter((member) => member.type !== "TSUndefinedKeyword" && member.type !== "TSNullKeyword");
  return present.length === 1 && present[0]?.type === "TSNumberKeyword";
}

function patternType(pattern: Node, source: SourceCode): Node | undefined {
  const written = "typeAnnotation" in pattern && pattern.typeAnnotation?.type === "TSTypeAnnotation" ? pattern.typeAnnotation.typeAnnotation : undefined;
  if (written !== undefined) return written;
  const declarator = parentOf(pattern);
  if (declarator?.type !== "VariableDeclarator" || declarator.init?.type !== "Identifier") return undefined;
  const binding: TsVariable | null = findVariable(source.getScope(declarator.init), declarator.init.name);
  const name = binding?.defs.length === 1 ? binding.defs[0]?.name : undefined;
  return name?.type === "Identifier" ? name.typeAnnotation?.typeAnnotation : undefined;
}

function memberType(type: Node, name: string, source: SourceCode): Node | undefined {
  let members: readonly Node[] | undefined;
  if (type.type === "TSTypeLiteral") members = type.members;
  if (type.type === "TSTypeReference" && type.typeName.type === "Identifier") {
    const declared = typeBinding(source, type.typeName)?.defs[0]?.node;
    if (declared?.type === "TSInterfaceDeclaration") members = declared.body.body;
    if (declared?.type === "TSTypeAliasDeclaration" && declared.typeAnnotation.type === "TSTypeLiteral") members = declared.typeAnnotation.members;
  }
  for (const member of members ?? []) {
    if (member.type === "TSPropertySignature" && member.key.type === "Identifier" && !member.computed && member.key.name === name) {
      return member.typeAnnotation?.typeAnnotation;
    }
  }
  return undefined;
}

function valueReference(source: SourceCode, identifier: Identifier): TsReference | undefined {
  const reference = source.getScope(identifier).references.find((candidate) => candidate.identifier === identifier);
  return reference === undefined ? undefined : tsReference(reference);
}

function writtenGlobalTimers(source: SourceCode): ReadonlySet<string> {
  const cached = WRITTEN_GLOBAL_TIMERS.get(source.ast);
  if (cached !== undefined) return cached;
  const timers = new Set<string>();
  for (const scope of source.scopeManager.scopes) {
    for (const entry of scope.references) {
      const { identifier, isValueReference, resolved } = tsReference(entry);
      if (!GLOBAL_OBJECTS.has(identifier.name) || isValueReference === false || (resolved?.defs.length ?? 0) > 0) continue;
      const receiver = outerExpression(identifier);
      const member = parentOf(receiver);
      if (member?.type !== "MemberExpression" || member.object !== receiver || !isWrittenOrDeleted(member)) continue;
      // A write through a global object can replace the timer read by a bare call.
      const name = staticPropertyName(member, source);
      if (name !== null && TIMERS.has(name)) timers.add(name);
    }
  }
  WRITTEN_GLOBAL_TIMERS.set(source.ast, timers);
  return timers;
}
