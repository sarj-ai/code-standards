/** @fileoverview no-renamed-default-import — import a named default export under the name it declares. */

import { defineRule } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { isFrameworkEntrypoint } from "./_is-framework-entrypoint.js";
import { relativeModule, relativeModulePath } from "./_relative-module.js";

const NAME = "no-renamed-default-import";

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Import a named default export under the name its module declares.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      renamedDefault: "This default import names `{{declared}}` as `{{local}}`. Export it by name (`export function {{declared}}`) and import `{ {{declared}} }`.",
    },
  },
  createOnce(context) {
    return {
      before() {
        return !isGeneratedFile(context, context.sourceCode.text);
      },
      ImportDefaultSpecifier(node) {
        const declaration = node.parent;
        if (declaration.type !== "ImportDeclaration" || declaration.importKind === "type") return;
        const path = relativeModulePath(context.filename, declaration.source.value);
        const declared = path === null ? null : relativeModule(path)?.defaultName ?? null;
        if (path === null || declared === null || declared === node.local.name || isFrameworkEntrypoint(path, "default")) return;
        context.report({ node, messageId: "renamedDefault", data: { declared, local: node.local.name } });
      },
    };
  },
});
