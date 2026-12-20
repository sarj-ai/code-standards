/** @fileoverview require-typed-mock-fn — keep stored or configured Vitest mocks tied to their function signatures. */

import { defineRule, type Context, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { contextualMockType, directJsxMockContract, provenDirectJsxContract, type DirectJsxMockContract } from "./_contextual-mock-type.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "require-typed-mock-fn";
const CONFIGURATION = /^mock(?:ReturnValue|ResolvedValue|RejectedValue|Implementation)(?:Once)?$/u;
const FACTORIES: ReadonlySet<string> = new Set(["mock", "doMock", "hoisted"]);
const IDENTIFIER = /^[A-Za-z_$][\w$]*$/u;

interface ModuleMember { readonly spec: string; readonly type: string }
interface ModuleMocks { readonly direct: Map<Node, ModuleMember>; readonly references: Map<string, ModuleMember[]> }
interface JsxMockCandidate { readonly node: ESTree.CallExpression; readonly contract: DirectJsxMockContract }

function configuredMock(call: ESTree.CallExpression): boolean {
  const expression = outerExpression(call);
  const member = parentOf(expression);
  if (member?.type !== "MemberExpression" || member.object !== expression ||
      !CONFIGURATION.test(getPropertyName(member) ?? "")) return false;
  const invocation = parentOf(member);
  return invocation?.type === "CallExpression" && invocation.callee === member;
}

function factoryProperty(source: SourceCode, expression: Node): boolean {
  for (let enclosing = parentOf(expression); enclosing !== null; enclosing = parentOf(enclosing)) {
    if (
      enclosing.type === "TSSatisfiesExpression" || enclosing.type === "FunctionDeclaration" ||
      (enclosing.type === "VariableDeclarator" && enclosing.id.type === "Identifier" &&
        isPresent(enclosing.id.typeAnnotation))
    ) return false;
    if (enclosing.type !== "ArrowFunctionExpression" && enclosing.type !== "FunctionExpression") continue;
    if (isPresent(enclosing.returnType)) return false;
    const call = directArgumentCall(enclosing);
    return call !== null && FACTORIES.has(testVitestMockMethod(source, call) ?? "");
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    hasSuggestions: true,
    docs: {
      description: "Give stored or configured Vitest mocks an explicit function contract.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      mockSignature: "This Vitest mock has no function signature. Give vi.fn a type argument from the collaborator method or supply a typed implementation.",
      typeFromContext: "Type this mock from the collaborator contract `{{type}}`.",
      typeFromModule: "Type this mock as `{{type}}`, the member of '{{spec}}' it replaces.",
    },
  },
  createOnce(context) {
    let mocks: ModuleMocks | null = null;
    let jsxCandidates: JsxMockCandidate[] = [];
    return {
      before() {
        mocks = null;
        jsxCandidates = [];
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const source = context.sourceCode;
        if (node.arguments.length !== 0 || isPresent(node.typeArguments) ||
            testVitestMockMethod(source, node) !== "fn") return;
        const parent = parentOf(node);
        const untypedBinding = parent?.type === "VariableDeclarator" && parent.init === node &&
          parent.id.type === "Identifier" && !isPresent(parent.id.typeAnnotation);
        const untypedFactoryMember = parent?.type === "Property" && parent.value === node &&
          factoryProperty(source, parent);
        if (untypedBinding || configuredMock(node) || untypedFactoryMember) {
          mocks ??= moduleMocks(source);
          let chain: Node = node;
          for (let next = configuration(chain); next !== null; next = configuration(chain)) chain = next;
          const member = mockedMember(source, mocks, node, chain);
          const typescript = /\.(?:[cm]?ts|tsx)$/iu.test(context.filename);
          const contextual = member === null && typescript ? contextualMockType(source, chain) : null;
          const jsx = member === null && contextual === null && typescript ? directJsxMockContract(source, chain) : null;
          if (jsx !== null) jsxCandidates.push({ node, contract: jsx });
          else reportMock(context, node, member, contextual);
        }
      },
      "Program:exit"() {
        if (jsxCandidates.length === 0) return;
        const proven = tsrsServices(context)?.run((file) => jsxCandidates.map(({ contract }) => provenDirectJsxContract(file, contract)));
        for (const [index, { node, contract }] of jsxCandidates.entries()) {
          reportMock(context, node, null, proven?.[index] ? `NonNullable<${contract.type}>` : null);
        }
      },
    };
  },
});

function reportMock(context: Context, node: ESTree.CallExpression, member: ModuleMember | null, contextual: string | null): void {
  context.report({
    node,
    messageId: "mockSignature",
    suggest: member === null ? (contextual === null ? [] : [{
      messageId: "typeFromContext",
      data: { type: contextual },
      fix: (fixer) => fixer.insertTextAfter(node.callee, `<${contextual}>`),
    }]) : [{
      messageId: "typeFromModule",
      data: { ...member },
      fix: (fixer) => fixer.insertTextAfter(node.callee, `<${member.type}>`),
    }],
  });
}

function moduleMocks(source: SourceCode): ModuleMocks {
  const direct = new Map<Node, ModuleMember>();
  const references = new Map<string, ModuleMember[]>();
  for (const statement of source.ast.body) {
    if (statement.type !== "ExpressionStatement" || statement.expression.type !== "CallExpression") continue;
    const call = statement.expression;
    const [specifier, factory] = call.arguments;
    if (testVitestMockMethod(source, call) !== "mock" || specifier?.type !== "Literal" ||
        typeof specifier.value !== "string") continue;
    const object = factoryObject(factory);
    if (object !== null) {
      collectMembers(object, specifier.value, `typeof import(${JSON.stringify(specifier.value)})`, true, direct, references);
    }
  }
  return { direct, references };
}

