/**
 * @fileoverview prefer-required-private-parameters — Let a private function ask for no less than every call already passes.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable, tsVariable } from "../types.js";
import { isWrittenOrDeleted, parentOf, unwrapExpression } from "../utils/ast.js";
import { nativeTypes } from "../utils/checked-native-source.js";
import { directCalls } from "../utils/direct-calls.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile } from "../utils/paths.js";
import { declaredBinding, type FunctionNode, privateFunctionBinding } from "../utils/private-function.js";
import { stableValueBinding } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { type TsrsFile, type TsrsType, tsrsServices } from "../utils/tsrs-services.js";
import { typeBinding } from "../utils/type-binding.js";

const NAME = "prefer-required-private-parameters";
/** Who is acting, and time limits, stay visible as deliberate choices. */
const RESERVED_WORDS: ReadonlySet<string> = new Set([
  "owner", "tenant", "org", "organization", "organisation", "user", "username", "customer", "account", "role", "scope", "permission", "auth", "authenticated", "authorization", "authorized",
  "token", "secret", "identity", "identities", "group", "phone", "email", "id",
  "clock", "sleep", "limit", "timeout", "deadline", "delay", "interval", "millisecond", "second", "ms",
]);
/** Expressions that can't be undefined, whatever the compiler options are. */
const FRESH_VALUES: ReadonlySet<string> = new Set([
  "ArrayExpression", "ArrowFunctionExpression", "FunctionExpression", "JSXElement", "JSXFragment", "Literal", "NewExpression", "ObjectExpression", "TemplateLiteral",
]);
const REACT_PROPS: ReadonlySet<string> = new Set(["children", "key", "ref"]);

type Absence = "null" | "undefined";

interface Input {
  readonly node: Node;
  readonly name: string;
  /** Whether a use may leave it out: a `?` or a default. */
  readonly optional: boolean;
  readonly hasDefault: boolean;
  /** The missing values that its written type names. */
  readonly absences: readonly Absence[];
  /** What each use passes: an expression, true for a value that needs no proof, or null for nothing. */
  readonly passed: readonly (Node | true | null)[];
}

/** Inputs of one function, in order. An optional parameter that stays blocks the ones after it. */
interface Candidate {
  readonly positional: boolean;
  readonly inputs: readonly Input[];
}

interface Finding {
  readonly node: Node;
  readonly messageId: "neverPassed" | "unusedAbsence" | "unusedDefault" | "unusedOptional";
  readonly data: { readonly name: string; readonly absence: string };
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Require the inputs that every call of a private function already passes, and drop the null or undefined that none does.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      unusedDefault: "Every use in this file passes `{{name}}`, so its default never applies. Remove the default, and any `?` or undefined in its type.",
      unusedOptional: "Every use in this file passes a value for `{{name}}`. Make it required.",
      neverPassed: "No use in this file passes `{{name}}`. Remove it and keep only what the function does without it.",
      unusedAbsence: "No use in this file passes {{absence}} for `{{name}}`. Remove {{absence}} from its type, and the code that handles it.",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    const collect = (node: FunctionNode): void => {
      candidates.push(...choiceInputs(node, context.sourceCode));
    };
    return {
      before() {
        candidates = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return /\.[cm]?tsx?$/u.test(file.filename) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ArrowFunctionExpression: collect,
      FunctionDeclaration: collect,
      FunctionExpression: collect,
      "Program:exit"() {
        if (candidates.length === 0) return;
        const services = tsrsServices(context)?.forReferencedProject();
        const options = services?.compilerOptions;
        if (!(options?.strictNullChecks ?? options?.strict ?? false)) return;
        const found = services?.run((file) =>
          // Another file can call a script's functions.
          file.ast.isExternalModule(nativeTypes(file).source) ? unusedChoices(file, candidates) : []);
        for (const { node, messageId, data } of found ?? []) context.report({ node, messageId, data });
      },
    };
  },
});

/** Inputs that a use may leave out or pass as missing. What the passed values can be is left to the types. */
function choiceInputs(node: FunctionNode, source: SourceCode): readonly Candidate[] {
  // Most functions stop here, before any scope lookup.
  if (!node.params.some((parameter) => choiceParameter(parameter) !== null || annotationOf(parameter) !== null)) return [];
  const binding = privateFunctionBinding(node, source);
  if (binding === null || readsWholeCall(node, source)) return [];
  const outside = (use: Node): boolean => use.range[0] < node.range[0] || use.range[1] > node.range[1];
  const calls = directCalls(binding);
  if (calls.some(outside)) return [{ positional: true, inputs: parameterInputs(node, calls, source) }];
  const elements = jsxElements(binding);
  return elements.some(outside) ? [{ positional: false, inputs: propInputs(node, elements, source) }] : [];
}

