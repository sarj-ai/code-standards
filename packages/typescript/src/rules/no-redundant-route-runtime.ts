/** @fileoverview no-redundant-route-runtime — report Next.js route handlers that select the default runtime. */

import type { Fix, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { scopedFilename } from "../utils/paths.js";
import { findVariable, staticString } from "../utils/static-string.js";

const NAME = "no-redundant-route-runtime";
/** Next.js makes no routes from folders that start with an underscore. */
const ROUTE_HANDLER = /(?:^|\/)app\/(?:[^_/][^/]*\/)*route\.[jt]sx?$/u;
const NEXT: ReadonlySet<string> = new Set(["next"]);
/** A line that starts with one of these continues the line above, unless that line ends with a semicolon. */
const CONTINUES_LINE = /^[(`[+\-*/<,.]/u;

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    docs: {
      description: 'Remove `runtime = "nodejs"` from Next.js route handlers.',
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      redundantRuntime:
        "Remove this export. Route handlers already run on Node.js, and Next.js doesn't support the `runtime` export once Cache Components is on.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        if (!ROUTE_HANDLER.test(scopedFilename(context)) || !declaresPackage(context.filename, NEXT)) return false;
      },
      ExportNamedDeclaration(statement): void {
        if (statement.parent.type !== "Program" || statement.declaration?.type !== "VariableDeclaration" || statement.declaration.kind !== "const") return;
        const { declarations } = statement.declaration;
        for (const { id, init } of declarations) {
          if (id.type !== "Identifier" || id.name !== "runtime" || staticString(init) !== "nodejs") continue;
          const fix = declarations.length === 1 ? removal(statement, context.sourceCode) : null;
          context.report({ node: id, messageId: "redundantRuntime", ...(fix !== null && { fix }) });
        }
      },
    };
  },
});

/** Removes the whole line. An export with a comment or a reader stays for a person to edit. */
function removal(statement: ESTree.ExportNamedDeclaration, sourceCode: SourceCode): ((fixer: Fixer) => Fix) | null {
  const { text } = sourceCode;
  const [start, end] = statement.range;
  const lineStart = text.lastIndexOf("\n", start - 1) + 1;
  const lineBreak = /^[\t ]*(?:\r?\n|$)/u.exec(text.slice(end));
  const before = sourceCode.getTokenBefore(statement);
  const after = sourceCode.getTokenAfter(statement);
  const references = findVariable(sourceCode.getScope(statement), "runtime")?.references ?? [];
  if (lineBreak === null || text.slice(lineStart, start).trim() !== "" ||
      (before !== null && before.value !== ";" && after !== null && CONTINUES_LINE.test(after.value)) ||
      references.some((reference) => !reference.init) ||
      sourceCode.getCommentsInside(statement).length > 0 ||
      sourceCode.getCommentsBefore(statement).some((comment) => comment.loc.end.line >= statement.loc.start.line - 1)) return null;
  return (fixer) => fixer.removeRange([lineStart, end + lineBreak[0].length]);
}
