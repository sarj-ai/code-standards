/** @fileoverview _type-shapes-closed-callers — Find open string parameters whose private callers all pass closed unions. */

import type { ESTree, Identifier, Node, SourceCode, TsVariable } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { directCalls } from "../utils/direct-calls.js";
import { isPresent } from "../utils/is-present.js";
import { declaredBinding, type FunctionNode, privateFunctionBinding } from "../utils/private-function.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";
import type { TsrsFile, TsrsType } from "../utils/tsrs-services.js";

export interface ComparedParameter {
  readonly name: Identifier;
  readonly binding: TsVariable;
  /** Values the parameter is compared with; at least one must have a literal type. */
  readonly compared: readonly Node[];
  readonly inputs: readonly Node[];
  readonly fallback: Node | null;
}

/** Syntactic candidates: every reference to the function is a direct call in this file. */
export function comparedParameters(node: FunctionNode, source: SourceCode): readonly ComparedParameter[] {
  if (node.returnType?.typeAnnotation.type === "TSTypePredicate" ||
    node.params.some((parameter) => parameter.type === "Identifier" && parameter.name === "this")) return [];
  return node.params.flatMap((parameter, index) => {
    const name = openStringParameter(parameter);
    const binding = name && declaredBinding(node, name, source);
    if (!name || !binding || !stableValueBinding(binding)) return [];
    const compared = binding.references.flatMap((reference) => comparedValues(reference.identifier));
    // Most string parameters stop here, before any caller or type lookup.
    if (compared.length === 0) return [];
    const inputs = privateCalls(node, source).map((call) => call.arguments[index]).filter(isPresent);
    const fallback = parameter.type === "AssignmentPattern" ? parameter.right : null;
    return inputs.length > 0 && inputs.every(readsValue) ? [{ name, binding, compared, inputs, fallback }] : [];
  });
}

/** Computed text, such as `typeof value` or a conditional label, isn't an owned set of values. */
function readsValue(input: Node): boolean {
  const { type } = unwrapExpression(input);
  return type === "Identifier" || type === "MemberExpression" || type === "ChainExpression";
}

/** `string`, optionally in a union with null or undefined. */
function openStringParameter(parameter: Node): Identifier | null {
  const name = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  if (name.type !== "Identifier") return null;
  const type = name.typeAnnotation?.typeAnnotation;
  const parts = type?.type === "TSUnionType" ? type.types : [type];
  return parts.every((part) =>
    part?.type === "TSStringKeyword" || part?.type === "TSNullKeyword" || part?.type === "TSUndefinedKeyword") ? name : null;
}

/** Every call of a function that only this file can call. */
export function privateCalls(node: FunctionNode, source: SourceCode): readonly ESTree.CallExpression[] {
  const binding = privateFunctionBinding(node, source);
  return binding === null ? [] : directCalls(binding);
}

/** The other side of each decision made on this read. */
function comparedValues(read: Node): readonly Node[] {
  const value = outerExpression(read);
  const parent = parentOf(value);
  if (parent?.type === "BinaryExpression" && (parent.operator === "===" || parent.operator === "!=="))
    return [parent.left === value ? parent.right : parent.left];
  if (parent?.type === "SwitchStatement") return parent.cases.map((branch) => branch.test).filter(isPresent);
  if (parent?.type !== "CallExpression") return [];
  return literalMembership(parent)?.values ?? [];
}

/** `["a", "b"].includes(argument)` over string literals. */
export function literalMembership(node: ESTree.CallExpression): { readonly argument: Node; readonly values: readonly Node[] } | null {
  const value = unwrapExpression(node.callee);
  const callee = value.type === "ChainExpression" ? value.expression : value;
  const argument = node.arguments[0];
  if (callee.type !== "MemberExpression" || getPropertyName(callee) !== "includes" ||
    node.arguments.length !== 1 || argument === undefined) return null;
  const list = unwrapExpression(callee.object);
  if (list.type !== "ArrayExpression" || !list.elements.every((element) => staticString(element) !== null)) return null;
  const values = list.elements.filter(isPresent);
  return values.length > 0 ? { argument, values } : null;
}

/** The type text for each parameter whose callers all fit one of their unions, keyed by its name. */
export function closedCallerTypes(file: TsrsFile, parameters: readonly ComparedParameter[]): ReadonlyMap<Identifier, string> {
  const nodes = [...new Set(parameters.flatMap(({ compared, inputs, fallback }) => [...compared, ...inputs, fallback].filter(isPresent)))];
  const types = file.typesOf(nodes);
  const distinct = [...new Set(types.filter(isPresent))];
  const members = file.batch(distinct.map((type) => type.getTypes.gen()));
  const typeOf = new Map(nodes.map((node, index) => [node, types[index]]));
  const domains = new Map<TsrsType | undefined, ReadonlySet<unknown> | null>(
    distinct.map((type, index) => [type, closedDomain(file, members[index] ?? [])]));

  const closed = parameters.flatMap(({ name, compared, inputs, fallback }) => {
    const passed = inputs.map((node) => domains.get(typeOf.get(node)));
    if (!passed.every(isPresent)) return [];
    const widest = passed.findIndex((domain) => passed.every((other) => other.isSubsetOf(domain)));
    const union = passed[widest];
    const input = inputs[widest];
    const type = input && typeOf.get(input);
    const literals = compared.map((node) => literalValue(file, typeOf.get(node))).filter(isPresent);
    // A value outside the union would no longer compile, or would stay as a dead comparison.
    if (!type || !union || !literals.some((value) => value !== "") || !literals.every((value) => union.has(value)) ||
      (fallback !== null && !union.has(literalValue(file, typeOf.get(fallback))))) return [];
    return [{ name, type }];
  });
  const texts = file.batch(closed.map(({ type }) => file.checker.typeToString.gen(type)));
  return new Map(closed.map(({ name }, index) => [name, pasteable(texts[index])]));
}

function literalValue(file: TsrsFile, type: TsrsType | undefined): string | null {
  return type?.flags === file.flags.StringLiteral ? String(type.value) : null;
}

/** Two or more string literals, with null and undefined as their own flags; anything else is open. */
function closedDomain(file: TsrsFile, members: readonly TsrsType[]): ReadonlySet<unknown> | null {
  const { Null: nil, Undefined: missing } = file.flags;
  const literals = members.filter((member) => member.flags !== nil && member.flags !== missing);
  if (literals.length < 2 || literals.some((member) => literalValue(file, member) === null)) return null;
  return new Set(members.map((member) => literalValue(file, member) ?? member.flags));
}

/** The checker shortens long type text, so it isn't always valid TypeScript. */
function pasteable(text = ""): string {
  return text.length > 100 ? "the callers' union" : text;
}
