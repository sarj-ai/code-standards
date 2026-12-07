/** @fileoverview merge-identical-adjacent-cases — Share simple terminal handling between adjacent switch cases. */

import { defineRule, type ESTree, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";

const NAME = "merge-identical-adjacent-cases";
const SUMMARY = "Share one terminal body between adjacent switch cases with identical handling.";

interface CaseBody {
  readonly label: ESTree.SwitchCase;
  readonly bodyRange: ESTree.SwitchCase["range"];
  readonly terminal: string;
}

function simpleCase(label: ESTree.SwitchCase, source: SourceCode): CaseBody | undefined {
  if (label.test?.type !== "Literal" || label.consequent.length !== 1) return undefined;
  const [statement] = label.consequent;
  if (statement === undefined) return undefined;
  const terminal = literalTerminal(statement, source);
  const colon = source.getTokenBefore(statement);
  if (terminal === undefined || colon?.value !== ":") return undefined;
  return { label, bodyRange: [colon.range[1], statement.range[1]], terminal };
}

function literalTerminal(node: ESTree.Statement, source: SourceCode): string | undefined {
  if (node.type === "BreakStatement" || node.type === "ContinueStatement") return node.type + (node.label?.name ?? "");
  if (node.type !== "ReturnStatement") return undefined;
  const value = node.argument;
  if (value === null) return node.type;
  if (value.type === "Literal" && !("regex" in value && value.regex !== undefined && value.regex !== null)) return node.type + source.getText(value);
  return undefined;
}

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: { description: SUMMARY, url: docsUrl(NAME) },
    schema: [],
    messages: { mergeCases: "Remove the repeated case bodies and let these labels share one terminal body." },
  },
  createOnce(context) {
    return {
      before() {
        return !isGeneratedFile(context, context.sourceCode.text);
      },
      SwitchStatement(node) {
        const source = context.sourceCode;
        const comments = source.getCommentsInside(node);
        let run: CaseBody[] = [];

        function report(): void {
          if (run.length < 2) return;
          const first = run[0];
          const last = run.at(-1);
          if (first === undefined || last === undefined ||
            comments.some(comment => comment.range[0] >= first.label.range[0] && comment.range[1] <= last.label.range[1]))
            return;
          const redundant = run.slice(0, -1);
          context.report({
            node: first.label,
            messageId: "mergeCases",
            fix: fixer => redundant.map(({ bodyRange }) => fixer.removeRange(bodyRange)),
          });
        }

        for (const label of node.cases) {
          const arm = simpleCase(label, source);
          if (arm !== undefined && arm.terminal === run[0]?.terminal) {
            run.push(arm);
            continue;
          }
          report();
          run = arm === undefined ? [] : [arm];
        }
        report();
      },
    };
  },
});
