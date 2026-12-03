/**
 * @fileoverview require-hook-memo-justification — memoization needs a stated reason.
 *
 * `useMemo` and `useCallback` add dependency bookkeeping and stale-value risk. Precompute on
 * the server, or write down why the memo is needed (a profiling result, a referential-identity
 * dependency) in an adjacent comment that matches the configured marker.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { isImportedCall } from "./_import-binding.js";

const NAME = "require-hook-memo-justification";
const HOOKS: ReadonlySet<string> = new Set(["useMemo", "useCallback"]);
const REACT_MODULES: ReadonlySet<string> = new Set(["react"]);
const DEFAULT_MARKER = String.raw`\b(?:profil\w*|referential\w*|reference[- ](?:equality|stability)|stable (?:identity|reference|callback|value)|identity|memo\s*:|why\s*:)`;

type Options = readonly [{ marker?: string }];

function enclosingStatement(node: Node): Node {
  let current = node;
  for (let parent = parentOf(node); parent !== null; parent = parentOf(parent)) {
    current = parent;
    if (/(?:Statement|Declaration)$/u.test(parent.type)) break;
  }
  const exported = parentOf(current);
  return exported?.type === "ExportNamedDeclaration" ? exported : current;
}

function compile(pattern: string): RegExp {
  try {
    return new RegExp(pattern, "iu");
  } catch {
    return new RegExp(DEFAULT_MARKER, "iu");
  }
}

export default defineRule({
  meta: {
    defaultOptions: [{ marker: DEFAULT_MARKER }],
    type: "suggestion",
    docs: { description: "Require an adjacent justification comment on useMemo and useCallback.", url: docsUrl(NAME) },
    schema: [{
      type: "object",
      additionalProperties: false,
      properties: {
        marker: {
          description: "Regular expression, matched case-insensitively against an adjacent comment, that marks a justification.",
          type: "string",
          minLength: 1,
        },
      },
    }],
    messages: {
      requireMemoJustification: "`{{hook}}` needs a justification comment next to it (measured cost or reference equality), or remove it and compute the value directly or on the server.",
    },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    let marker: RegExp = compile(DEFAULT_MARKER);

    function justified(call: ESTree.CallExpression): boolean {
      const statement = enclosingStatement(call);
      const candidates = [...sourceCode.getCommentsBefore(statement).filter((comment) => comment.loc.end.line >= statement.loc.start.line - 1)];
      const [first] = call.arguments;
      if (first !== undefined) candidates.push(...sourceCode.getCommentsBefore(first));
      const line = call.loc.start.line;
      candidates.push(...sourceCode.getAllComments().filter((comment) => comment.loc.start.line === line));
      return candidates.some((comment) => marker.test(comment.value));
    }

    return {
      before() {
        sourceCode = context.sourceCode;
        const [options] = context.options as unknown as Options;
        marker = compile(options.marker ?? DEFAULT_MARKER);
        const file = { filename: context.filename, cwd: context.cwd };
        return !(isTestFile(file) || isGeneratedFile(file, sourceCode.text));
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isImportedCall(sourceCode, node, HOOKS, REACT_MODULES) || justified(node)) return;
        const callee = node.callee;
        const hook = callee.type === "MemberExpression" && callee.property.type === "Identifier" ? callee.property.name : sourceCode.getText(callee);
        context.report({ node, messageId: "requireMemoJustification", data: { hook } });
      },
    };
  },
});
