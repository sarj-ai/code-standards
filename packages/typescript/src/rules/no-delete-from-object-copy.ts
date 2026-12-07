/** @fileoverview no-delete-from-object-copy — Build an object copy without the property being omitted. */

import { defineRule } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";

const NAME = "no-delete-from-object-copy";
const SUMMARY = "Build an object copy without the property being omitted.";

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: { omit: "Use rest destructuring to build the copy without this property." },
  },
  createOnce(context) {
    return {
      before() {
        const path = { filename: context.filename, cwd: context.cwd };
        if (isGeneratedFile(path, context.sourceCode.text)) return false;
        return undefined;
      },
      UnaryExpression(node) {
        if (node.operator !== "delete") return;
        const access = unwrapExpression(node.argument);
        if (access.type !== "MemberExpression" || access.optional || access.object.type !== "Identifier" ||
          getPropertyName(access) === null) return;
        const statement = parentOf(node);
        const block = statement === null ? null : parentOf(statement);
        if (statement?.type !== "ExpressionStatement" || block?.type !== "BlockStatement") return;
        const previous = block.body[block.body.indexOf(statement) - 1];
        if (previous?.type !== "VariableDeclaration" || previous.kind !== "const" || previous.declarations.length !== 1) return;
        const declaration = previous.declarations[0];
        const value = declaration?.init;
        if (declaration?.id.type !== "Identifier" || value?.type !== "ObjectExpression" ||
          value.properties.length !== 1 || value.properties[0]?.type !== "SpreadElement") return;
        const source = context.sourceCode;
        const binding = findVariable(source.getScope(access.object), access.object.name);
        if (binding?.defs.length === 1 && binding.defs[0]?.node === declaration) context.report({ node, messageId: "omit" });
      },
    };
  },
});
