/**
 * @fileoverview no-redundant-or-conflicting-tailwind — disallow duplicate or mutually conflicting Tailwind utility classes on the same variant.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { staticValue } from "../utils/static-string.js";
import {
  classTokens,
  isClassCompositorCall,
  isVariantBuilderCall,
  tailwindBase,
  tailwindVariantPrefix,
  visitClassCompositorArgs,
  visitClassExpression,
} from "../utils/tailwind.js";

const NAME = "no-redundant-or-conflicting-tailwind";

const EXACT_CONFLICT_GROUPS: Readonly<Record<string, string>> = {
  block: "display",
  "inline-block": "display",
  inline: "display",
  flex: "display",
  "inline-flex": "display",
  table: "display",
  "inline-table": "display",
  "table-caption": "display",
  "table-cell": "display",
  "table-column": "display",
  "table-column-group": "display",
  "table-footer-group": "display",
  "table-header-group": "display",
  "table-row-group": "display",
  "table-row": "display",
  "flow-root": "display",
  grid: "display",
  "inline-grid": "display",
  contents: "display",
  "list-item": "display",
  hidden: "display",
  static: "position",
  fixed: "position",
  absolute: "position",
  relative: "position",
  sticky: "position",
  visible: "visibility",
  invisible: "visibility",
  collapse: "visibility",
  "flex-row": "flex-direction",
  "flex-row-reverse": "flex-direction",
  "flex-col": "flex-direction",
  "flex-col-reverse": "flex-direction",
  "flex-wrap": "flex-wrap",
  "flex-wrap-reverse": "flex-wrap",
  "flex-nowrap": "flex-wrap",
  "justify-normal": "justify-content",
  "justify-start": "justify-content",
  "justify-end": "justify-content",
  "justify-center": "justify-content",
  "justify-between": "justify-content",
  "justify-around": "justify-content",
  "justify-evenly": "justify-content",
  "justify-stretch": "justify-content",
  "items-start": "align-items",
  "items-end": "align-items",
  "items-center": "align-items",
  "items-baseline": "align-items",
  "items-stretch": "align-items",
  "self-auto": "align-self",
  "self-start": "align-self",
  "self-end": "align-self",
  "self-center": "align-self",
  "self-stretch": "align-self",
  "self-baseline": "align-self",
  "text-left": "text-align",
  "text-center": "text-align",
  "text-right": "text-align",
  "text-justify": "text-align",
  "text-start": "text-align",
  "text-end": "text-align",
  "text-wrap": "text-wrap",
  "text-nowrap": "text-wrap",
  "text-balance": "text-wrap",
  "text-pretty": "text-wrap",
  "font-thin": "font-weight",
  "font-extralight": "font-weight",
  "font-light": "font-weight",
  "font-normal": "font-weight",
  "font-medium": "font-weight",
  "font-semibold": "font-weight",
  "font-bold": "font-weight",
  "font-extrabold": "font-weight",
  "font-black": "font-weight",
  uppercase: "text-transform",
  lowercase: "text-transform",
  capitalize: "text-transform",
  "normal-case": "text-transform",
  "overflow-auto": "overflow",
  "overflow-hidden": "overflow",
  "overflow-clip": "overflow",
  "overflow-visible": "overflow",
  "overflow-scroll": "overflow",
  "overflow-x-auto": "overflow-x",
  "overflow-x-hidden": "overflow-x",
  "overflow-x-clip": "overflow-x",
  "overflow-x-visible": "overflow-x",
  "overflow-x-scroll": "overflow-x",
  "overflow-y-auto": "overflow-y",
  "overflow-y-hidden": "overflow-y",
  "overflow-y-clip": "overflow-y",
  "overflow-y-visible": "overflow-y",
  "overflow-y-scroll": "overflow-y",
  "whitespace-normal": "whitespace",
  "whitespace-nowrap": "whitespace",
  "whitespace-pre": "whitespace",
  "whitespace-pre-line": "whitespace",
  "whitespace-pre-wrap": "whitespace",
  "whitespace-break-spaces": "whitespace",
  "pointer-events-none": "pointer-events",
  "pointer-events-auto": "pointer-events",
  "shrink-0": "flex-shrink",
  shrink: "flex-shrink",
  "grow-0": "flex-grow",
  grow: "flex-grow",
  "select-none": "user-select",
  "select-text": "user-select",
  "select-all": "user-select",
  "select-auto": "user-select",
  "resize-none": "resize",
  resize: "resize",
  "resize-x": "resize",
  "resize-y": "resize",
  "box-border": "box-sizing",
  "box-content": "box-sizing",
  "sr-only": "screen-reader-only",
  "not-sr-only": "screen-reader-only",
  underline: "text-decoration-line",
  overline: "text-decoration-line",
  "line-through": "text-decoration-line",
  "no-underline": "text-decoration-line",
  italic: "font-style",
  "not-italic": "font-style",
  "object-contain": "object-fit",
  "object-cover": "object-fit",
  "object-fill": "object-fit",
  "object-none": "object-fit",
  "object-scale-down": "object-fit",
  "text-ellipsis": "text-overflow",
  "text-clip": "text-overflow",
  "transition-none": "transition-property",
  "transition-all": "transition-property",
  transition: "transition-property",
  "transition-colors": "transition-property",
  "transition-opacity": "transition-property",
  "transition-shadow": "transition-property",
  "transition-transform": "transition-property",
  "transition-normal": "transition-behavior",
  "transition-discrete": "transition-behavior",
  "border-solid": "border-style",
  "border-dashed": "border-style",
  "border-dotted": "border-style",
  "border-double": "border-style",
  "border-hidden": "border-style",
  "border-none": "border-style",
  isolate: "isolation",
  "isolation-auto": "isolation",
  "overscroll-auto": "overscroll-behavior",
  "overscroll-contain": "overscroll-behavior",
  "overscroll-none": "overscroll-behavior",
  "overscroll-x-auto": "overscroll-behavior-x",
  "overscroll-x-contain": "overscroll-behavior-x",
  "overscroll-x-none": "overscroll-behavior-x",
  "overscroll-y-auto": "overscroll-behavior-y",
  "overscroll-y-contain": "overscroll-behavior-y",
  "overscroll-y-none": "overscroll-behavior-y",
  "scroll-auto": "scroll-behavior",
  "scroll-smooth": "scroll-behavior",
  "appearance-none": "appearance",
  "appearance-auto": "appearance",
  "hyphens-none": "hyphens",
  "hyphens-manual": "hyphens",
  "hyphens-auto": "hyphens",
  antialiased: "font-smoothing",
  "subpixel-antialiased": "font-smoothing",
  "table-auto": "table-layout",
  "table-fixed": "table-layout",
  "border-collapse": "border-collapse",
  "border-separate": "border-collapse",
  "lining-nums": "font-variant-numeric-figure",
  "oldstyle-nums": "font-variant-numeric-figure",
  "proportional-nums": "font-variant-numeric-spacing",
  "tabular-nums": "font-variant-numeric-spacing",
  "flex-1": "flex",
  "flex-auto": "flex",
  "flex-initial": "flex",
  "flex-none": "flex",
  "content-normal": "align-content",
  "content-center": "align-content",
  "content-start": "align-content",
  "content-end": "align-content",
  "content-between": "align-content",
  "content-around": "align-content",
  "content-evenly": "align-content",
  "content-baseline": "align-content",
  "content-stretch": "align-content",
  "justify-items-normal": "justify-items",
  "justify-items-start": "justify-items",
  "justify-items-end": "justify-items",
  "justify-items-center": "justify-items",
  "justify-items-stretch": "justify-items",
  "justify-self-auto": "justify-self",
  "justify-self-start": "justify-self",
  "justify-self-end": "justify-self",
  "justify-self-center": "justify-self",
  "justify-self-stretch": "justify-self",
  "place-content-center": "place-content",
  "place-content-start": "place-content",
  "place-content-end": "place-content",
  "place-content-between": "place-content",
  "place-content-around": "place-content",
  "place-content-evenly": "place-content",
  "place-content-baseline": "place-content",
  "place-content-stretch": "place-content",
  "place-items-start": "place-items",
  "place-items-end": "place-items",
  "place-items-center": "place-items",
  "place-items-baseline": "place-items",
  "place-items-stretch": "place-items",
  "place-self-auto": "place-self",
  "place-self-start": "place-self",
  "place-self-end": "place-self",
  "place-self-center": "place-self",
  "place-self-stretch": "place-self",
  "grid-flow-row": "grid-auto-flow",
  "grid-flow-col": "grid-auto-flow",
  "grid-flow-dense": "grid-auto-flow",
  "grid-flow-row-dense": "grid-auto-flow",
  "grid-flow-col-dense": "grid-auto-flow",
};

const FONT_SIZE_RE = /^text-(?:xs|sm|base|lg|xl|[2-9]xl)(?:\/.+)?$/u;
const FONT_SIZE_AND_LEADING_GROUPS: readonly string[] = ["font-size", "line-height"];
const LINE_CLAMP_RE = /^line-clamp-(?:0|[1-9]\d*|\[.+\]|\((?:[\w-]+:)?--.+\))$/u;
const LINE_CLAMP_RESET_GROUPS: readonly string[] = ["line-clamp"];
const LINE_CLAMP_GROUPS: readonly string[] = ["line-clamp", "display"];
const TRUNCATE_GROUPS: readonly string[] = ["overflow", "text-overflow", "whitespace"];
const NON_HTML_CLASS_WHITESPACE_RE = /[^\S\t\n\f\r ]/u;
const CLASS_WHITESPACE_RE = /[\t\n\f\r ]/u;
const CLASS_ATTRIBUTE_SELECTOR_RE = /\[_*(?:(?:\*|[\w-]+)?\|)?class[_\s]*[*^$~|]?=/iu;
const ROUNDED_ALL_RE = /^rounded(?:-(?:none|xs|sm|md|lg|xl|2xl|3xl|full|\[.+\]))?$/u;
const PREFIX_CONFLICT_PATTERNS: readonly (readonly [RegExp, string])[] = [
  [/^-?p-/u, "padding"],
  [/^-?px-/u, "padding-x"],
  [/^-?py-/u, "padding-y"],
  [/^-?pt-/u, "padding-top"],
  [/^-?pr-/u, "padding-right"],
  [/^-?pb-/u, "padding-bottom"],
  [/^-?pl-/u, "padding-left"],
  [/^-?ps-/u, "padding-start"],
  [/^-?pe-/u, "padding-end"],
  [/^-?m-/u, "margin"],
  [/^-?mx-/u, "margin-x"],
  [/^-?my-/u, "margin-y"],
  [/^-?mt-/u, "margin-top"],
  [/^-?mr-/u, "margin-right"],
  [/^-?mb-/u, "margin-bottom"],
  [/^-?ml-/u, "margin-left"],
  [/^-?ms-/u, "margin-start"],
  [/^-?me-/u, "margin-end"],
  [/^gap-x-/u, "gap-x"],
  [/^gap-y-/u, "gap-y"],
  [/^gap-/u, "gap"],
  [/^min-w-/u, "min-width"],
  [/^max-w-/u, "max-width"],
  [/^size-/u, "size"],
  [/^w-/u, "width"],
  [/^min-h-/u, "min-height"],
  [/^max-h-/u, "max-height"],
  [/^h-/u, "height"],
  [/^-?inset-x-/u, "inset-x"],
  [/^-?inset-y-/u, "inset-y"],
  [/^-?inset-/u, "inset"],
  [/^-?top-/u, "top"],
  [/^-?right-/u, "right"],
  [/^-?bottom-/u, "bottom"],
  [/^-?left-/u, "left"],
  [/^-?start-/u, "start"],
  [/^-?end-/u, "end"],
  [/^-?z-/u, "z-index"],
  [/^opacity-/u, "opacity"],
  [/^leading-/u, "line-height"],
  [/^tracking-/u, "letter-spacing"],
  [/^cursor-/u, "cursor"],
  [/^transition-(?:\[.+\]|\((?:[\w-]+:)?--.+\))$/u, "transition-property"],
  [/^duration-/u, "transition-duration"],
  [/^delay-/u, "transition-delay"],
  [/^ease-/u, "transition-timing-function"],
  [/^grid-cols-/u, "grid-template-columns"],
  [/^grid-rows-/u, "grid-template-rows"],
  [/^-?order-/u, "order"],
  [/^aspect-/u, "aspect-ratio"],
];

export function conflictGroupsFor(token: string): readonly string[] {
  if (NON_HTML_CLASS_WHITESPACE_RE.test(token)) return [];
  const base = tailwindBase(token);
  if (Object.hasOwn(EXACT_CONFLICT_GROUPS, base)) {
    const exact = EXACT_CONFLICT_GROUPS[base];
    return exact === undefined ? [] : [exact];
  }
  if (FONT_SIZE_RE.test(base)) {
    return base.includes("/") ? FONT_SIZE_AND_LEADING_GROUPS : ["font-size"];
  }
  if (base === "truncate") return TRUNCATE_GROUPS;
  if (base === "line-clamp-none") return LINE_CLAMP_RESET_GROUPS;
  if (LINE_CLAMP_RE.test(base)) return LINE_CLAMP_GROUPS;
  if (ROUNDED_ALL_RE.test(base)) return ["border-radius"];
  for (const [pattern, group] of PREFIX_CONFLICT_PATTERNS) {
    if (pattern.test(base)) return [group];
  }
  return [];
}

interface TokenSpan {
  readonly token: string;
  readonly start: number;
}

type DuplicateFix = "literal" | "composed" | "disabled";

function scanTokenSpans(value: string, node: Node): readonly TokenSpan[] {
  const startsInsideToken = node.type === "TemplateElement" && node.parent.type === "TemplateLiteral" &&
    !hasTemplateTokenBoundary(node.parent, node, -1);
  const endsInsideToken = node.type === "TemplateElement" && node.parent.type === "TemplateLiteral" &&
    !hasTemplateTokenBoundary(node.parent, node, 1);
  const spans: TokenSpan[] = [];
  for (const match of value.matchAll(/[^\t\n\f\r ]+/gu)) {
    const token = match[0];
    const start = match.index;
    const end = start + token.length;
    if ((startsInsideToken && start === 0) || (endsInsideToken && end === value.length)) continue;
    spans.push({ token, start });
  }
  return spans;
}

function hasTemplateTokenBoundary(
  template: ESTree.TemplateLiteral,
  node: ESTree.TemplateElement,
  step: -1 | 1,
): boolean {
  for (let index = template.quasis.indexOf(node); index >= 0 && index < template.quasis.length; index += step) {
    const expression = template.expressions[step === 1 ? index : index - 1];
    if (expression === undefined) return true;
    if (expression.type !== "Literal" || typeof expression.value !== "string") return false;
    const neighbor = template.quasis[index + step]?.value.cooked;
    const character = step === 1 ? expression.value[0] ?? neighbor?.[0] : expression.value.at(-1) ?? neighbor?.at(-1);
    if (character !== undefined) return CLASS_WHITESPACE_RE.test(character);
  }
  return true;
}

function deduplicatedLiteralReplacement(
  node: Node,
  value: string,
  sourceCode: SourceCode,
  preserveOrder: boolean,
): { readonly range: [number, number]; readonly text: string } | null {
  if (node.type !== "Literal" && node.type !== "TemplateElement") return null;
  // Changing an object key can collide with another entry.
  if (node.parent.type === "Property" && node.parent.key === node) return null;
  if (node.type === "TemplateElement" && node.parent.type === "TemplateLiteral" && node.parent.expressions.length > 0) {
    return null;
  }
  // HTML and class helpers can disagree on how these characters split tokens.
  if (NON_HTML_CLASS_WHITESPACE_RE.test(value) || CLASS_ATTRIBUTE_SELECTOR_RE.test(value)) return null;
  const raw = sourceCode.getText(node);
  const contentOffset = node.type === "Literal" ? 1 : 0;
  const inner = node.type === "Literal" ? raw.slice(1, -1) : raw;
  if (inner !== value) return null;

  const tokens = classTokens(value);
  const kept = [...new Set(tokens)];
  if (preserveOrder) {
    const lastOccurrences = [...new Set(tokens.toReversed())].reverse();
    if (kept.some((token, index) => token !== lastOccurrences[index])) return null;
  }
  const leading = /^\s*/u.exec(value)?.[0] ?? "";
  const trailing = /\s*$/u.exec(value)?.[0] ?? "";
  const start = node.range[0] + contentOffset;
  return { range: [start, start + value.length], text: `${leading}${kept.join(" ")}${trailing}` };
}

