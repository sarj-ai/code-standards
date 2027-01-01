/**
 * @fileoverview require-motion-button-type — require an explicit `type` attribute on `motion.button` and `m.button` elements.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable, scopedStaticString } from "../utils/static-string.js";
import { effectiveAttribute } from "./_web-jsx.js";

const NAME = "require-motion-button-type";
const MOTION_NAMESPACE = /^(?:motion|m)$/u;
const MOTION_MODULE = /^(?:framer-motion|motion)(?:\/|$)/u;
const VALID_TYPES: ReadonlySet<string> = new Set(["button", "submit", "reset"]);

function isMotionButton(opening: ESTree.JSXOpeningElement, source: SourceCode): boolean {
  const { name } = opening;
  if (
    name.type !== "JSXMemberExpression" ||
    name.object.type !== "JSXIdentifier" ||
    name.property.name !== "button" ||
    !MOTION_NAMESPACE.test(name.object.name)
  ) {
    return false;
  }
  const variable = findVariable(source.getScope(name.object), name.object.name);
  if (variable === null || variable.defs.length === 0) return true;
  return variable.defs.every((definition) => {
    if (definition.type !== "ImportBinding") return false;
    const declaration = parentOf(definition.node);
    return (
      declaration?.type === "ImportDeclaration" &&
      typeof declaration.source.value === "string" &&
      MOTION_MODULE.test(declaration.source.value)
    );
  });
}

function invalidStaticType(expression: Node, source: SourceCode): boolean {
  const value = unwrapExpression(expression);
  const text = scopedStaticString(value, source);
  if (text !== null) return !VALID_TYPES.has(text);
  if (value.type === "Literal" || (value.type === "Identifier" && value.name === "undefined")) return true;
  if (value.type === "ConditionalExpression") {
    return invalidStaticType(value.consequent, source) || invalidStaticType(value.alternate, source);
  }
  return false;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Set an explicit type on motion.button elements.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      missingType:
        'Add an explicit `type` attribute (`"button"`, `"submit"`, or `"reset"`) to this motion button so it cannot submit an enclosing form by accident.',
      invalidType:
        'Use a valid button `type` (`"button"`, `"submit"`, or `"reset"`). Any other value falls back to `"submit"` in HTML.',
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const { text } = context.sourceCode;
        if (!/\.\s*button\b/u.test(text) || isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) {
          return false;
        }
      },
      JSXOpeningElement(node: ESTree.JSXOpeningElement): void {
        if (!isMotionButton(node, context.sourceCode)) return;
        const attribute = effectiveAttribute(node, ["type"]);
        if (attribute === undefined) {
          context.report({ node, messageId: "missingType" });
          return;
        }
        if (attribute.type === "JSXSpreadAttribute") return;
        if (attribute.value === null) {
          context.report({ node: attribute, messageId: "invalidType" });
          return;
        }
        const expression =
          attribute.value.type === "JSXExpressionContainer"
            ? attribute.value.expression
            : attribute.value;
        if (expression.type === "JSXEmptyExpression") return;
        if (invalidStaticType(expression, context.sourceCode)) {
          context.report({ node: attribute, messageId: "invalidType" });
        }
      },
    };
  },
});
