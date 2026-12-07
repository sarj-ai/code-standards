/** @fileoverview no-per-call-client — inject a reusable client at the composition boundary. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction, isConstDeclaration } from "../utils/stable-value-binding.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-per-call-client";
const CLIENT = /(?:Api|Client)$/u;

function importedClient(callee: Node, source: SourceCode): string | undefined {
  if (callee.type !== "Identifier") return undefined;
  const binding = findVariable(source.getScope(callee), callee.name);
  const definition = binding?.defs.length === 1 ? binding.defs[0] : undefined;
  if (definition?.type !== "ImportBinding") return undefined;
  const specifier = definition.node;
  const declaration = parentOf(specifier);
  if (declaration?.type !== "ImportDeclaration" || declaration.importKind === "type") return undefined;
  const from = declaration.source.value;
  if (!from.startsWith("./") && !from.startsWith("../") && !from.startsWith("@sarj-ai/")) return undefined;
  const name = specifier.type === "ImportSpecifier" && specifier.imported.type === "Identifier" ? specifier.imported.name : callee.name;
  return CLIENT.test(name) ? name : undefined;
}

function invokedMember(node: Node): boolean {
  const object = outerExpression(node);
  const member = parentOf(object);
  if (member?.type !== "MemberExpression" || member.object !== object || member.computed) return false;
  const call = parentOf(member);
  return call?.type === "CallExpression" && call.callee === member;
}

function staysWithinMethod(node: ESTree.NewExpression, method: ESTree.MethodDefinition, source: SourceCode): boolean {
  if (invokedMember(node)) return true;
  const object = outerExpression(node);
  const declaration = parentOf(object);
  if (declaration?.type !== "VariableDeclarator" || declaration.init !== object || declaration.id.type !== "Identifier" ||
    !isConstDeclaration(parentOf(declaration))) return false;
  const binding = source.getDeclaredVariables(declaration)[0];
  if (binding === undefined) return false;
  const uses = binding.references.filter(reference => reference.init !== true);
  return uses.length > 0 && uses.every(reference => reference.isReadOnly() &&
    enclosingFunction(reference.identifier) === method.value && invokedMember(reference.identifier));
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Inject clients that are reconstructed for each instance method call.", url: docsUrl(NAME) },
    schema: [],
    messages: { client: "Construct `{{client}}` with its intended lifetime at composition time and inject it into the class." },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      NewExpression(node) {
        const owner = enclosingFunction(node);
        const method = owner === null ? null : parentOf(owner);
        if (method?.type !== "MethodDefinition" || method.static || method.kind !== "method") return;
        const source = context.sourceCode;
        const client = importedClient(node.callee, source);
        if (client !== undefined && staysWithinMethod(node, method, source)) {
          context.report({ node, messageId: "client", data: { client } });
        }
      },
    };
  },
});