function isIntrinsicElement(attribute: ESTree.JSXAttribute): boolean {
  const element = attribute.parent;
  return element.type === "JSXOpeningElement" && element.name.type === "JSXIdentifier" && /^[a-z]/u.test(element.name.name);
}

export default defineRule({
  meta: {
    type: "problem",
    fixable: "code",
    docs: {
      description:
        "Disallow duplicate or mutually conflicting Tailwind utility classes on the same variant.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      duplicateClass: "Duplicate Tailwind class '{{utility}}' has no effect and should be removed.",
      conflictingClasses:
        "Conflicting Tailwind classes '{{first}}' and '{{second}}' target the same CSS property on the same variant.",
    },
  },
  createOnce(context) {
    const reported = new Set<string>();

    const reportDuplicateOnce = (
      entry: {
        readonly key: string;
        readonly node: Node;
        readonly utility: string;
        readonly replacement: { readonly range: [number, number]; readonly text: string } | null;
      },
    ): void => {
      if (reported.has(entry.key)) return;
      reported.add(entry.key);
      if (entry.replacement === null) {
        context.report({ node: entry.node, messageId: "duplicateClass", data: { utility: entry.utility } });
        return;
      }
      const { range, text } = entry.replacement;
      context.report({
        node: entry.node,
        messageId: "duplicateClass",
        data: { utility: entry.utility },
        fix: (fixer) => fixer.replaceTextRange(range, text),
      });
    };

    const recordGroupConflict = (
      entry: {
        readonly seenGroups: Map<string, string>;
        readonly node: Node;
        readonly token: string;
        readonly keyPrefix: string;
        readonly skipGroupKeys?: ReadonlySet<string>;
      },
    ): readonly string[] => {
      const groups = conflictGroupsFor(entry.token);
      if (groups.length === 0) return [];
      const variant = tailwindVariantPrefix(entry.token);
      const groupKeys: string[] = [];
      for (const group of groups) {
        const groupKey = `${variant}|${group}`;
        groupKeys.push(groupKey);
        const previous = entry.seenGroups.get(groupKey);
        if (previous === undefined) {
          entry.seenGroups.set(groupKey, entry.token);
        } else if (previous !== entry.token && !entry.skipGroupKeys?.has(groupKey)) {
          const key = `${entry.keyPrefix}:${entry.node.range[0]}:${entry.node.range[1]}:${previous}:${entry.token}`;
          if (!reported.has(key)) {
            reported.add(key);
            context.report({
              node: entry.node,
              messageId: "conflictingClasses",
              data: { first: previous, second: entry.token },
            });
          }
        }
      }
      return groupKeys;
    };

    const checkSingleFragment = (value: string, node: Node, duplicateFix: DuplicateFix): void => {
      const template = node.type === "TemplateElement" && node.parent.type === "TemplateLiteral" ? node.parent : null;
      if (template && template.expressions.length > 0 && template.expressions.every((expression) => expression.type === "Literal")) {
        if (template.quasis[0] !== node) return;
        const constant = staticValue(template)?.value;
        if (typeof constant === "string") checkSingleFragment(constant, template, duplicateFix);
        return;
      }
      const seenTokens = new Set<string>();
      const seenGroups = new Map<string, string>();
      let attachedDuplicateFix = false;

      for (const span of scanTokenSpans(value, node)) {
        if (seenTokens.has(span.token)) {
          const replacement = attachedDuplicateFix || duplicateFix === "disabled"
            ? null
            : deduplicatedLiteralReplacement(node, value, context.sourceCode, duplicateFix === "composed");
          if (replacement !== null) attachedDuplicateFix = true;
          reportDuplicateOnce({
            key: `dup:${node.range[0]}:${span.start}:${span.token}`,
            node,
            utility: span.token,
            replacement,
          });
          continue;
        }
        seenTokens.add(span.token);
        recordGroupConflict({ seenGroups, node, token: span.token, keyPrefix: "conflict" });
      }
    };

    const checkUnconditionalCompositorArgs = (node: ESTree.CallExpression): void => {
      const seenTokens = new Set<string>();
      const seenGroups = new Map<string, string>();
      for (const arg of node.arguments) {
        if (arg.type !== "Literal" || typeof arg.value !== "string") continue;
        const fragmentSeen = new Set<string>();
        const fragmentGroups = new Set<string>();
        for (const { token } of scanTokenSpans(arg.value, arg)) {
          if (!fragmentSeen.has(token) && seenTokens.has(token)) {
            reportDuplicateOnce({
              key: `xdup:${arg.range[0]}:${arg.range[1]}:${token}`,
              node: arg,
              utility: token,
              replacement: null,
            });
          }
          fragmentSeen.add(token);
          seenTokens.add(token);
          const groupKeys = recordGroupConflict({
            seenGroups,
            node: arg,
            token,
            keyPrefix: "xconflict",
            skipGroupKeys: fragmentGroups,
          });
          for (const groupKey of groupKeys) fragmentGroups.add(groupKey);
        }
      }
    };

    return {
      before() {
        reported.clear();
        const file = { filename: context.filename, cwd: context.cwd };
        if (isTestFile(file) || isStoryFile(file) || isGeneratedFile(file, context.sourceCode.text)) {
          return false;
        }
        return undefined;
      },
      "JSXAttribute[name.name='className']"(node: ESTree.JSXAttribute): void {
        // A component may merge the list, and then the last copy of a class decides.
        const duplicateFix = isIntrinsicElement(node) ? "literal" : "composed";
        visitClassExpression(node.value, (value, fragment) => checkSingleFragment(value, fragment, duplicateFix));
      },
      CallExpression(node: ESTree.CallExpression): void {
        if (!isClassCompositorCall(node)) return;
        // Class helpers can depend on the position of the first or last copy.
        const duplicateFix = CLASS_ATTRIBUTE_SELECTOR_RE.test(context.sourceCode.getText(node)) ? "disabled" : "composed";
        visitClassCompositorArgs(node, (value, fragment) => checkSingleFragment(value, fragment, duplicateFix));
        if (!isVariantBuilderCall(node)) {
          checkUnconditionalCompositorArgs(node);
        }
      },
    };
  },
});
