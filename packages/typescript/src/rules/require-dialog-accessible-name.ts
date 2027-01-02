/**
 * @fileoverview require-dialog-accessible-name — Require dialog and alertdialog elements to expose an accessible name via `aria-label` or `aria-labelledby`.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import {
  attributeNameStatus,
  attributeText,
  hasHiddenAncestor,
  hasSpread,
  intrinsicTag,
  isHidden,
} from "../utils/jsx-accessibility.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";

const NAME = "require-dialog-accessible-name";
const DIALOG_ROLES: ReadonlySet<string> = new Set(["dialog", "alertdialog"]);
const DIALOG_NAME_ATTRIBUTES: readonly string[] = ["aria-label", "aria-labelledby", "title"];

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Require dialog and alertdialog elements to expose an accessible name via aria-label or aria-labelledby.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      missingDialogName:
        "`{{surface}}` has no accessible name; add `aria-labelledby` referencing its heading or a concise `aria-label` so screen readers announce the dialog's purpose.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        return undefined;
      },
      JSXElement(node: ESTree.JSXElement): void {
        const opening = node.openingElement;
        const tag = intrinsicTag(opening);
        if (tag === null || hasSpread(node)) return;

        const surface = dialogSurface(opening, tag);
        if (
          surface === null ||
          isHidden(opening, context.sourceCode) ||
          hasHiddenAncestor(node, context.sourceCode) ||
          attributeNameStatus(opening, DIALOG_NAME_ATTRIBUTES) !== "empty"
        ) {
          return;
        }

        context.report({
          node: opening,
          messageId: "missingDialogName",
          data: { surface },
        });
      },
    };
  },
});

function dialogSurface(opening: ESTree.JSXOpeningElement, tag: string): string | null {
  const roleText = attributeText(opening, "role");
  if (roleText === null) return null;
  const primaryRole = roleText.trim().toLowerCase().split(/\s+/u)[0] ?? "";
  if (DIALOG_ROLES.has(primaryRole)) return `role="${primaryRole}"`;
  if (tag === "dialog" && primaryRole === "") return "<dialog>";
  return null;
}
