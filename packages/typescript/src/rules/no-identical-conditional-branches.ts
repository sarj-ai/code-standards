/** @fileoverview no-identical-conditional-branches — a conditional expression with the same code on both sides decides nothing. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-identical-conditional-branches";
const BINDING_PARENTS: ReadonlySet<string> = new Set([
  "ArrayPattern", "AssignmentPattern", "ObjectPattern", "Property", "VariableDeclarator",
]);

function sameTokens(left: Node, right: Node, source: SourceCode): boolean {
  const [leftText, rightText] = [left, right].map((node) => source.getText(node).replaceAll(/\s+/gu, ""));
  if (leftText !== rightText) return false;
  const rightTokens = source.getTokens(right);
  return source.getTokens(left).every((token, index) => token.value === rightTokens[index]?.value);
}

function variablesIn(root: Node, source: SourceCode): readonly Identifier[] {
  const found: Identifier[] = [];
  const visit = (node: Node): void => {
    if (node.type === "Identifier") found.push(node);
    else if (node.type === "MemberExpression" && !node.computed) visit(node.object);
    else if (node.type === "Property" && !node.computed) visit(node.value);
    else forEachAstChild(node, source.visitorKeys, visit);
  };
  visit(root);
  return found;
}

/** The names read in `root`, with the names that each of them is declared with or from. */
function relatedNames(root: Node, source: SourceCode): ReadonlySet<string> {
  return new Set(variablesIn(root, source).flatMap((identifier) => {
    let declared: Node | undefined = findVariable(source.getScope(identifier), identifier.name)?.defs[0]?.name;
    for (let parent = declared && parentOf(declared); parent && BINDING_PARENTS.has(parent.type); parent = parentOf(parent)) declared = parent;
    return [identifier, ...declared === undefined ? [] : variablesIn(declared, source)].map(({ name }) => name);
  }));
}

/** `isText(value) ? show(value) : show(value)` can be there to give an overloaded function one member of a union at a time. */
function mayNarrowArgument({ test, consequent }: ESTree.ConditionalExpression, source: SourceCode): boolean {
  const tested = relatedNames(test, source);
  const visit = (node: Node): boolean =>
    (node.type === "CallExpression" || node.type === "NewExpression") &&
      node.arguments.some((argument) => [...relatedNames(argument, source)].some((name) => tested.has(name))) ||
    forEachAstChild(node, source.visitorKeys, visit);
  return visit(consequent);
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not write a conditional expression whose two branches are the same.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      identical: "Both branches of this conditional are the same. Either one branch is wrong and should be corrected, or the condition is not needed and should be removed, keeping any call in it that has an effect.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return !isGeneratedFile(context, context.sourceCode.text);
      },
      ConditionalExpression(node) {
        if (!sameTokens(node.consequent, node.alternate, context.sourceCode) || mayNarrowArgument(node, context.sourceCode)) return;
        context.report({ node, messageId: "identical" });
      },
    };
  },
});
