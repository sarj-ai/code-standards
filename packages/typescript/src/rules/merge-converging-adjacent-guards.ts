/** @fileoverview merge-converging-adjacent-guards — join adjacent guards that run the same exit. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";

const NAME = "merge-converging-adjacent-guards";
const EXITS: ReadonlySet<string> = new Set([
  "ReturnStatement",
  "ThrowStatement",
  "ContinueStatement",
  "BreakStatement",
]);
const LOOSE: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression",
  "AssignmentExpression",
  "ConditionalExpression",
  "SequenceExpression",
  "YieldExpression",
]);

function exitKey(sourceCode: SourceCode, node: Node): string | null {
  if (node.type !== "IfStatement" || node.alternate) return null;
  const body = node.consequent.type === "BlockStatement" ? node.consequent.body : [node.consequent];
  const last = body.at(-1);
  if (last === undefined || !EXITS.has(last.type)) return null;
  return JSON.stringify(
    body.flatMap((statement) =>
      sourceCode.getTokens(statement as Node).map((token) => token.value),
    ),
  );
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: "Adjacent if statements end in the same exit.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      mergeConvergingAdjacentGuards:
        "Adjacent if statements run the same exit; join their conditions with `||` under one guard.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let commentStarts: number[];
    const operand = (test: ESTree.Expression) => {
      const text = sourceCode.getText(test);
      return LOOSE.has(test.type) || (test.type === "LogicalExpression" && test.operator === "??")
        ? `(${text})`
        : text;
    };
    const check = (statements: readonly Node[]) => {
      const keys = statements.map((statement) => exitKey(sourceCode, statement));
      for (let index = 1; index < statements.length; index++) {
        const [first, second] = [statements[index - 1] as Node, statements[index] as Node];
        const same =
          keys[index] !== null &&
          keys[index] === keys[index - 1] &&
          !commentStarts.some((start) => start > first.range[0] && start < second.range[1]);
        if (same && !(index > 1 && keys[index - 1] === keys[index - 2])) {
          const [head, tail] = [first as ESTree.IfStatement, second as ESTree.IfStatement];
          context.report({
            node: second,
            messageId: "mergeConvergingAdjacentGuards",
            fix: (fixer) =>
              fixer.replaceTextRange(
                [head.range[0], tail.range[1]],
                `if (${operand(head.test)} || ${operand(tail.test)}) ${sourceCode.getText(head.consequent)}`,
              ),
          });
        }
      }
    };
    return {
      before() {
        sourceCode = context.sourceCode;
        commentStarts = sourceCode.getAllComments().map((comment) => comment.range[0]);
        return !isGeneratedFile(context, sourceCode.text);
      },
      Program: (node: ESTree.Program) => check(node.body),
      BlockStatement: (node: ESTree.BlockStatement) => check(node.body),
      StaticBlock: (node: ESTree.StaticBlock) => check(node.body),
      SwitchCase: (node: ESTree.SwitchCase) => check(node.consequent),
    };
  },
});
