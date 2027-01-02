/**
 * @fileoverview prefer-literal-argument-domain — Let a private function name the few words that its calls pass.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { directCalls } from "../utils/direct-calls.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { declaredBinding, type FunctionNode, privateFunctionBinding } from "../utils/private-function.js";
import { annotationOf, findAttribute, jsxElements, propMembers, readsWholeCall } from "../utils/private-inputs.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "prefer-literal-argument-domain";
const LAST_WORD = /(?:[A-Z]|^|(?<=_))[a-z\d]+$/u;
const CHOICE_NAMES: ReadonlySet<string> = new Set([
  "action", "category", "cause", "channel", "decision", "direction", "event", "kind", "level", "method", "mode", "op", "operation",
  "outcome", "phase", "reason", "severity", "stage", "state", "status", "step", "type", "variant",
]);
/** These also hold sentences and country or language codes, so at least one word must be a code such as `not_found`. */
const CODE_NAMES: ReadonlySet<string> = new Set(["code", "error"]);
const CHOICE = /^(?:[a-z][a-zA-Z\d]+(?:[._-][a-zA-Z\d]+)*|DELETE|GET|HEAD|OPTIONS|PATCH|POST|PUT)$/u;
const FEWEST_CHOICES = 2;

interface Input {
  readonly node: Node;
  readonly name: string;
  /** The `string` in its type. */
  readonly open: Node;
  /** The default and what each use passes, or null for nothing. */
  readonly passed: readonly (Node | null)[];
}

