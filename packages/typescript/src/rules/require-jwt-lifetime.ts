/**
 * @fileoverview require-jwt-lifetime — Require a lifetime when verifying a JWT.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "require-jwt-lifetime";

type Identifier = Extract<Node, { type: "Identifier" }>;

function isJoseValueImport(declaration: Node): boolean {
  return declaration.type === "ImportDeclaration" && declaration.importKind !== "type" && declaration.source.value === "jose";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Require an expiration claim or a maximum token age when verifying a JWT.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: { lifetime: "Require the JWT exp claim or set maxTokenAge in the verification options." },
  },
  createOnce(context) {
    function isVerifier(node: Node): boolean {
      node = unwrapExpression(node);
      if (node.type === "Identifier") return isNamedVerifierImport(node);
      return node.type === "MemberExpression" && getPropertyName(node) === "jwtVerify" &&
        node.object.type === "Identifier" && isJoseNamespace(node.object);
    }
    /** `import { jwtVerify } from "jose"`, as a value. */
    function isNamedVerifierImport(node: Identifier): boolean {
      const variable = findVariable(context.sourceCode.getScope(node), node.name);
      const specifier = variable?.defs.length === 1 ? variable.defs[0]?.node : undefined;
      return specifier?.type === "ImportSpecifier" && specifier.importKind !== "type" &&
        specifier.imported.type === "Identifier" && specifier.imported.name === "jwtVerify" && isJoseValueImport(specifier.parent);
    }
    /** `import * as jose from "jose"`, as a value. */
    function isJoseNamespace(node: Identifier): boolean {
      const specifier = findVariable(context.sourceCode.getScope(node), node.name)?.defs[0]?.node;
      return specifier?.type === "ImportNamespaceSpecifier" && isJoseValueImport(specifier.parent);
    }
    function missingLifetime(options: ESTree.Argument | undefined): boolean {
      if (options === undefined) return true;
      const value = unwrapExpression(options);
      if (value.type !== "ObjectExpression") return false;
      const properties = new Map<string, Node>();
      for (const property of value.properties) {
        if (property.type !== "Property" || property.kind !== "init" || property.method) return false;
        const name = getPropertyName(property);
        if (name === null || name === "__proto__") return false;
        properties.set(name, unwrapExpression(property.value));
      }
      return !hasMaxAge(properties.get("maxTokenAge")) && !hasExpirationClaim(properties.get("requiredClaims"));
    }
    function hasMaxAge(value: Node | undefined): boolean {
      if (value === undefined) return false;
      const duration = staticString(value);
      if (duration !== null) return duration.trim() !== "";
      if (value.type !== "Literal") return true;
      return typeof value.value === "number" && Number.isFinite(value.value);
    }
    function hasExpirationClaim(value: Node | undefined): boolean {
      if (value === undefined) return false;
      if (value.type !== "ArrayExpression") return true;
      return value.elements.some(element => {
        if (element === null) return false;
        const claim = unwrapExpression(element);
        return claim.type !== "Literal" || claim.value === "exp";
      });
    }
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return !isGeneratedFile(file, context.sourceCode.text) && !isTestFile(file) &&
          context.sourceCode.ast.body.some(isJoseValueImport);
      },
      CallExpression(node) {
        if (!isVerifier(node.callee) || node.arguments.slice(0, 3).some(argument => argument.type === "SpreadElement") ||
          !missingLifetime(node.arguments[2])) return;
        context.report({ node, messageId: "lifetime" });
      },
    };
  },
});
