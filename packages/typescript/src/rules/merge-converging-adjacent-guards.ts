/** @fileoverview merge-converging-adjacent-guards — join adjacent guards that run the same exit. */

import type { Comment, Fix } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { LINE_TERMINATOR } from "../utils/syntax-kinds.js";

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
  "TSAsExpression",
  "TSSatisfiesExpression",
  "YieldExpression",
]);
const LOOPS: ReadonlySet<string> = new Set([
  "DoWhileStatement", "ForInStatement", "ForOfStatement", "ForStatement", "WhileStatement",
]);
const FUNCTIONS: ReadonlySet<string> = new Set([
  "ArrowFunctionExpression", "FunctionDeclaration", "FunctionExpression",
]);
const AST_METADATA: ReadonlySet<string> = new Set(["parent", "loc", "range", "start", "end"]);

type Transfer = ESTree.BreakStatement | ESTree.ContinueStatement | ESTree.ReturnStatement;

function isClosedValue(node: Node): boolean {
  switch (node.type) {
    case "Literal": return true;
    case "Identifier": return node.name === "undefined";
    case "ArrayExpression": return node.elements.every(element => element === null || isClosedValue(element));
    case "ObjectExpression": return node.properties.every(property => property.type === "Property" &&
      !property.computed && property.kind === "init" && !property.method && isClosedValue(property.value));
    case "TemplateLiteral": return node.expressions.length === 0;
    case "UnaryExpression": return isClosedValue(node.argument);
    default: return false;
  }
}

function containsIf(sourceCode: SourceCode, node: Node): boolean {
  return node.type === "IfStatement" || forEachAstChild(node, sourceCode.visitorKeys, child => containsIf(sourceCode, child));
}

function touchesComment(sourceCode: SourceCode, comment: Comment, start: number, end: number): boolean {
  if (comment.range[0] < end && comment.range[1] > start) return true;
  if (comment.range[1] <= start) {
    return sourceCode.text.slice(comment.range[1], start).trim() === "";
  }
  return !LINE_TERMINATOR.test(sourceCode.text.slice(end, comment.range[0]));
}

function runFix(sourceCode: SourceCode, comments: readonly Comment[], guards: readonly ESTree.IfStatement[]): Fix | null {
  const head = guards[0]!;
  const start = head.range[0];
  const end = guards.at(-1)!.range[1];
  if (comments.some(comment => touchesComment(sourceCode, comment, start, end))) return null;

  const proof = exitProof(head.consequent);
  if (proof === null) return null;
  for (const guard of guards.slice(1)) {
    const exit = exitProof(guard.consequent);
    if (exit === null || exit.shape !== proof.shape || exit.target !== proof.target) return null;
  }

  // A nested guard in a test would have an overlapping edit in the same pass.
  if (guards.some(guard => containsIf(sourceCode, guard.test))) return null;
  const operands = guards.map(({ test }) => {
    const text = sourceCode.getText(test);
    return LOOSE.has(test.type) || (test.type === "LogicalExpression" && test.operator !== "||")
      ? `(${text})`
      : text;
  });
  // A block ends itself. A bare exit without a semicolon could absorb code after the run.
  const body = guards.find(({ consequent }) => consequent.type === "BlockStatement")?.consequent ?? head.consequent;
  return { range: [start, end], text: `if (${operands.join(" || ")}) ${sourceCode.getText(body)}` };
}

function exitProof(body: ESTree.Statement) {
  // The joined branch has a different type-narrowing context. An exit such as
  // `return handle(value)` may resolve separate overloads in the original guards.
  const exit = body.type === "BlockStatement" && body.body.length === 1 ? body.body[0] : body;
  if (exit === undefined) return null;
  let target: Node | null = null;
  switch (exit.type) {
    case "ReturnStatement":
      if (exit.argument !== null && !isClosedValue(exit.argument)) return null;
      target = controlTarget(exit);
      if (target === null) return null;
      break;
    case "BreakStatement":
    case "ContinueStatement":
      target = controlTarget(exit);
      if (target === null) return null;
      break;
    case "ThrowStatement":
      if (exit.argument.type !== "Identifier" && !isClosedValue(exit.argument)) return null;
      break;
    default:
      return null;
  }
  const shape = JSON.stringify(exit, function (this: { type?: string }, key: string, value: unknown) {
    // Exact tokens already establish literal values, including bigint values JSON cannot encode.
    if (AST_METADATA.has(key) || (this.type === "Literal" && key === "value")) return undefined;
    return value;
  });
  return { shape, target };
}

