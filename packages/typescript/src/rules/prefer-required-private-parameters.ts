/**
 * @fileoverview prefer-required-private-parameters — Require the inputs of a private function that every call already passes.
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

interface OptionalInput {
  readonly node: Node;
  readonly name: string;
  readonly hasDefault: boolean;
  /** What each use passes: an expression, true for a value that needs no proof, or null for nothing. */
  readonly passed: readonly (Node | true | null)[];
}

/** Inputs of one function, in order. An optional parameter that stays blocks the ones after it. */
interface Candidate {
  readonly positional: boolean;
  readonly inputs: readonly OptionalInput[];
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Require the inputs of a private function that every call already passes.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      unusedDefault: "Every use in this file passes `{{name}}`, so its default never applies. Remove the default, and any `?` or undefined in its type.",
      unusedOptional: "Every use in this file passes a value for `{{name}}`. Make it required.",
      neverPassed: "No use in this file passes `{{name}}`. Remove it and keep only what the function does without it.",
    },
  },
  createOnce(context) {
    let candidates: Candidate[] = [];
    const collect = (node: FunctionNode): void => {
      candidates.push(...optionalInputs(node, context.sourceCode));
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
        for (const { node, name, hasDefault, passed } of found ?? []) {
          const always = hasDefault ? "unusedDefault" : "unusedOptional";
          context.report({ node, messageId: passed.every(isPresent) ? always : "neverPassed", data: { name } });
        }
      },
    };
  },
});

/** Inputs that every use passes or none does. Whether a passed value can be undefined is left to the types. */
function optionalInputs(node: FunctionNode, source: SourceCode): readonly Candidate[] {
  // Most functions stop here, before any scope lookup.
  if (!node.params.some((parameter) => parameterInput(parameter) !== null || propsType(parameter) !== null)) return [];
  const binding = privateFunctionBinding(node, source);
  if (binding === null || readsWholeCall(node, source)) return [];
  const outside = (use: Node): boolean => use.range[0] < node.range[0] || use.range[1] > node.range[1];
  const calls = directCalls(binding);
  if (calls.some(outside)) return [{ positional: true, inputs: parameterInputs(node, calls, source) }];
  const elements = jsxElements(binding);
  return elements.some(outside) ? [{ positional: false, inputs: propInputs(node, elements, source) }] : [];
}

function parameterInputs(node: FunctionNode, calls: readonly ESTree.CallExpression[], source: SourceCode): readonly OptionalInput[] {
  return node.params.flatMap((parameter, index) => {
    const input = parameterInput(parameter);
    if (input === null) return [];
    const binding = input.type === "Identifier" ? declaredBinding(node, input, source) : undefined;
    const passed = calls.map((call) => call.arguments[index] ?? null);
    return [{
      node: parameter,
      name: input.type === "Identifier" ? input.name : "options",
      hasDefault: parameter.type === "AssignmentPattern",
      // A parameter that the body clears needs its undefined.
      passed: binding !== undefined && !stableValueBinding(binding) ? [] : passed,
    }];
  });
}

/** The binding of a parameter that a caller may leave out. */
function parameterInput(parameter: Node): Node | null {
  if (parameter.type === "AssignmentPattern") return parameter.left;
  return parameter.type === "Identifier" && parameter.optional ? parameter : null;
}

function propInputs(node: FunctionNode, elements: readonly ESTree.JSXOpeningElement[], source: SourceCode): readonly OptionalInput[] {
  const [props] = node.params;
  if (props === undefined || changesProps(node, source)) return [];
  const defaults = new Set(props.type === "ObjectPattern"
    ? props.properties.filter((property) => property.type === "Property" && property.value.type === "AssignmentPattern").map(getPropertyName)
    : []);
  return propMembers(propsType(props), source).flatMap((member) => {
    if (member.type !== "TSPropertySignature" || !member.optional || member.key.type !== "Identifier") return [];
    const { name } = member.key;
    if (REACT_PROPS.has(name)) return [];
    return [{ node: member, name, hasDefault: defaults.has(name), passed: elements.map((element) => attributeValue(element, name)) }];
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

function propsType(parameter: Node): ESTree.TSType | null {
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

function unusedChoices(file: TsrsFile, candidates: readonly Candidate[]): readonly OptionalInput[] {
  const always = ({ passed }: OptionalInput): boolean => passed.length > 0 && passed.every(isPresent);
  const never = ({ passed }: OptionalInput): boolean => passed.length > 0 && !passed.some(isPresent);
  const values = candidates.flatMap(({ inputs }) => inputs.filter(always).flatMap(({ passed }) => passed.filter(isExpression)));
  const defined = definedValues(file, values);
  return candidates.flatMap(({ positional, inputs }) => {
    const found: OptionalInput[] = [];
    for (const input of inputs) {
      const required = always(input) && input.passed.every((value) => !isExpression(value) || defined.has(value));
      if (required || (positional && never(input))) {
        if (!isReserved(input.name)) found.push(input);
        else if (positional && !input.hasDefault) break;
        continue;
      }
      // TypeScript refuses a required parameter after one marked with `?`.
      if (positional && !input.hasDefault) break;
    }
    return found;
  });
}

function isExpression(value: Node | true | null) {
  return value !== null && value !== true;
}

/** The expressions whose type rules out undefined, both as written and without an assertion such as `name!`. */
function definedValues(file: TsrsFile, values: readonly Node[]): ReadonlySet<Node> {
  // Without the option, a value read with an index hides that it may be missing, also after it is stored.
  const strictIndexes = file.program.getCompilerOptions()["noUncheckedIndexedAccess"] === true;
  const provable = values.filter((value) => strictIndexes || FRESH_VALUES.has(unwrapExpression(value).type));
  const nodes = [...new Set(provable.flatMap((value) => [value, unwrapExpression(value)]))];
  const types = file.typesOf(nodes);
  const open = openTypes(file, types.filter((type) => type !== undefined));
  const defined = new Set(nodes.filter((_, index) => {
    const type = types[index];
    return type !== undefined && !open.has(type);
  }));
  return new Set(provable.filter((value) => defined.has(value) && defined.has(unwrapExpression(value))));
}

/** The types that are, or contain in a union or intersection, something that can be undefined. */
function openTypes(file: TsrsFile, types: readonly TsrsType[]): ReadonlySet<TsrsType> {
  const { Any, Unknown, Undefined, Void, TypeParameter, IndexedAccess, Conditional } = file.flags;
  const mask = Any | Unknown | Undefined | Void | TypeParameter | IndexedAccess | Conditional;
  const open = types.filter(({ flags }) => (flags & mask) !== 0);
  const compound = [...new Set(types)].filter((type) => type.isUnionType() || type.isIntersectionType());
  if (compound.length === 0) return new Set(open);
  const members = file.batch(compound.map((type) => type.getTypes.gen())).map((parts) => parts ?? []);
  const openMembers = openTypes(file, members.flat());
  return new Set([...open, ...compound.filter((_, index) => members[index]?.some((member) => openMembers.has(member)))]);
}

/** Whether one of the name's words is reserved, so `userIds` is and `delimiter` isn't. */
function isReserved(name: string): boolean {
  const words = name.replaceAll(/(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/gu, " ").toLowerCase().split(/[^a-z]+/u);
  return words.some((word) => RESERVED_WORDS.has(word) || (word.endsWith("s") && RESERVED_WORDS.has(word.slice(0, -1))));
}
