/**
 * @fileoverview no-trivial-reexport-module — report app modules whose entire top-level AST only re-exports from a single sibling file.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile, scopedFilename } from "../utils/paths.js";

const NAME = "no-trivial-reexport-module";
const PACKAGE_ENTRYPOINT_RE = /(?:^|\/)src\/index\.[cm]?[jt]sx?$/u;

function singleRelativeReexportSource(body: readonly ESTree.Statement[]): string | null {
  if (body.length === 0) return null;
  let source: string | null = null;
  for (const statement of body) {
    const current = reexportSource(statement);
    if (current === null || !current.startsWith("./")) return null;
    if (source === null) source = current;
    else if (source !== current) return null;
  }
  return source;
}

function reexportSource(statement: ESTree.Statement): string | null {
  if (statement.type === "ExportAllDeclaration") return statement.source.value;
  return statement.type === "ExportNamedDeclaration" && statement.declaration === null && statement.source !== null
    ? statement.source.value
    : null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Avoid app modules that only re-export from a single sibling file.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      trivialReexport:
        "This module only re-exports from `{{source}}`. Import from `{{source}}` directly instead of maintaining a single-file pass-through module.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, context.sourceCode.text) ||
          PACKAGE_ENTRYPOINT_RE.test(scopedFilename(file))
        ) {
          return false;
        }
        return undefined;
      },
      Program(node: ESTree.Program) {
        const source = singleRelativeReexportSource(node.body);
        const [first] = node.body;
        if (source !== null && first !== undefined) {
          context.report({ node: first, messageId: "trivialReexport", data: { source } });
        }
      },
    };
  },
});
