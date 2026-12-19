/**
 * @fileoverview no-transition-all — Avoid transition-all in Tailwind classes; transition specific properties instead.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { staticPropertyKey } from "../utils/tailwind.js";
import {
  classTokens,
  collectClassFragments,
  isClassFnCall,
  isNestedInsideClassContext,
  tailwindBase,
  type ClassFragment,
} from "../utils/tailwind-fragments.js";

const NAME = "no-transition-all";
const TRANSITION_SUBSTRING = "transition";
const TRANSITION_ARBITRARY_PREFIX = "transition-[";
const ARBITRARY_TRANSITION_PREFIX = "[transition:";
const ARBITRARY_TRANSITION_PROPERTY_PREFIX = "[transition-property:";
const ARBITRARY_TRANSITION_ALL_RE = /(?:^|[,_\s])all(?=$|[,_\s])/iu;
const INLINE_TRANSITION_ALL_RE = /(?:^|[,\s])all(?=$|[,\s])/iu;
const BRACKET_ITEM_EDGE_RE = /^[\s_]+|[\s_]+$/gu;

function staticStringValue(node: Node): string | null {
  if (node.type === "Literal" && typeof node.value === "string") return node.value;
  if (node.type === "TemplateLiteral" && node.expressions.length === 0) {
    return node.quasis[0]?.value.cooked ?? null;
  }
  return null;
}

function mayContainTransition(text: string): boolean {
  return (
    text.includes(TRANSITION_SUBSTRING) ||
    text.includes("\\u") ||
    text.includes("\\x") ||
    text.includes("&#")
  );
}

function isTransitionAll(token: string): boolean {
  if (!token.includes(TRANSITION_SUBSTRING)) return false;
  const base = tailwindBase(token);
  if (base === "transition-all") return true;
  if (base.startsWith(TRANSITION_ARBITRARY_PREFIX) && base.endsWith("]")) {
    return hasAllPropertyInList(base.slice(TRANSITION_ARBITRARY_PREFIX.length, -1));
  }
  if (base.startsWith(ARBITRARY_TRANSITION_PREFIX) && base.endsWith("]")) {
    return ARBITRARY_TRANSITION_ALL_RE.test(base.slice(ARBITRARY_TRANSITION_PREFIX.length, -1));
  }
  if (base.startsWith(ARBITRARY_TRANSITION_PROPERTY_PREFIX) && base.endsWith("]")) {
    return hasAllPropertyInList(base.slice(ARBITRARY_TRANSITION_PROPERTY_PREFIX.length, -1));
  }
  return false;
}

function hasAllPropertyInList(list: string): boolean {
  return list
    .split(",")
    .some((part) => part.replace(BRACKET_ITEM_EDGE_RE, "").toLowerCase() === "all");
}

function lastClassNameAttribute(node: ESTree.JSXOpeningElement): ESTree.JSXAttribute | null {
  for (let index = node.attributes.length - 1; index >= 0; index -= 1) {
    const attribute = node.attributes[index];
    if (
      attribute?.type === "JSXAttribute" &&
      attribute.name.type === "JSXIdentifier" &&
      attribute.name.name === "className"
    ) {
      return attribute;
    }
  }
  return null;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Avoid transition-all in Tailwind classes; transition specific properties instead.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      noTransitionAll:
        "Avoid '{{utility}}'; transition only the properties that change (e.g. transition-colors, transition-opacity, transition-transform, or transition-[...]).",
    },
  },
  createOnce(context) {
    function inspectFragment(fragment: ClassFragment): void {
      if (!fragment.value.includes(TRANSITION_SUBSTRING)) return;
      let reported: Set<string> | undefined;
      for (const token of classTokens(fragment.value)) {
        if (!isTransitionAll(token)) continue;
        if (reported === undefined) reported = new Set<string>();
        else if (reported.has(token)) continue;
        reported.add(token);
        context.report({
          node: fragment.node,
          messageId: "noTransitionAll",
          data: { utility: token },
        });
      }
    }

    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file)) return false;
        const text = context.sourceCode.text;
        if (!mayContainTransition(text) || isGeneratedFile(file, text)) return false;
        return undefined;
      },
      JSXOpeningElement(node) {
        const attribute = lastClassNameAttribute(node);
        if (attribute === null) return;
        for (const fragment of collectClassFragments(attribute.value)) inspectFragment(fragment);
      },
      CallExpression(node: ESTree.CallExpression) {
        if (!isClassFnCall(node) || isNestedInsideClassContext(node)) return;
        for (const fragment of collectClassFragments(node)) inspectFragment(fragment);
      },
      "JSXAttribute[name.name='style'] ObjectExpression > Property"(node: ESTree.ObjectProperty): void {
        const key = staticPropertyKey(node.key, node.computed);
        if (key !== "transition" && key !== "transitionProperty") return;
        const value = staticStringValue(node.value);
        if (value === null) return;
        const matches =
          key === "transitionProperty"
            ? hasAllPropertyInList(value)
            : INLINE_TRANSITION_ALL_RE.test(value);
        if (!matches) return;
        context.report({
          node,
          messageId: "noTransitionAll",
          data: { utility: `${key}: ${value}` },
        });
      },
    };
  },
});
