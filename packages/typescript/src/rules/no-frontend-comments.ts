/**
 * @fileoverview no-frontend-comments — express frontend behavior through executable code.
 *
 * Port of the 18.x `no-frontend-comments` rule. File gates move to
 * `before()`; JSX ranges are reset per file.
 *
 * Examples: https://github.com/sarj-ai/code-standards/blob/main/packages/typescript/tests/rules/no-frontend-comments.test.ts
 */

import type { Comment } from "@oxlint/plugins";

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile } from "../utils/paths.js";
import { privateFunctionBinding } from "../utils/private-function.js";
import { isCommonJsExportReference } from "../utils/runtime-exports.js";
import { emptyCommentFix } from "./_empty-comment-fix.js";
import { isDirectiveOrLegalComment, legalNoticeComments, ownsTestComments } from "./no-test-comments.js";

interface Options { readonly allFiles?: boolean; readonly privateJsDoc?: boolean }

type SourceRange = readonly [number, number];
type LegalNotices = ReturnType<typeof legalNoticeComments>;

const ADDITIONAL_DIRECTIVE = /^(?:[#@]\s*source(?:Mapping)?URL\s*=|@(?:format|prettier)\b|oxfmt-ignore\b|(?:globals?|exported)\s)/u;
const DEPRECATED_TAG = /^\s*\*?\s*@deprecated\b/mu;
const FILE_TAG = /^\s*\*?\s*@(?:file|fileoverview|module|overview|packageDocumentation)\b/mu;
const JAVASCRIPT_TYPE_TAG = /@(?:template\b|\w+\s*\{)/u;
const JAVASCRIPT_FILE = /\.[cm]?jsx?$/iu;
const VALUE_CARRIERS: ReadonlySet<string> = new Set([
  "AssignmentExpression", "ObjectExpression", "Property", "TSAsExpression", "TSNonNullExpression",
  "TSSatisfiesExpression", "VariableDeclaration", "VariableDeclarator",
]);
const EXPORT_TYPES: ReadonlySet<string> = new Set([
  "ExportDefaultDeclaration", "ExportNamedDeclaration", "ExportSpecifier", "TSExportAssignment",
]);

export default defineRule({
  meta: {
    defaultOptions: [{}],
    type: "suggestion",
    fixable: "code",
    docs: {
      description: "Express behavior through code instead of prose comments.",
      url: docsUrl("no-frontend-comments"),
    },
    schema: [{ type: "object", properties: { allFiles: { description: "Check comments without requiring frontend framework ownership.", type: "boolean" }, privateJsDoc: { description: "Check JSDoc on functions the file does not export, without requiring frontend framework ownership.", type: "boolean" } }, additionalProperties: false }],
    messages: { noFrontendComments: "Frontend comments are prohibited; express the behavior in names, types or code and review any directive or legal contract before removing it.", privateJsDoc: "This file does not export this function, so its JSDoc documents no public contract; express the behavior in its name, types or code." },
  },
  createOnce(context) {
    let sourceCode: SourceCode;
    /** Outermost JSX ranges in source order; nested JSX lies inside the last one. */
    let jsxRanges: SourceRange[] = [];
    function captureJSX(node: ESTree.JSXElement | ESTree.JSXFragment): void {
      const previous = jsxRanges.at(-1);
      if (previous === undefined || node.range[0] >= previous[1]) jsxRanges.push(node.range);
    }
    function reportPrivateJsDoc(comments: readonly Comment[], legal: LegalNotices | null): void {
      for (const comment of comments) {
        if (!isContractComment(comment, sourceCode.text, legal) && documentsPrivateFunction(comment, context.filename, sourceCode)) {
          context.report({ node: comment, messageId: "privateJsDoc" });
        }
      }
    }
    return {
      before() {
        sourceCode = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd, sourceCode };
        if (isGeneratedFile(file, sourceCode.text) || ownsTestComments(file)) return false;
        jsxRanges = [];
        return undefined;
      },
      JSXElement: captureJSX,
      JSXFragment: captureJSX,
      "Program:exit"(): void {
        const comments = sourceCode.getAllComments();
        const [options] = context.options as unknown as readonly [Options?];
        if (comments.length === 0) return;
        const frontend = isFrontendSource(context);
        const legal = frontend ? null : legalNoticeComments(comments);
        if (!frontend && options?.allFiles !== true) {
          if (options?.privateJsDoc === true) reportPrivateJsDoc(comments, legal);
          return;
        }
        let jsxIndex = 0;
        for (const [index, comment] of comments.entries()) {
          if (isContractComment(comment, sourceCode.text, legal)) continue;
          const [start, end] = comment.range;
          let jsx = jsxRanges[jsxIndex];
          while (jsx !== undefined && jsx[1] <= start) { jsxIndex += 1; jsx = jsxRanges[jsxIndex]; }
          const fix = jsx !== undefined && start < jsx[1] && end > jsx[0]
            ? null
            : emptyCommentFix(sourceCode.text, comment, comments[index - 1], comments[index + 1]);
          context.report({
            node: comment,
            messageId: "noFrontendComments",
            fix: () => fix,
          });
        }
      },
    };
  },
});

function isContractComment(comment: Comment, text: string, legal: LegalNotices | null): boolean {
  return comment.type === "Shebang" || legal !== null && (
    ADDITIONAL_DIRECTIVE.test(comment.value.trim().replace(/^\*\s*/u, "")) ||
    (comment.type === "Block" && comment.value.startsWith("*") && DEPRECATED_TAG.test(comment.value)) ||
    isDirectiveOrLegalComment(comment, text, legal)
  );
}

function documentsPrivateFunction(comment: Comment, filename: string, sourceCode: SourceCode): boolean {
  if (comment.type !== "Block" || !comment.value.startsWith("*") || FILE_TAG.test(comment.value) ||
    (JAVASCRIPT_FILE.test(filename) && JAVASCRIPT_TYPE_TAG.test(comment.value))) return false;
  const next = sourceCode.getTokenAfter(comment);
  if (next === null || next.loc.start.line > comment.loc.end.line + 1 ||
    sourceCode.getTokenBefore(comment)?.loc.end.line === comment.loc.start.line) return false;
  const start = next.range[0];
  let statement: Node | null = sourceCode.getNodeByRangeIndex(start);
  while (statement !== null && statement.type !== "FunctionDeclaration" && statement.type !== "VariableDeclaration") statement = parentOf(statement);
  if (statement === null || statement.range[0] !== start) return false;
  const declared = statement.type === "VariableDeclaration" ? statement.declarations[0]?.init : statement;
  if (declared?.type !== "FunctionDeclaration" && declared?.type !== "FunctionExpression" && declared?.type !== "ArrowFunctionExpression") return false;
  const binding = privateFunctionBinding(declared, sourceCode);
  return binding !== null && !binding.references.some(({ identifier }) => isExported(identifier, sourceCode));
}

function isExported(reference: Node, sourceCode: SourceCode): boolean {
  let owner = parentOf(reference);
  while (owner !== null && VALUE_CARRIERS.has(owner.type)) {
    if (owner.type === "AssignmentExpression" && isCommonJsExport(owner.left, sourceCode)) return true;
    owner = parentOf(owner);
  }
  return owner !== null && EXPORT_TYPES.has(owner.type);
}

function isCommonJsExport(target: Node, sourceCode: SourceCode): boolean {
  return target.type === "MemberExpression" &&
    (isCommonJsExportReference(target, sourceCode) || isCommonJsExport(target.object, sourceCode));
}