function parameterInputs(node: FunctionNode, calls: readonly ESTree.CallExpression[], source: SourceCode): readonly Input[] {
  return node.params.flatMap((parameter, index) => {
    const input = choiceParameter(parameter);
    if (input === null) return [];
    const binding = input.type === "Identifier" ? declaredBinding(node, input, source) : undefined;
    const passed = calls.map((call) => call.arguments[index] ?? null);
    return [{
      node: parameter,
      name: input.type === "Identifier" ? input.name : "options",
      optional: parameter !== input || (input.type === "Identifier" && (input.optional ?? false)),
      hasDefault: parameter !== input,
      absences: absencesOf(annotationOf(input)),
      // A parameter that the body clears needs its missing value.
      passed: binding !== undefined && !stableValueBinding(binding) ? [] : passed,
    }];
  });
}

/** The binding of a parameter that a caller may leave out or pass as missing. */
function choiceParameter(parameter: Node): Node | null {
  if (parameter.type === "AssignmentPattern") return parameter.left;
  return parameter.type === "Identifier" && (parameter.optional || absencesOf(annotationOf(parameter)).length > 0) ? parameter : null;
}

/** Null and undefined written in a union. A named type that contains them belongs to more than this input. */
function absencesOf(type: ESTree.TSType | null): readonly Absence[] {
  if (type?.type !== "TSUnionType") return [];
  return type.types.flatMap((part): readonly Absence[] => {
    if (part.type === "TSNullKeyword") return ["null"];
    return part.type === "TSUndefinedKeyword" ? ["undefined"] : [];
  });
}

function propInputs(node: FunctionNode, elements: readonly ESTree.JSXOpeningElement[], source: SourceCode): readonly Input[] {
  const [props] = node.params;
  if (props === undefined || changesProps(node, source)) return [];
  const defaults = new Set(props.type === "ObjectPattern"
    ? props.properties.filter((property) => property.type === "Property" && property.value.type === "AssignmentPattern").map(getPropertyName)
    : []);
  return propMembers(annotationOf(props), source).flatMap((member) => {
    if (member.type !== "TSPropertySignature" || member.key.type !== "Identifier") return [];
    const absences = absencesOf(member.typeAnnotation?.typeAnnotation ?? null);
    if (!member.optional && absences.length === 0) return [];
    const { name } = member.key;
    if (REACT_PROPS.has(name)) return [];
    const { optional } = member;
    return [{ node: member, name, optional, hasDefault: defaults.has(name), absences, passed: elements.map((element) => attributeValue(element, name)) }];
  });
}

/** A component that clears a prop needs the prop to allow undefined. */
function changesProps(node: FunctionNode, source: SourceCode): boolean {
  return source.getDeclaredVariables(node).map(tsVariable).some((variable) => !stableValueBinding(variable) ||
    variable.references.some(({ identifier }) => {
      const member = parentOf(identifier);
      return member?.type === "MemberExpression" && member.object === identifier && isWrittenOrDeleted(member);
    }));
}

function annotationOf(parameter: Node): ESTree.TSType | null {
  return parameter.type === "ObjectPattern" || parameter.type === "Identifier" ? parameter.typeAnnotation?.typeAnnotation ?? null : null;
}

/** Members written in the signature, or in a private type that only this signature uses. */
function propMembers(type: ESTree.TSType | null, source: SourceCode): readonly Node[] {
  if (type?.type === "TSTypeLiteral") return type.members;
  if (type?.type !== "TSTypeReference" || type.typeName.type !== "Identifier") return [];
  const binding = typeBinding(source, type.typeName);
  const [argument] = type.typeArguments?.params ?? [];
  if (binding === null || binding.defs.length === 0) return type.typeName.name === "Readonly" ? propMembers(argument ?? null, source) : [];
  const declaration = binding.defs[0]?.node;
  if (binding.defs.length !== 1 || binding.references.length !== 1 || declaration === undefined ||
    parentOf(declaration)?.type !== "Program") return [];
  if (declaration.type === "TSInterfaceDeclaration") return declaration.body.body;
  return declaration.type === "TSTypeAliasDeclaration" && declaration.typeAnnotation.type === "TSTypeLiteral" ? declaration.typeAnnotation.members : [];
}

/** The elements that render a component, or none when it is used any other way or a spread hides its props. */
function jsxElements(binding: TsVariable): readonly ESTree.JSXOpeningElement[] {
  const elements: ESTree.JSXOpeningElement[] = [];
  for (const reference of binding.references) {
    const element = reference.init === true ? null : parentOf(reference.identifier);
    if (reference.init === true || element?.type === "JSXClosingElement") continue;
    if (element?.type !== "JSXOpeningElement" || element.attributes.some(({ type }) => type === "JSXSpreadAttribute")) return [];
    elements.push(element);
  }
  return elements;
}

function attributeValue(element: ESTree.JSXOpeningElement, name: string): Node | true | null {
  for (const attribute of element.attributes) {
    if (attribute.type !== "JSXAttribute" || attribute.name.type !== "JSXIdentifier" || attribute.name.name !== name) continue;
    return attribute.value?.type === "JSXExpressionContainer" ? attribute.value.expression : true;
  }
  return null;
}