function factoryObject(factory: Node | undefined): ESTree.ObjectExpression | null {
  if ((factory?.type !== "ArrowFunctionExpression" && factory?.type !== "FunctionExpression") || isPresent(factory.returnType) || factory.body === null) return null;
  let body: Node = factory.body;
  if (body.type === "BlockStatement") {
    const last = body.body.at(-1);
    if (last?.type !== "ReturnStatement" || !isPresent(last.argument)) return null;
    body = last.argument;
  }
  return body.type === "ObjectExpression" ? body : null;
}

function collectMembers(
  object: ESTree.ObjectExpression, spec: string, type: string, query: boolean,
  direct: Map<Node, ModuleMember>, references: Map<string, ModuleMember[]>,
): void {
  for (const property of object.properties) {
    if (property.type !== "Property" || property.computed || property.kind !== "init") continue;
    const name = getPropertyName(property);
    if (name === null || !IDENTIFIER.test(name)) continue;
    const memberType = query ? `${type}.${name}` : `${type}[${JSON.stringify(name)}]`;
    if (property.value.type === "ObjectExpression") {
      collectMembers(property.value, spec, memberType, query, direct, references);
      continue;
    }
    const returned = returnedObject(property.value);
    if (returned !== null) {
      const result = returned.awaited ? `Awaited<ReturnType<${memberType}>>` : `ReturnType<${memberType}>`;
      collectMembers(returned.object, spec, result, false, direct, references);
      continue;
    }
    const member = { spec, type: memberType };
    const root = mockRoot(property.value);
    if (root.type === "CallExpression") direct.set(root, member);
    const reference = referenceName(root);
    if (reference !== null) references.set(reference, [...(references.get(reference) ?? []), member]);
  }
}

function returnedObject(node: Node): { object: ESTree.ObjectExpression; awaited: boolean } | null {
  if (node.type !== "ArrowFunctionExpression" || node.body.type === "BlockStatement") return null;
  const body = unwrapExpression(node.body);
  if (body.type === "ObjectExpression") return { object: body, awaited: node.async };
  const [value] = body.type === "CallExpression" ? body.arguments : [];
  const resolved = body.type === "CallExpression" && body.callee.type === "MemberExpression" &&
    body.callee.object.type === "Identifier" && body.callee.object.name === "Promise" &&
    getPropertyName(body.callee) === "resolve" && value !== undefined ? unwrapExpression(value) : null;
  return resolved?.type === "ObjectExpression" ? { object: resolved, awaited: true } : null;
}

function mockRoot(node: Node): Node {
  let current = unwrapExpression(node);
  while (current.type === "CallExpression" && current.callee.type === "MemberExpression" &&
    CONFIGURATION.test(getPropertyName(current.callee) ?? "")) current = unwrapExpression(current.callee.object);
  return current;
}

function referenceName(node: Node): string | null {
  if (node.type === "Identifier") return node.name;
  if (node.type !== "MemberExpression" || node.computed || node.object.type !== "Identifier") return null;
  const property = getPropertyName(node);
  return property === null ? null : `${node.object.name}.${property}`;
}

function mockedMember(source: SourceCode, mocks: ModuleMocks, node: ESTree.CallExpression, chain: Node): ModuleMember | null {
  const direct = mocks.direct.get(node);
  if (direct !== undefined) return direct;
  const parent = parentOf(outerExpression(chain));
  const name = parent?.type === "VariableDeclarator" && parent.id.type === "Identifier" && topLevel(parent)
    ? parent.id.name
    : parent?.type === "Property" ? hoistedName(source, parent) : null;
  const candidates = name === null ? [] : mocks.references.get(name) ?? [];
  const unique = new Map(candidates.map((member) => [member.type, member]));
  return unique.size === 1 ? [...unique.values()][0] ?? null : null;
}

function configuration(node: Node): ESTree.CallExpression | null {
  const member = parentOf(outerExpression(node));
  const invocation = member === null ? null : parentOf(member);
  return member?.type === "MemberExpression" && member.object === outerExpression(node) &&
    CONFIGURATION.test(getPropertyName(member) ?? "") && invocation?.type === "CallExpression" &&
    invocation.callee === member ? invocation : null;
}

function topLevel(declarator: Node): boolean {
  const declaration = parentOf(declarator);
  return declaration?.type === "VariableDeclaration" && parentOf(declaration)?.type === "Program";
}

function hoistedName(source: SourceCode, property: Node): string | null {
  const key = getPropertyName(property);
  const object = parentOf(property);
  const factory = object === null ? null : enclosingFactory(object);
  const call = factory === null ? null : directArgumentCall(factory);
  const declarator = call === null || testVitestMockMethod(source, call) !== "hoisted" ? null : parentOf(outerExpression(call));
  if (key === null || declarator?.type !== "VariableDeclarator" || !topLevel(declarator)) return null;
  if (declarator.id.type === "Identifier") return `${declarator.id.name}.${key}`;
  if (declarator.id.type !== "ObjectPattern") return null;
  for (const binding of declarator.id.properties) {
    if (binding.type !== "Property" || getPropertyName(binding) !== key) continue;
    const local = binding.value.type === "AssignmentPattern" ? binding.value.left : binding.value;
    return local.type === "Identifier" ? local.name : null;
  }
  return null;
}

function enclosingFactory(object: Node): Node | null {
  const parent = parentOf(outerExpression(object));
  if (parent?.type === "ArrowFunctionExpression") return parent;
  const block = parent?.type === "ReturnStatement" ? parentOf(parent) : null;
  const factory = block === null ? null : parentOf(block);
  return factory?.type === "ArrowFunctionExpression" || factory?.type === "FunctionExpression" ? factory : null;
}
