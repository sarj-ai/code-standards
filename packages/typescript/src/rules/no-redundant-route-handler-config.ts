/** @fileoverview no-redundant-route-handler-config — report Next.js route handler settings that change nothing. */

import type { Fix, Fixer } from "@oxlint/plugins";

import { defineRule, type ESTree, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { declaresPackage } from "../utils/is-frontend-source.js";
import { scopedFilename } from "../utils/paths.js";
import { findVariable, staticString } from "../utils/static-string.js";

const NAME = "no-redundant-route-handler-config";
const ROUTE_HANDLER = /(?:^|\/)app\/(?:.*\/)?route\.[jt]sx?$/u;
const NEXT: ReadonlySet<string> = new Set(["next"]);
/** With `force-dynamic`, a fetch that asks for `revalidate: false` is no longer cached. */
const FETCH_LIFETIME = /\brevalidate["']?\s*:/u;

export default defineRule({
  meta: {
    type: "suggestion",
    fixable: "code",
    hasSuggestions: true,
    docs: {
      description: "Remove Next.js route handler settings that only repeat the default.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      runtime:
        "Remove this export. Route handlers already run on Node.js, and Next.js doesn't support the `runtime` export once Cache Components is on.",
      dynamic:
        "Remove this export. Next.js never caches a route without a `GET` handler, and with Cache Components on, a `dynamic` export is an error.",
      removeDynamic: "Remove the `dynamic` export.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        if (!ROUTE_HANDLER.test(scopedFilename(context)) || !declaresPackage(context.filename, NEXT)) return false;
      },
      Program(program): void {
        const { sourceCode } = context;
        for (const statement of program.body) {
          if (statement.type !== "ExportNamedDeclaration" || statement.declaration?.type !== "VariableDeclaration" ||
              statement.declaration.kind !== "const") continue;
          for (const { id, init } of statement.declaration.declarations) {
            if (id.type !== "Identifier") continue;
            const value = staticString(init);
            const fix = removal(statement, id.name, sourceCode);
            if (id.name === "runtime" && value === "nodejs") {
              context.report({ node: id, messageId: "runtime", ...(fix !== null && { fix }) });
            } else if (id.name === "dynamic" && value === "force-dynamic" && !mayHandleGet(program) && !FETCH_LIFETIME.test(sourceCode.text)) {
              context.report({
                node: id,
                messageId: "dynamic",
                ...(fix !== null && { suggest: [{ messageId: "removeDynamic", fix }] }),
              });
            }
          }
        }
      },
    };
  },
});

/** Next.js answers `HEAD` with the `GET` handler, and `export *` can bring in either. */
function mayHandleGet(program: ESTree.Program): boolean {
  return program.body.some((statement) => {
    if (statement.type === "ExportAllDeclaration") return true;
    if (statement.type !== "ExportNamedDeclaration") return false;
    const { declaration } = statement;
    return (declaration?.type === "FunctionDeclaration" && declaration.id?.name === "GET") ||
      (declaration?.type === "VariableDeclaration" && declaration.declarations.some(({ id }) => bindsGet(id))) ||
      statement.specifiers.some(({ exported }) => (exported.type === "Identifier" ? exported.name : exported.value) === "GET");
  });
}

function bindsGet(id: ESTree.BindingPattern): boolean {
  if (id.type === "Identifier") return id.name === "GET";
  return id.type !== "ObjectPattern" || id.properties.some((property) =>
    property.type === "RestElement" || property.value.type !== "Identifier" || property.value.name === "GET");
}

/** Removes the whole line. An export with a comment, a second variable or a reader stays for a person to edit. */
function removal(statement: ESTree.ExportNamedDeclaration, name: string, sourceCode: SourceCode): ((fixer: Fixer) => Fix) | null {
  const { text } = sourceCode;
  const [start, end] = statement.range;
  const lineStart = text.lastIndexOf("\n", start - 1) + 1;
  const lineBreak = /^[\t ]*(?:\r?\n|$)/u.exec(text.slice(end));
  const references = findVariable(sourceCode.getScope(statement), name)?.references ?? [];
  if (lineBreak === null || text.slice(lineStart, start).trim() !== "" ||
      statement.declaration?.type !== "VariableDeclaration" || statement.declaration.declarations.length !== 1 ||
      references.some((reference) => !reference.init) ||
      sourceCode.getCommentsInside(statement).length > 0 ||
      sourceCode.getCommentsBefore(statement).some((comment) => comment.loc.end.line >= statement.loc.start.line - 1)) return null;
  return (fixer) => fixer.removeRange([lineStart, end + lineBreak[0].length]);
}