/** A `this` parameter shifts the positions, and `arguments` sees what was left out. */
function readsWholeCall(node: FunctionNode, source: SourceCode): boolean {
  if (node.type === "ArrowFunctionExpression") return false;
  return node.params.some((parameter) => parameter.type === "Identifier" && parameter.name === "this") ||
    (source.scopeManager.acquire(node)?.set.get("arguments")?.references.length ?? 0) > 0;
}

function unusedChoices(file: TsrsFile, candidates: readonly Candidate[]): readonly Finding[] {
  const present = presentValues(file, candidates.flatMap(({ inputs }) => inputs.flatMap(({ passed }) => passed.filter(isExpression))));
  return candidates.flatMap(({ positional, inputs }) => {
    const found: Finding[] = [];
    for (const input of inputs) {
      const messageId = unusedOption(input, positional, present.undefined);
      // TypeScript refuses a required parameter after one marked with `?`.
      const blocksNext = positional && input.optional && !input.hasDefault && (messageId === null || isReserved(input.name));
      if (!isReserved(input.name)) {
        const problem = messageId ?? (neverMissing(input, present) ? "unusedAbsence" : null);
        if (problem !== null) found.push({ node: input.node, messageId: problem, data: { name: input.name, absence: input.absences.join(" or ") } });
      }
      if (blocksNext) break;
    }
    return found;
  });
}

/** What is wrong with a `?` or a default that every use fills or none does. */
function unusedOption({ optional, hasDefault, passed }: Input, positional: boolean, defined: ReadonlySet<Node>): Finding["messageId"] | null {
  if (!optional || passed.length === 0) return null;
  if (passed.every((value) => value === true || (value !== null && defined.has(value)))) return hasDefault ? "unusedDefault" : "unusedOptional";
  return positional && !passed.some(isPresent) ? "neverPassed" : null;
}

/** Whether the type names a missing value and no use passes one. Dropping only null or only undefined would save no branch. */
function neverMissing({ optional, absences, passed }: Input, present: Readonly<Record<Absence, ReadonlySet<Node>>>): boolean {
  if (optional || absences.length === 0 || passed.length === 0) return false;
  return passed.every((value) => value === true || (value !== null && absences.every((absence) => present[absence].has(value))));
}

function isExpression(value: Node | true | null) {
  return value !== null && value !== true;
}

/** The expressions whose type rules out each missing value, both as written and without an assertion such as `name!`. */
function presentValues(file: TsrsFile, values: readonly Node[]): Readonly<Record<Absence, ReadonlySet<Node>>> {
  const nodes = [...new Set(values.flatMap((value) => [value, unwrapExpression(value)]))];
  const types = file.typesOf(nodes);
  const known = types.filter((type) => type !== undefined);
  const without = (flags: number): ReadonlySet<Node> => {
    const open = openTypes(file, known, flags);
    const closed = new Set(nodes.filter((_, index) => {
      const type = types[index];
      return type !== undefined && !open.has(type);
    }));
    return new Set(values.filter((value) => closed.has(value) && closed.has(unwrapExpression(value))));
  };
  // Without the option, a value read with an index hides that it may be missing, also after it is stored.
  const strictIndexes = file.program.getCompilerOptions()["noUncheckedIndexedAccess"] === true;
  const defined = without(file.flags.Undefined | file.flags.Void);
  return {
    null: without(file.flags.Null),
    undefined: strictIndexes ? defined : new Set([...defined].filter((value) => FRESH_VALUES.has(unwrapExpression(value).type))),
  };
}

/** The types that are, or contain in a union or intersection, one with these flags or one that isn't known yet. */
function openTypes(file: TsrsFile, types: readonly TsrsType[], flags: number): ReadonlySet<TsrsType> {
  const { Any, Unknown, TypeParameter, IndexedAccess, Conditional } = file.flags;
  const mask = flags | Any | Unknown | TypeParameter | IndexedAccess | Conditional;
  const open = types.filter((type) => (type.flags & mask) !== 0);
  const compound = [...new Set(types)].filter((type) => type.isUnionType() || type.isIntersectionType());
  if (compound.length === 0) return new Set(open);
  const members = file.batch(compound.map((type) => type.getTypes.gen())).map((parts) => parts ?? []);
  const openMembers = openTypes(file, members.flat(), flags);
  return new Set([...open, ...compound.filter((_, index) => members[index]?.some((member) => openMembers.has(member)))]);
}

/** Whether one of the name's words is reserved, so `userIds` is and `delimiter` isn't. */
function isReserved(name: string): boolean {
  const words = name.replaceAll(/(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/gu, " ").toLowerCase().split(/[^a-z]+/u);
  return words.some((word) => RESERVED_WORDS.has(word) || (word.endsWith("s") && RESERVED_WORDS.has(word.slice(0, -1))));
}
