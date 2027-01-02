/**
 * @fileoverview require-widget-accessible-name — Require ARIA progressbar, meter, listbox, and slider widgets and native <progress>/<meter> elements to expose an accessible name.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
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

const NAME = "require-widget-accessible-name";
const PREFILTER_RE = /<(?:progress|meter)\b|\brole\s*=/u;
const WIDGET_ROLES: ReadonlySet<string> = new Set(["progressbar", "meter", "listbox", "slider"]);
const LABELABLE_WIDGET_TAGS: ReadonlySet<string> = new Set(["progress", "meter"]);
const FORM_FIELD_OWNED_TAGS: ReadonlySet<string> = new Set(["input", "select", "textarea"]);
const WIDGET_NAME_ATTRIBUTES: readonly string[] = ["aria-label", "aria-labelledby", "title"];

interface WidgetSurface {
  readonly surface: string;
  readonly labelable: boolean;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description:
        "Require ARIA progressbar, meter, listbox, and slider widgets and native <progress>/<meter> elements to expose an accessible name.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      missingWidgetName:
        "`{{surface}}` has no accessible name; add `aria-label` or `aria-labelledby` so screen readers announce what the widget represents.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        const text = context.sourceCode.text;
        if (
          isTestFile(file) ||
          isStoryFile(file) ||
          isGeneratedFile(file, text) ||
          !PREFILTER_RE.test(text)
        ) {
          return false;
        }
        return undefined;
      },
      JSXElement(node: ESTree.JSXElement): void {
        const opening = node.openingElement;
        const tag = intrinsicTag(opening);
        if (tag === null || hasSpread(node)) return;

        const match = widgetSurface(opening, tag);
        if (
          match === null ||
          isHidden(opening, context.sourceCode) ||
          hasHiddenAncestor(node, context.sourceCode) ||
          attributeNameStatus(opening, WIDGET_NAME_ATTRIBUTES) !== "empty" ||
          (match.labelable && (hasIdAttribute(opening) || hasLabelAncestor(node)))
        ) {
          return;
        }

        context.report({
          node: opening,
          messageId: "missingWidgetName",
          data: { surface: match.surface },
        });
      },
    };
  },
});

function widgetSurface(opening: ESTree.JSXOpeningElement, tag: string): WidgetSurface | null {
  const roleText = attributeText(opening, "role");
  if (roleText === null) return null;
  const primaryRole = roleText.trim().toLowerCase().split(/\s+/u)[0] ?? "";
  if (WIDGET_ROLES.has(primaryRole)) {
    if (FORM_FIELD_OWNED_TAGS.has(tag)) return null;
    return { surface: `role="${primaryRole}"`, labelable: LABELABLE_WIDGET_TAGS.has(tag) };
  }
  if (LABELABLE_WIDGET_TAGS.has(tag) && primaryRole === "") {
    return { surface: `<${tag}>`, labelable: true };
  }
  return null;
}

function hasIdAttribute(opening: ESTree.JSXOpeningElement): boolean {
  return opening.attributes.some(
    (attr) => attr.type === "JSXAttribute" && attr.name.type === "JSXIdentifier" && attr.name.name === "id",
  );
}

function hasLabelAncestor(node: ESTree.JSXElement): boolean {
  for (let current: Node | null = node.parent ?? null; current !== null; current = current.parent ?? null) {
    if (current.type === "JSXElement" && intrinsicTag(current.openingElement) === "label") {
      return true;
    }
  }
  return false;
}
