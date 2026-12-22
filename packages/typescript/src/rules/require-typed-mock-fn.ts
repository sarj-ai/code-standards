/** @fileoverview require-typed-mock-fn — keep stored or configured Vitest mocks tied to their function signatures. */

import { defineRule, type Context, type ESTree, type Node, type SourceCode } from "../types.js";
import { directArgumentCall, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isPresent } from "../utils/is-present.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { tsrsServices } from "../utils/tsrs-services.js";
import { contextualMockType, directJsxMockContract, provenDirectJsxContract, type DirectJsxMockContract } from "./_contextual-mock-type.js";
import { MOCK_CONFIGURATION, mockConfiguration, moduleMockMembers, type MockUses, type ModuleMember } from "./_module-mock-members.js";
import { testVitestMockMethod } from "./_test-vitest-mock-method.js";

const NAME = "require-typed-mock-fn";
const FACTORIES: ReadonlySet<string> = new Set(["mock", "doMock", "hoisted"]);

interface JsxMockCandidate { readonly node: ESTree.CallExpression; readonly contract: DirectJsxMockContract }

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
    let mocks: ESTree.CallExpression[] = [];
    let uses: MockUses = { configurations: [], writes: [], declarators: [] };
    return {
      before() {
        mocks = [];
        uses = { configurations: [], writes: [], declarators: [] };
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        return undefined;
      },
      CallExpression(node: ESTree.CallExpression): void {
        const source = context.sourceCode;
        const method = node.callee.type === "MemberExpression" ? getPropertyName(node.callee) : null;
        if (method === "assign") uses.writes.push(node);
        if (MOCK_CONFIGURATION.test(method ?? "")) {
          uses.configurations.push(node);
          return;
        }
        if (node.arguments.length !== 0 || isPresent(node.typeArguments) ||
            testVitestMockMethod(source, node) !== "fn") return;
        const parent = parentOf(node);
        const untypedBinding = parent?.type === "VariableDeclarator" && parent.init === node &&
          parent.id.type === "Identifier" && !isPresent(parent.id.typeAnnotation);
        const untypedFactoryMember = parent?.type === "Property" && parent.value === node &&
          factoryProperty(source, parent);
        if (untypedBinding || mockConfiguration(node) !== null || untypedFactoryMember) mocks.push(node);
      },
      AssignmentExpression(node: ESTree.AssignmentExpression): void {
        uses.writes.push(node.left);
      },
      ForInStatement(node: ESTree.ForInStatement): void {
        uses.writes.push(node.left);
      },
      ForOfStatement(node: ESTree.ForOfStatement): void {
        uses.writes.push(node.left);
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        uses.declarators.push(node);
      },
      "Program:exit"() {
        if (mocks.length === 0) return;
        const source = context.sourceCode;
        const memberOf = moduleMockMembers(source, uses);
        const typescript = /\.(?:[cm]?ts|tsx)$/iu.test(context.filename);
        const jsxCandidates: JsxMockCandidate[] = [];
        for (const node of mocks) {
          let chain: Node = node;
          for (let next = mockConfiguration(chain); next !== null; next = mockConfiguration(chain)) chain = next;
          const member = memberOf(node, chain);
          const contextual = member === null && typescript ? contextualMockType(source, chain) : null;
          const jsx = member === null && contextual === null && typescript ? directJsxMockContract(source, chain) : null;
          if (jsx === null) reportMock(context, node, member, contextual);
          else jsxCandidates.push({ node, contract: jsx });
        }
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
      data: { spec: member.spec, type: member.type },
      fix: (fixer) => fixer.insertTextAfter(node.callee, `<${member.type}>`),
    }],
  });
}