export default defineRule({
  meta: {
    type: "suggestion",
    hasSuggestions: true,
    docs: { description: "Type an input of a private function as the few words its calls pass, not as `string`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      openChoice: "Every use in this file passes one of {{count}} fixed words for `{{name}}`. Type it as a union of them, so that a misspelled word doesn't compile.",
      nameChoices: "Replace `string` with the union of the words.",
    },
  },
  createOnce(context) {
    let methods: FunctionNode[] = [];
    let privateNames: Node[] = [];
    const report = (inputs: readonly Input[]): void => {
      for (const { node: input, name, open, passed } of inputs) {
        const choices = passedChoices(passed, context.sourceCode);
        if (choices === null || (CODE_NAMES.has(lastWord(name)) && !choices.some((choice) => choice.includes("_")))) continue;
        context.report({
          node: input,
          messageId: "openChoice",
          data: { name, count: String(choices.length) },
          suggest: [{ messageId: "nameChoices", fix: (fixer) => fixer.replaceText(open, choices.map((choice) => JSON.stringify(choice)).join(" | ")) }],
        });
      }
    };
    const check = (node: FunctionNode): void => {
      const method = parentOf(node);
      if (method?.type === "MethodDefinition") {
        if (method.key.type === "PrivateIdentifier") methods.push(node);
      } else report(functionInputs(node, context.sourceCode));
    };
    return {
      before() {
        methods = [];
        privateNames = [];
        const file = { filename: context.filename, cwd: context.cwd };
        return /\.[cm]?tsx?$/u.test(file.filename) && !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      ArrowFunctionExpression: check,
      FunctionDeclaration: check,
      FunctionExpression: check,
      PrivateIdentifier(node) {
        privateNames.push(node);
      },
      "Program:exit"() {
        for (const method of methods) report(openInputs(method, () => methodCalls(method, privateNames), context.sourceCode));
      },
    };
  },
});

interface Uses {
  readonly calls: readonly ESTree.CallExpression[];
  readonly elements: readonly ESTree.JSXOpeningElement[];
}

function functionInputs(node: FunctionNode, source: SourceCode): readonly Input[] {
  return openInputs(node, () => {
    const binding = privateFunctionBinding(node, source);
    if (binding === null) return null;
    const calls = directCalls(binding);
    return { calls, elements: calls.length === 0 ? jsxElements(binding) : [] };
  }, source);
}

function methodCalls(method: FunctionNode, privateNames: readonly Node[]): Uses | null {
  const key = parentOf(method);
  const name = key?.type === "MethodDefinition" && key.key.type === "PrivateIdentifier" ? key.key : null;
  const calls: ESTree.CallExpression[] = [];
  for (const node of privateNames) {
    if (node === name || node.type !== "PrivateIdentifier" || node.name !== name?.name) continue;
    const member = parentOf(node);
    const call = member?.type === "MemberExpression" ? parentOf(member) : null;
    if (call?.type !== "CallExpression" || call.callee !== member || call.arguments.some(({ type }) => type === "SpreadElement")) return null;
    calls.push(call);
  }
  return { calls, elements: [] };
}

function openInputs(node: FunctionNode, findUses: () => Uses | null, source: SourceCode): readonly Input[] {
  const [props] = node.params;
  const members = props === undefined ? [] : propMembers(annotationOf(props), source).flatMap((member) => openMember(member) ?? []);
  const parameters = node.params.flatMap((parameter, index) => openParameter(parameter, index) ?? []);
  // Most functions stop here, before any reference lookup.
  if (members.length === 0 && parameters.length === 0) return [];
  const uses = readsWholeCall(node, source) ? null : findUses();
  if (uses === null) return [];
  const { calls, elements } = uses;
  return [
    ...parameters
      .filter(({ identifier }) => holdsChoice(node, identifier, source))
      .map(({ index, fallback, ...input }) => ({ ...input, passed: [fallback, ...calls.map((call) => call.arguments[index] ?? null)] })),
    ...members.map((member) => ({
      ...member,
      passed: [propertyFallback(props, member.name), ...calls.map((call) => propertyValue(call.arguments[0], member.name)), ...elements.map((element) => attributeValue(element, member.name))],
    })),
  ];
}

function isChoiceName(name: string): boolean {
  const word = lastWord(name);
  return CHOICE_NAMES.has(word) || CODE_NAMES.has(word);
}

function lastWord(name: string): string {
  return LAST_WORD.exec(name)?.[0].toLowerCase() ?? "";
}

function openParameter(parameter: Node, index: number) {
  const identifier = parameter.type === "AssignmentPattern" ? parameter.left : parameter;
  if (identifier.type !== "Identifier" || !isChoiceName(identifier.name)) return null;
  const open = openType(annotationOf(identifier));
  const fallback = parameter.type === "AssignmentPattern" ? parameter.right : null;
  return open === null ? null : { node: parameter, name: identifier.name, open, identifier, fallback, index };
}

function openMember(member: Node) {
  if (member.type !== "TSPropertySignature" || member.key.type !== "Identifier" || !isChoiceName(member.key.name)) return null;
  const open = openType(member.typeAnnotation?.typeAnnotation ?? null);
  return open === null ? null : { node: member, name: member.key.name, open };
}

function openType(type: ESTree.TSType | null): Node | null {
  const parts = type?.type === "TSUnionType" ? type.types : [type];
  return parts.every((part) => part?.type === "TSStringKeyword" || part?.type === "TSNullKeyword" || part?.type === "TSUndefinedKeyword")
    ? parts.find((part) => part?.type === "TSStringKeyword") ?? null : null;
}

function holdsChoice(node: FunctionNode, identifier: Node, source: SourceCode): boolean {
  const binding = declaredBinding(node, identifier, source);
  return binding !== undefined && stableValueBinding(binding) &&
    binding.references.some((reference) => parentOf(outerExpression(reference.identifier))?.type !== "TemplateLiteral");
}

function propertyFallback(props: Node | undefined, name: string): Node | null {
  if (props?.type !== "ObjectPattern") return null;
  const property = props.properties.find((candidate) => candidate.type === "Property" && getPropertyName(candidate) === name);
  return property?.type === "Property" && property.value.type === "AssignmentPattern" ? property.value.right : null;
}

function propertyValue(argument: Node | undefined, name: string): Node | null {
  const value = argument === undefined ? null : unwrapExpression(argument);
  if (value?.type !== "ObjectExpression" || value.properties.some((property) => property.type === "SpreadElement" || property.computed)) return value;
  const property = value.properties.find((candidate) => getPropertyName(candidate) === name);
  return property?.type === "Property" ? property.value : null;
}

function attributeValue(element: ESTree.JSXOpeningElement, name: string): Node | null {
  const value = findAttribute(element, name)?.value ?? null;
  return value?.type === "JSXExpressionContainer" ? value.expression : value;
}

function passedChoices(passed: Input["passed"], source: SourceCode): readonly string[] | null {
  const choices = new Set<string>();
  for (const value of passed) {
    if (value === null) continue;
    const words = fixedWords(value, source);
    if (words === null) return null;
    words.forEach((word) => choices.add(word));
  }
  return choices.size >= FEWEST_CHOICES && [...choices].every((choice) => CHOICE.test(choice))
    ? [...choices].toSorted() : null;
}

function fixedWords(expression: Node, source: SourceCode): readonly string[] | null {
  const node = unwrapExpression(expression);
  const text = staticString(node);
  if (text !== null) return [text];
  if (node.type === "Literal" && node.value === null) return [];
  if (node.type === "ConditionalExpression") {
    const branches = [node.consequent, node.alternate].map((branch) => fixedWords(branch, source));
    return branches.every(isPresent) ? branches.flat() : null;
  }
  if (node.type !== "Identifier") return null;
  if (node.name === "undefined") return [];
  const initializer = stableConstInitializer(source, node);
  // An annotated constant has the type that is written, not the word.
  return initializer === null || isPresent(initializer.declaration.id.typeAnnotation) ? null : fixedWords(initializer.value, source);
}
