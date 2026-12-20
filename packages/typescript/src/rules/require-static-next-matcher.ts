/**
 * @fileoverview require-static-next-matcher — Next.js matcher configuration must be statically analyzable at build time.
 *
 * Port of the 18.x `require-static-next-matcher` rule. Same algorithm;
 * the filename gate runs in `before()`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/require-static-next-matcher.test.ts
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { findVariable, getPropertyName } from "../utils/static-string.js";
import { staticMatcherFix } from "./_static-matcher-fix.js";

const NAME = "require-static-next-matcher";
const NEXT_ENTRY_FILE = /(?:^|[/\\])(?:middleware|proxy)\.[cm]?[jt]sx?$/u;

function isStaticValue(node: Node): boolean {
  const value = unwrapExpression(node);
  if (value.type === "Literal") {
    return true;
  }
  if (value.type === "TemplateLiteral") {
    return value.expressions.length === 0;
  }
  if (value.type === "ArrayExpression") {
    return value.elements.every(
      (element) => element !== null && element.type !== "SpreadElement" && isStaticValue(element),
    );
  }
  if (value.type === "ObjectExpression") {
    return value.properties.every(
      (property) =>
        property.type === "Property" &&
        property.kind === "init" &&
        !property.computed &&
        (property.value as Node).type !== "AssignmentPattern" &&
        isStaticValue(property.value),
    );
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    fixable: "code",
    docs: {
      description: "Require Next.js middleware and proxy matcher configuration to contain only build-time literals.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      dynamicMatcher:
        "Keep Next.js matcher strings, arrays and object fields literal in the exported config. Dynamic values such as variables are not supported by its build-time static analysis and can be ignored.",
    },
  },
  createOnce(context) {
    function inspectConfigInit(init: Node): void {
      const config = resolveConfigObject(init);
      if (config === null) return;
      for (const property of config.properties) {
        if (
          property.type !== "Property" ||
          getPropertyName(property) !== "matcher" ||
          (property.value as Node).type === "AssignmentPattern"
        ) {
          continue;
        }
        if (!isStaticValue(property.value)) {
          const fix = staticMatcherFix(context.sourceCode, property);
          context.report({
            node: property.value,
            messageId: "dynamicMatcher",
            ...(fix !== null && { fix }),
          });
        }
      }
    }

    function resolveConfigObject(init: Node): ESTree.ObjectExpression | null {
      let config = unwrapExpression(init);
      if (config.type === "Identifier") {
        const variable = findVariable(context.sourceCode.getScope(config), config.name);
        const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
        if (def?.node.type === "VariableDeclarator" && def.node.init !== null) {
          config = unwrapExpression(def.node.init);
        }
      }
      return config.type === "ObjectExpression" ? config : null;
    }

    function exportedConfigInit(specifier: ESTree.ExportSpecifier): Node | null {
      if (specifier.exportKind === "type" || specifier.local.type !== "Identifier") return null;
      const exported = specifier.exported.type === "Identifier" ? specifier.exported.name : specifier.exported.value;
      if (exported !== "config") return null;
      const variable = findVariable(context.sourceCode.getScope(specifier.local), specifier.local.name);
      const def = variable?.defs.length === 1 ? variable.defs[0] : undefined;
      return def?.node.type === "VariableDeclarator" ? def.node.init : null;
    }

    return {
      before(): boolean | void {
        if (!NEXT_ENTRY_FILE.test(context.filename)) return false;
      },
      ExportNamedDeclaration(node): void {
        if (node.declaration?.type === "VariableDeclaration") {
          for (const declaration of node.declaration.declarations) {
            if (declaration.id.type === "Identifier" && declaration.id.name === "config" && declaration.init !== null) {
              inspectConfigInit(declaration.init);
            }
          }
          return;
        }
        if (node.source !== null || node.exportKind === "type") return;
        for (const specifier of node.specifiers) {
          const init = exportedConfigInit(specifier);
          if (init !== null) inspectConfigInit(init);
        }
      },
    };
  },
});
