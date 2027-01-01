/** @fileoverview no-identical-conditional-branches — a condition with the same result either way decides nothing. */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { hasSideEffect } from "../utils/has-side-effect.js";
import { statementsOf } from "../utils/loop-flow.js";
import { isGeneratedFile } from "../utils/paths.js";
import { findVariable } from "../utils/static-string.js";

const NAME = "no-identical-conditional-branches";
const BINDING_PARENTS: ReadonlySet<string> = new Set([
  "ArrayPattern", "AssignmentPattern", "ObjectPattern", "Property", "VariableDeclarator",
]);

const VALUE_READS: ReadonlySet<string> = new Set(["ChainExpression", "Identifier", "MemberExpression"]);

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

/** What a call takes: its arguments and the object of its method, but not the name of the called function. */
function callInputs(node: Node): readonly Node[] {
  if (node.type === "TaggedTemplateExpression") return node.quasi.expressions;
  if (node.type !== "CallExpression" && node.type !== "NewExpression") return [];
  return node.callee.type === "MemberExpression" ? [node.callee.object, ...node.arguments] : node.arguments;
}

/** `isText(value) ? show(value) : show(value)` can be there to give an overloaded function one member of a union at a time. */
function mayNarrowArgument(test: Node, result: Node, source: SourceCode): boolean {
  const tested = relatedNames(test, source);
  const visit = (node: Node): boolean =>
    callInputs(node).some((input) => [...relatedNames(input, source)].some((name) => tested.has(name))) ||
    forEachAstChild(node, source.visitorKeys, visit);
  return visit(result);
}

/** The value that `x === "a" ? "a" : x` gives in both cases, or null. */
function testedValue({ test, consequent, alternate }: ESTree.ConditionalExpression, source: SourceCode): Node | null {
  if (test.type !== "BinaryExpression" || test.operator !== "===" && test.operator !== "!==") return null;
  const [whenEqual, otherwise] = test.operator === "===" ? [consequent, alternate] : [alternate, consequent];
  const [literal, value] = isExactLiteral(test.right) ? [test.right, test.left] : [test.left, test.right];
  if (!isExactLiteral(literal) || !VALUE_READS.has(value.type) || hasSideEffect(value, source)) return null;
  return sameTokens(literal, whenEqual, source) && sameTokens(value, otherwise, source) ? value : null;
}

/** Whether only this value is equal to it. `0` also equals `-0`. */
function isExactLiteral(node: Node): boolean {
  return node.type === "Literal" ? node.value !== 0 : node.type === "Identifier" && node.name === "undefined";
}

/** The value that `if (test) return value;` and the statement after it both return, or null. */
function returnedEitherWay(guard: ESTree.IfStatement, source: SourceCode): Node | null {
  const parent = parentOf(guard);
  if (guard.alternate !== null || parent === null) return null;
  const { consequent } = guard;
  const guarded = consequent.type === "BlockStatement" && consequent.body.length === 1 ? consequent.body[0] : consequent;
  if (guarded?.type !== "ReturnStatement" || guarded.argument === null) return null;
  const siblings = statementsOf(parent);
  const next = siblings[siblings.indexOf(guard) + 1];
  if (next?.type !== "ReturnStatement" || next.argument === null) return null;
  return sameTokens(guarded.argument, next.argument, source) ? guarded.argument : null;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Do not write a condition that has the same result either way.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      identical: "Both branches of this conditional are the same. Either one branch is wrong and should be corrected, or the condition is not needed and should be removed, keeping any call in it that has an effect.",
      sameReturn: "The next statement returns the same value, so this check decides nothing. Either one of the two values is wrong and should be corrected, or the check is not needed and should be removed, keeping anything in it that has an effect.",
      testedValue: "This conditional always gives `{{value}}`, also when the two are equal. Write `{{value}}` alone, or correct the branch that should differ.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return !isGeneratedFile(context, context.sourceCode.text);
      },
      ConditionalExpression(node) {
        const source = context.sourceCode;
        const value = testedValue(node, source);
        if (value !== null) context.report({ node, messageId: "testedValue", data: { value: source.getText(value) } });
        else if (sameTokens(node.consequent, node.alternate, source) && !mayNarrowArgument(node.test, node.consequent, source)) {
          context.report({ node, messageId: "identical" });
        }
      },
      IfStatement(node) {
        const value = returnedEitherWay(node, context.sourceCode);
        if (value === null || mayNarrowArgument(node.test, value, context.sourceCode)) return;
        context.report({ node, messageId: "sameReturn" });
      },
    };
  },
});
