/** @fileoverview prefer-required-constructor-parameters — make construction choices explicit. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "prefer-required-constructor-parameters";
const BUILTIN_ERRORS: ReadonlySet<string> = new Set([
  "AggregateError", "DOMException", "Error", "EvalError", "RangeError", "ReferenceError", "SyntaxError", "TypeError", "URIError",
]);

function builtinErrorBase(base: Node | null, source: SourceCode, seen = new Set<Node>()): boolean {
  if (base === null || seen.has(base)) return false;
  seen.add(base);
  if (base.type === "Identifier") {
    const binding = findVariable(source.getScope(base), base.name);
    if ((binding?.defs.length ?? 0) === 0) return BUILTIN_ERRORS.has(base.name);
    const declaration = binding?.defs[0]?.node;
    return declaration?.type === "ClassDeclaration" && builtinErrorBase(declaration.superClass, source, seen);
  }
  return base.type === "MemberExpression" && base.object.type === "Identifier" && base.object.name === "globalThis" &&
    (findVariable(source.getScope(base.object), "globalThis")?.defs.length ?? 0) === 0 &&
    BUILTIN_ERRORS.has(getPropertyName(base) ?? "");
}

function optionalBinding(parameter: Node): Node | null {
  if (parameter.type === "TSParameterProperty") return optionalBinding(parameter.parameter);
  if (parameter.type === "AssignmentPattern") return parameter.left;
  if (parameter.type === "Identifier" || parameter.type === "ObjectPattern" || parameter.type === "ArrayPattern") {
    return parameter.optional ? parameter : null;
  }
  return null;
}

function errorOptions(binding: Node, source: SourceCode): boolean {
  if (binding.type !== "Identifier") return false;
  const type = binding.typeAnnotation?.typeAnnotation;
  return type?.type === "TSTypeReference" && type.typeName.type === "Identifier" && type.typeName.name === "ErrorOptions" &&
    (findVariable(source.getScope(type.typeName), "ErrorOptions")?.defs.length ?? 0) === 0;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Make constructor configuration and dependencies explicit at the call site.", url: docsUrl(NAME) },
    schema: [],
    messages: { required: "Require this constructor parameter so callers state their choice explicitly." },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return /\.[cm]?tsx?$/u.test(file.filename) && !isTestFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      MethodDefinition(node: ESTree.MethodDefinition) {
        if (node.kind !== "constructor" || node.value.type === "TSEmptyBodyFunctionExpression") return;
        const body = parentOf(node);
        const owner = body === null ? null : parentOf(body);
        if (body?.type !== "ClassBody" || (owner?.type !== "ClassDeclaration" && owner?.type !== "ClassExpression") ||
          body.body.some(member => member !== node && member.type === "MethodDefinition" && member.kind === "constructor")) return;
        const source = context.sourceCode;
        if (builtinErrorBase(owner.superClass, source)) return;
        for (const parameter of node.value.params) {
          const optional = optionalBinding(parameter);
          if (optional !== null && !errorOptions(optional, source)) context.report({ node: optional, messageId: "required" });
        }
      },
    };
  },
});
