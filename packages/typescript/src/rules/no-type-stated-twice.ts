/** @fileoverview no-type-stated-twice — a declaration with a type annotation does not say the type again in its value. */

import { defineRule, type Node } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isUnshadowedGlobal } from "../utils/static-string.js";

const NAME = "no-type-stated-twice";

interface AnnotatedPlace {
  readonly type: Node;
  /** The value of the declaration itself, not a member of it. */
  readonly isWhole: boolean;
  readonly isConst: boolean;
}

/** The annotated declaration that types `value`. A destructuring pattern can read a tuple, so only a plain name counts. */
function annotatedPlace(value: Node): AnnotatedPlace | null {
  let node = value;
  let parent = parentOf(node);
  while (parent?.type === "ArrayExpression" || parent?.type === "ObjectExpression" || parent?.type === "Property" && parent.value === node) {
    node = parent;
    parent = parentOf(node);
  }
  let declared: Node | null = null;
  if (parent?.type === "VariableDeclarator") declared = parent.id;
  else if (parent?.type === "AssignmentPattern") declared = parent.left;
  else if (parent?.type === "PropertyDefinition") declared = parent;
  if (declared?.type !== "Identifier" && declared?.type !== "PropertyDefinition" || declared.typeAnnotation == null) return null;
  const declaration = parent === null ? null : parentOf(parent);
  return { type: declared.typeAnnotation.typeAnnotation, isWhole: node === value, isConst: declaration?.type === "VariableDeclaration" && declaration.kind === "const" };
}

function isLiteralList(node: Node): boolean {
  return node.type === "ArrayExpression" && node.elements.every((element) => element?.type === "Literal");
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "State the type of a declaration once.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      typeArgument: "The annotation `ReadonlySet{{type}}` already gives the Set its type. Remove `{{type}}` after `new Set`.",
      constAssertion: "The annotation decides the type of this declaration, so `as const` has no effect. Remove `as const`.{{alternative}}",
      mutableArray: "`as const` does not protect this array, because its annotation is mutable. Make the annotation `readonly` and remove `as const`.{{alternative}}",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return (text.includes("as const") || text.includes("new Set<")) && !isTestFile(context) && !isGeneratedFile(context, text);
      },
      TSAsExpression(node) {
        const source = context.sourceCode;
        const { expression, typeAnnotation } = node;
        if (source.getText(typeAnnotation) !== "const") return;
        const isList = expression.type === "ArrayExpression";
        const place = annotatedPlace(node);
        if (place === null || (place.isWhole ? !isList && expression.type !== "ObjectExpression" : expression.type !== "Literal")) return;
        const alternative = place.isWhole && place.isConst ? " If you want the literal types, remove the annotation instead and write `as const satisfies` with that type." : "";
        if (isList && (place.type.type === "TSArrayType" || place.type.type === "TSTupleType")) {
          context.report({ node: typeAnnotation, messageId: "mutableArray", data: { alternative } });
          return;
        }
        const [, end] = expression.range;
        // Without a separator, a next line that starts with `[` or `(` would continue the value.
        const assertion = /^(\s*as\s+const)\s*[;,)\]}]/u.exec(source.text.slice(end))?.[1];
        const compiles = (!isList || place.type.type === "TSTypeOperator") && !/\.\.\.|`/u.test(source.getText(expression));
        context.report({
          node: typeAnnotation,
          messageId: "constAssertion",
          data: { alternative },
          fix: (fixer) => compiles && assertion !== undefined ? fixer.removeRange([end, end + assertion.length]) : null,
        });
      },
      NewExpression(node) {
        const source = context.sourceCode;
        const { callee, typeArguments, arguments: [elements] } = node;
        if (typeArguments == null || callee.type !== "Identifier" || callee.name !== "Set" || elements !== undefined && !isLiteralList(elements)) return;
        const type = source.getText(typeArguments);
        const place = annotatedPlace(node);
        if (place !== null && source.getText(place.type) === `ReadonlySet${type}` && isUnshadowedGlobal(source, callee)) {
          context.report({ node: typeArguments, messageId: "typeArgument", data: { type }, fix: (fixer) => fixer.remove(typeArguments) });
        }
      },
    };
  },
});
