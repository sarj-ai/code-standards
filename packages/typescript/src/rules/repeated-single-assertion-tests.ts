/** @fileoverview repeated-single-assertion-tests — sibling literal cases should share a named case table. */

import { defineRule, type Context, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { runtimeNamedImport } from "../utils/test-mock-provenance.js";
import { assertionShape } from "./repeated-static-call-cases.js";

const NAME = "repeated-single-assertion-tests";
const MIN_CASES = 3;
const EQUALITY_MATCHERS: ReadonlySet<string> = new Set(["toBe", "toEqual", "toStrictEqual"]);

interface LiteralCase {
  readonly statement: Node;
  readonly title: string;
  readonly skeleton: string;
  readonly values: string;
}

function literalCase(statement: Node, context: Context): LiteralCase | null {
  if (statement.type !== "ExpressionStatement" || statement.expression.type !== "CallExpression") return null;
  const call = statement.expression;
  if (call.callee.type !== "Identifier" || call.arguments.length !== 2 || call.optional) return null;
  const [title, callback] = call.arguments;
  if (title?.type !== "Literal" || typeof title.value !== "string" ||
      callback?.type !== "ArrowFunctionExpression" || callback.async || callback.params.length !== 0 ||
      callback.body.type !== "BlockStatement" || callback.body.body.length !== 1) return null;
  const imported = runtimeNamedImport(context.sourceCode, call.callee);
  if (imported?.module !== "vitest" || (imported.name !== "it" && imported.name !== "test")) return null;
  const [assertion] = callback.body.body;
  if (assertion === undefined) return null;
  const shape = assertionShape(assertion, context, callback);
  if (shape === null || shape.modifiers.length !== 0 || !EQUALITY_MATCHERS.has(shape.matcher)) return null;
  return { statement, title: title.value, skeleton: JSON.stringify([call.callee.name, shape.skeleton]), values: shape.values };
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Consolidate three or more consecutive single-assertion Vitest cases with matching static call shapes.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      repeatedSingleAssertionTests: "This is one of {{count}} sibling tests repeating one static call assertion. Use named it.each/test.each cases, preserving each original title, inputs and expected outcome; keep separate tests if their collection or setup differs.",
    },
  },
  createOnce(context) {
    function inspect(statements: readonly Node[]): void {
      let run: LiteralCase[] = [];
      function flush(): void {
        const first = run[0];
        const last = run.at(-1);
        if (first !== undefined && last !== undefined && run.length >= MIN_CASES &&
            new Set(run.map((item) => item.title)).size === run.length &&
            new Set(run.map((item) => item.values)).size > 1 &&
            !context.sourceCode.getAllComments().some((comment) =>
              comment.range[0] >= first.statement.range[0] && comment.range[1] <= last.statement.range[1])) {
          for (const redundant of run.slice(1)) {
            context.report({
              node: redundant.statement,
              messageId: "repeatedSingleAssertionTests",
              data: { count: String(run.length) },
            });
          }
        }
        run = [];
      }

      for (const statement of statements) {
        const candidate = literalCase(statement, context);
        if (candidate === null || (run.length > 0 && run[0]?.skeleton !== candidate.skeleton)) flush();
        if (candidate !== null) run.push(candidate);
      }
      flush();
    }

    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        if (!isTestFile(file) || isGeneratedFile(file, context.sourceCode.text)) return false;
      },
      Program(node): void {
        inspect(node.body);
      },
      BlockStatement(node): void {
        inspect(node.body);
      },
    };
  },
});
