/**
 * @fileoverview no-first-party-module-mock — prefer explicit injection over ambient replacement of first-party modules.
 *
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { importedTestMockNamespace, isUnshadowedTestMockGlobal } from "../utils/test-mock-provenance.js";
import { testModuleIsFirstParty } from "./_test-module-is-first-party.js";

const NAME = "no-first-party-module-mock";

type Options = readonly [{ additionalModulePrefixes?: readonly string[] }];

const MOCK_METHODS: ReadonlySet<string> = new Set(["mock", "doMock", "unstable_mockModule"]);

function namespaceModule(source: SourceCode, node: Node): string | null {
  if (node.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(node), node.name);
  const definition = binding?.defs[0];
  const declaration = definition?.parent;
  return binding?.defs.length === 1 && definition?.type === "ImportBinding" &&
    definition.node.type === "ImportNamespaceSpecifier" &&
    declaration?.type === "ImportDeclaration" && declaration.importKind !== "type"
    ? declaration.source.value : null;
}

export default defineRule({
  meta: {
    defaultOptions: [{ additionalModulePrefixes: [] }],
    type: "problem",
    docs: { description: "Prefer injected collaborators over mocking maintained first-party modules in tests.", url: docsUrl(NAME) },
    schema: [{ type: "object", additionalProperties: false, properties: { additionalModulePrefixes: { description: "Additional maintained module prefixes that tests must not mock.", type: "array", items: { type: "string", minLength: 1 }, uniqueItems: true } } }],
    messages: { noFirstPartyModuleMock: "This test replaces the maintained module `{{module}}`. Inject a narrow collaborator or test the real module; suppress locally only when module lookup or bootstrap behavior is the contract." },
  },
  createOnce(context) {
    let prefixes: readonly string[] = [];
    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
        const [options] = context.options as unknown as Options;
        prefixes = options.additionalModulePrefixes ?? [];
      },
      CallExpression(node: ESTree.CallExpression): void {
        const callee = unwrapExpression(node.callee);
        if (callee.type !== "MemberExpression") return;
        const receiver = unwrapExpression(callee.object);
        const method = getPropertyName(callee);
        if (receiver.type !== "Identifier" || method === null || (method !== "spyOn" && !MOCK_METHODS.has(method))) return;
        const source = context.sourceCode;
        const framework = importedTestMockNamespace(source, receiver) ??
          (isUnshadowedTestMockGlobal(source, receiver) ? receiver.name === "jest" ? "jest" : "vitest" : null);
        if (framework === null) return;
        const [first] = node.arguments;
        if (first === undefined) return;
        const argument = unwrapExpression(first);
        const moduleName = method === "spyOn"
          ? namespaceModule(source, argument)
          : mockedModule(method, framework, node, argument);
        if (moduleName === null || !testModuleIsFirstParty(moduleName, prefixes)) return;
        context.report({ node: argument, messageId: "noFirstPartyModuleMock", data: { module: moduleName } });
      },
    };
  },
});

function mockedModule(method: string, framework: "vitest" | "jest", call: ESTree.CallExpression, argument: Node): string | null {
  if ((method === "unstable_mockModule" && framework !== "jest") ||
      (framework === "jest" && mayBeVirtual(call.arguments[2]))) return null;
  return framework === "vitest" && argument.type === "ImportExpression"
    ? staticString(argument.source)
    : staticString(argument);
}

function mayBeVirtual(options: ESTree.Argument | undefined): boolean {
  if (options === undefined) return false;
  if (options.type !== "ObjectExpression") return true;
  return options.properties.some((property) => {
    if (property.type !== "Property" || property.computed) return true;
    const name = property.key.type === "Identifier" ? property.key.name : property.key.type === "Literal" ? property.key.value : null;
    return name === "virtual" && !(property.value.type === "Literal" && property.value.value === false);
  });
}
