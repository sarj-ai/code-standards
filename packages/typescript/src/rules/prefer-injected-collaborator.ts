/** @fileoverview prefer-injected-collaborator — compose a reused collaborator outside its consumer. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachOwnAstChild, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile, scopedFilename } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { constructorFacts, invokedInstanceField, serviceFile } from "./_service-class.js";

const NAME = "prefer-injected-collaborator";
const COLLABORATOR_NAME = /(?:Client|Gateway|Handler|Repo|Repository|Service|Store)$/u;
const COMPOSITION_PATH = /(?:^|\/)(?:composition|wiring|entrypoints?)(?:\/|\.)/u;

function instanceField(node: Node): string | null {
  if (node.type !== "MemberExpression" || node.object.type !== "ThisExpression") return null;
  return node.property.type === "PrivateIdentifier" ? `#${node.property.name}` : getPropertyName(node);
}

function importedImplementation(callee: Node, source: SourceCode): string | null {
  if (callee.type !== "Identifier") return null;
  const binding = findVariable(source.getScope(callee), callee.name);
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (definition?.type !== "ImportBinding") return null;
  const specifier = definition.node;
  const declaration = parentOf(specifier);
  if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type") return null;
  const path = declaration.source.value;
  if (!path.startsWith("./") && !path.startsWith("../") && !path.startsWith("@sarj-ai/")) return null;
  const name = specifier.type === "ImportSpecifier" && specifier.imported.type === "Identifier" ? specifier.imported.name : callee.name;
  return COLLABORATOR_NAME.test(name) ? name : null;
}

function existingArgument(
  node: Node,
  constructor: ESTree.Function,
  retainedFields: ReadonlySet<string>,
  source: SourceCode,
): boolean {
  const field = instanceField(node);
  if (field !== null) return retainedFields.has(field);
  const value = node.type === "MemberExpression" && !node.computed ? node.object : node;
  if (value.type !== "Identifier") return false;
  const binding = findVariable(source.getScope(value), value.name);
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  return definition?.type === "Parameter" && definition.node === constructor &&
    binding?.references.every(reference => !reference.isWrite() || reference.init === true) === true;
}

function constructedField(statement: ESTree.Statement): { field: string; call: ESTree.NewExpression } | null {
  const assignment = statement.type === "ExpressionStatement" ? statement.expression : null;
  if (assignment?.type !== "AssignmentExpression" || assignment.operator !== "=") return null;
  const field = instanceField(assignment.left);
  const value = assignment.right;
  const call = value.type === "LogicalExpression" && value.operator === "??" ? value.right : value;
  return field !== null && call.type === "NewExpression" && call.arguments.length > 0 ? { field, call } : null;
}

function invokedFields(owner: ESTree.Class, constructor: ESTree.MethodDefinition): ReadonlySet<string> {
  const invoked = new Set<string>();
  function visit(node: Node): void {
    if (node.type === "ClassDeclaration" || node.type === "ClassExpression") return;
    if (node.type === "CallExpression") {
      const field = invokedInstanceField(node);
      if (field !== null) invoked.add(field);
    }
    forEachOwnAstChild(node, visit);
  }
  for (const member of owner.body.body) {
    if (member !== constructor) visit(member);
  }
  return invoked;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Inject a collaborator constructed from dependencies the consumer already has.", url: docsUrl(NAME) },
    schema: [],
    messages: { inject: "Compose `{{implementation}}` at the application boundary and inject it into this consumer." },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text) && !COMPOSITION_PATH.test(scopedFilename(file));
      },
      MethodDefinition(node) {
        if (node.kind !== "constructor" || node.value.type !== "FunctionExpression" || node.value.body === null) return;
        const body = parentOf(node);
        const owner = body === null ? null : parentOf(body);
        if ((owner?.type !== "ClassDeclaration" && owner?.type !== "ClassExpression") ||
          owner.superClass !== null || owner.decorators.length > 0) return;
        const candidates = node.value.body.body.flatMap(statement => constructedField(statement) ?? []);
        if (candidates.length === 0) return;
        const source = context.sourceCode;
        const constructor = node.value;
        const retention = constructorFacts(owner, serviceFile(source.ast));
        const fields = new Set(retention?.collaborators.flatMap(dependency => dependency.fields));
        const invoked = invokedFields(owner, node);
        for (const { field, call } of candidates) {
          const implementation = importedImplementation(call.callee, source);
          if (implementation !== null && invoked.has(field) && call.arguments.every(argument =>
            existingArgument(argument, constructor, fields, source))) {
            context.report({ node: call, messageId: "inject", data: { implementation } });
          }
        }
      },
    };
  },
});