function controlTarget(transfer: Transfer): Node | null {
  for (let owner = parentOf(transfer); owner !== null; owner = parentOf(owner)) {
    if (transfer.type === "ReturnStatement") {
      if (FUNCTIONS.has(owner.type)) return owner;
    } else if (transfer.label) {
      if (owner.type === "LabeledStatement" && owner.label.name === transfer.label.name) return owner;
    } else if (LOOPS.has(owner.type) || (transfer.type === "BreakStatement" && owner.type === "SwitchStatement")) {
      return owner;
    }
  }
  return null;
}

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
    let comments: readonly Comment[];
    let commentStarts: number[];
    let protectedBodies: WeakSet<Node>;

    const check = (owner: Node, statements: readonly Node[]) => {
      const keys = statements.map((statement) => exitKey(sourceCode, statement));
      protectAdjacentBodies(statements, keys);
      const reports: { node: Node; fixes: Fix[] }[] = [];
      let previousFix: Fix | null = null;
      let group: Fix[] = [];
      for (let index = 1; index < statements.length; index++) {
        const [first, second] = [statements[index - 1] as Node, statements[index] as Node];
        const same =
          keys[index] !== null &&
          keys[index] === keys[index - 1] &&
          !commentStarts.some((start) => start > first.range[0] && start < second.range[1]);
        if (!same || (index > 1 && keys[index - 1] === keys[index - 2])) continue;
        const fix = insideProtectedBody(owner) ? null : fixForRun(statements, keys, index);
        const fixes: Fix[] = [];
        if (fix !== null) {
          // Oxlint treats touching ranges on separate reports as overlapping.
          if (previousFix?.range[1] !== fix.range[0]) group = fixes;
          group.push(fix);
          previousFix = fix;
        }
        reports.push({ node: second, fixes });
      }
      for (const { node, fixes } of reports) {
        context.report({ node, messageId: "mergeConvergingAdjacentGuards", fix: () => fixes });
      }
    };

    function protectAdjacentBodies(statements: readonly Node[], keys: readonly (string | null)[]): void {
      // An inner edit can make previously different adjacent exit bodies identical.
      // Keep their keys stable so that a later pass cannot discover a new outer run.
      for (let index = 1; index < statements.length; index++) {
        if (keys[index - 1] !== null && keys[index] !== null) {
          protectedBodies.add((statements[index - 1] as ESTree.IfStatement).consequent);
          protectedBodies.add((statements[index] as ESTree.IfStatement).consequent);
        }
      }
    }

    function insideProtectedBody(node: Node): boolean {
      for (let owner: Node | null = node; owner !== null; owner = parentOf(owner)) {
        if (protectedBodies.has(owner)) return true;
      }
      return false;
    }

    function fixForRun(statements: readonly Node[], keys: readonly (string | null)[], index: number): Fix | null {
      let end = index + 1;
      while (end < keys.length && keys[end] === keys[index]) end++;
      const guards = statements.slice(index - 1, end) as ESTree.IfStatement[];
      return runFix(sourceCode, comments, guards);
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        comments = sourceCode.getAllComments();
        commentStarts = comments.map((comment) => comment.range[0]);
        protectedBodies = new WeakSet();
        return !isGeneratedFile(context, sourceCode.text);
      },
      Program: (node: ESTree.Program) => check(node, node.body),
      BlockStatement: (node: ESTree.BlockStatement) => check(node, node.body),
      StaticBlock: (node: ESTree.StaticBlock) => check(node, node.body),
      SwitchCase: (node: ESTree.SwitchCase) => check(node, node.consequent),
    };
  },
});
