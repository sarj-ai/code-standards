/**
 * @fileoverview no-conditional-empty-object-spread — build conditional properties explicitly instead of spreading an empty-object branch.
 *
 * Port of the 18.x `no-conditional-empty-object-spread` rule. Same
 * algorithm; the generated-file gate runs in `before()`.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-conditional-empty-object-spread.test.ts
 */

import type { VisitorWithHooks } from "@oxlint/plugins";

import { defineRule, type Node, type SourceCode } from "../types.js";
import { parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-conditional-empty-object-spread";

function isEmptyObject(node: Node): boolean {
  return node.type === "ObjectExpression" && node.properties.length === 0;
}

const CONSTANT_NAME_RE = /^[A-Z][A-Z0-9_]*$/u;

/** TypeScript gives `false && {}` the type `false`, which an object cannot spread. */
function hasFixedValue(test: Node, sourceCode: Readonly<SourceCode>): boolean {
  const value = unwrapExpression(test);
  if (value.type === "Literal") return true;
  if (value.type === "UnaryExpression" && value.operator === "!") return hasFixedValue(value.argument, sourceCode);
  if (value.type === "LogicalExpression") return hasFixedValue(value.left, sourceCode) || hasFixedValue(value.right, sourceCode);
  if (value.type !== "Identifier") return false;
  const definition = findVariable(sourceCode.getScope(value), value.name)?.defs[0]?.node;
  if (definition?.type === "ImportSpecifier") return CONSTANT_NAME_RE.test(value.name);
  return definition?.type === "VariableDeclarator" && definition.init !== null && definition.range[1] <= value.range[0] &&
    definition.id.type === "Identifier" && hasFixedValue(definition.init, sourceCode);
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Build conditional properties explicitly instead of spreading an empty-object branch.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      avoid:
        "Build conditional fields explicitly instead of spreading an empty object branch. Preserve omission and evaluation order.",
    },
  },
  createOnce(context): VisitorWithHooks {
    return {
      before(): boolean | void {
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text)) return false;
      },
      SpreadElement(node): void {
        const conditional = node.argument;
        if (parentOf(node)?.type !== "ObjectExpression" || conditional.type !== "ConditionalExpression") return;
        const emptyConsequent = isEmptyObject(conditional.consequent);
        if (!emptyConsequent && !isEmptyObject(conditional.alternate)) return;
        const { sourceCode } = context;
        const populated = emptyConsequent ? conditional.alternate : conditional.consequent;
        const canFix = populated.type === "ObjectExpression" && populated.properties.length > 0 &&
          sourceCode.getCommentsInside(conditional).length === 0 && !hasFixedValue(conditional.test, sourceCode);
        context.report({
          node,
          messageId: "avoid",
          ...(canFix && {
            fix: (fixer) => fixer.replaceText(conditional,
              `${emptyConsequent ? "!" : "!!"}(${sourceCode.getText(conditional.test)}) && (${sourceCode.getText(populated)})`),
          }),
        });
      },
    };
  },
});
